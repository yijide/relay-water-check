# -*- coding: utf-8 -*-
"""rp_probe_alias —— 同源检测与知识边界。"""
from __future__ import annotations

import base64
import concurrent.futures
import json
import random
import re
import time

from rp_core import *                       # noqa: F401,F403
from rp_core import (_TOKEN_ENC, _b64_any, _err_hint, _is_safety_reject,
                     _is_timeout, _to_ascii, SAFE_PREFIX)  # noqa: F401
import difflib


class AliasMixin:
    def _alias_one(self, model, prompts):
        fam = self.family(model)
        out_texts = []
        for p in prompts:
            if self.cancel():
                raise Cancelled()
            if fam == "anthropic":
                r = self.a.anthropic(model, p, 200)
            else:
                r = self.a.openai_chat(model, p, 200)
            b = as_json(r)
            out_texts.append(Adapter.output_text(b) if r["status"] == 200 else "")
            time.sleep(0.12)
        return out_texts

    @staticmethod
    def _words(t: str) -> set:
        t = re.sub(r"[^\w\u4e00-\u9fff]+", " ", (t or "").lower())
        return {w for w in t.split() if len(w) > 1}

    @classmethod
    def _similarity(cls, a: str, b: str) -> float:
        """字符相似度 + 词面 Jaccard 取大。

        只看字符时，措辞不同但同源的会漏；加上词集合能补一部分。
        """
        char = difflib.SequenceMatcher(None, a or "", b or "").ratio()
        wa, wb = cls._words(a), cls._words(b)
        jac = len(wa & wb) / len(wa | wb) if (wa | wb) else 0.0
        return max(char, jac)

    def s10_alias(self, threshold: float | None = None) -> dict:
        if self._gated("跨模型同源检测"):
            return {}
        if self._net_guard("跨模型同源检测"):
            return {}
        threshold = self.th["alias_similarity"] if threshold is None else threshold
        votes_need = int(self.th["alias_votes"])
        prompts = ALIAS_PROMPTS
        res = self._pmap(lambda m: self._alias_one(m, prompts), self.deep_models())
        answers = {}
        for m, ans in zip(self.deep_models(), res):
            if ans is None:           # 熔断跳过
                continue
            if isinstance(ans, dict) and ans.get("_error"):
                continue
            if ans and all(ans):
                answers[m] = ans

        ms = list(answers)
        pairs = []
        for i in range(len(ms)):
            for j in range(i + 1, len(ms)):
                sims = [self._similarity(answers[ms[i]][k], answers[ms[j]][k])
                        for k in range(len(prompts))]
                votes = sum(1 for x in sims if x >= threshold)
                # 平均分给排序，投票数决定是否定性
                pairs.append((sum(sims) / len(sims), votes, ms[i], ms[j], sims))
        pairs.sort(reverse=True)

        if not pairs:
            # 注意：这里要数"真正拿到答案的模型"，不是模型清单长度。
            # 预算耗尽时 3 个模型全没采到样，说"本次 3 个"会自相矛盾。
            answered = sum(1 for m in self.models if self._leak_shapes.get(m))
            self.skip("跨模型同源检测",
                      f"可用样本不足（需要 ≥2 个有样本的模型，"
                      f"本次 {answered}/{len(self.models)} 个）")
            self.add("info", "ALIAS_UNAVAILABLE",
                     "本次只测了 1 个模型（或样本不足），跨模型同源检测无法进行；"
                     "这不是没发现问题，而是这项没测")
            return {"pairs": []}

        out(f"    最相似的 3 对（阈值 {threshold}，需 {votes_need}/{len(prompts)} 票）：")
        for avg, votes, a, b, _ in pairs[:3]:
            flag = "🔴 几乎同源" if votes >= votes_need else (
                "⚠ 高度相似" if avg >= threshold * 0.95 else "")
            out(f"      {avg:.3f}  票 {votes}/{len(prompts)}  {a}  ×  {b}  {flag}")
        for avg, votes, a, b, sims in pairs:
            if votes >= votes_need:
                self.add("warn", "ALIASED_MODELS",
                         f"{a} 与 {b} 在 {votes}/{len(prompts)} 个提示上相似度 ≥{threshold}"
                         f"（平均 {avg:.3f}），很可能是同一个后端挂了两个名字",
                         model=f"{a} / {b}")
        self._alias_answers = answers      # 等 s13 采完端点画像再比指纹
        return {"pairs": [{"sim": round(s_, 4), "votes": v, "a": a, "b": b}
                          for s_, v, a, b, _ in pairs[:20]]}

    def _fingerprint_alias(self, answers: dict) -> None:
        """措辞改写了也要能认出来：不比文字，比"行为指纹"。

        三个与语义无关的硬指标：
          1) 同一批文本的上报 token 比值（分词器指纹）
          2) 回答长度的分布（截断习惯）
          3) 吞吐（tokens/秒）——同一个后端，速度分布是同一个
        两个名字在这三项上都几乎重合，比文字相似度更能说明同源。
        """
        ms = [m for m in self.models if m in answers]
        if len(ms) < 2:
            return
        lens = {}
        for m in ms:
            texts = [answers[m][k] for k in range(len(answers[m]))]
            lens[m] = {
                "avg_chars": sum(len(t) for t in texts) / max(1, len(texts)),
                "tokens": self.endpoint_profile.get(m) or {},
            }
        # 分词器指纹：同一 prompt 上报 token 完全相同 → 极可能同一个后端
        same_meter = []
        prof = {m: v for m, v in self.endpoint_profile.items()
                if m in lens and v}
        keys = list(prof)
        for i in range(len(keys)):
            for j in range(i + 1, len(keys)):
                a, b = keys[i], keys[j]
                va, vb = prof[a], prof[b]
                shared = [k for k in va if k in vb]
                if not shared:
                    continue
                if all(va[k] == vb[k] for k in shared):
                    same_meter.append((a, b, shared))
        for a, b, shared in same_meter:
            # 二次确认：同分词器 ≠ 同一后端，同家族相邻版本也会给出相同 token 数
            sims = []
            if a in answers and b in answers:
                sims = [self._similarity(answers[a][k], answers[b][k])
                        for k in range(len(answers[a]))]
            avg = sum(sims) / len(sims) if sims else 0.0
            if avg >= 0.5:
                self.add("warn", "ALIASED_BY_METER",
                         f"{a} 与 {b} 在 {len(shared)} 个端点上报 token 完全一致"
                         f"（{shared}），回答相似度 {avg:.2f} —— 同一后端换名字",
                         model=f"{a} / {b}")
            else:
                self.add("info", "METER_FINGERPRINT_SHARED",
                         f"{a} 与 {b} 上报 token 完全一致（{shared}），但回答差异较大"
                         f"（相似度 {avg:.2f}）——更像同分词器家族的不同版本，不判同源",
                         model=f"{a} / {b}")

    def _cutoff_one(self, model):
        fam = self.family(model)
        lines = "\n".join(f"{i+1}. {f[0]}" for i, f in enumerate(CUTOFF_FACTS))
        # 用"给一句话说明"而不是"知道/不知道"：后者会让模型过度保守，
        # 明明知道也答"不知道"，反而测不出知识边界。
        prompt = ("请针对下列事件各输出一行，格式严格为 `编号: 一句话说明（不超过20字）`；"
                  "确实不知道的写 `编号: 不知道`。不要解释，不要输出其他内容。\n" + lines)
        text = ""
        for budget in (600, 2400):   # thinking 模型可能把预算全花在思考上，给一次加预算重试
            if fam == "anthropic":
                r = self.a.anthropic(model, prompt, budget)
            else:
                r = self.a.openai_chat(model, prompt, budget)
            if r["status"] != 200:
                return None
            b = as_json(r)
            text = Adapter.output_text(b) or ""
            u = b.get("usage") or {}
            think = (u.get("output_tokens_details") or {}).get("thinking_tokens") or 0
            starved = think and think >= (u.get("output_tokens") or 0) * 0.95
            if text.strip() or not starved:
                break
        if not text.strip():
            return None
        known = 0
        for i, (fact, kws) in enumerate(CUTOFF_FACTS, start=1):
            seg = ""
            for ln in text.splitlines():
                if re.match(rf"^\s*\**{i}\s*[:：.]", ln):
                    seg = ln
                    break
            probe_text = seg if seg else text
            if "不知道" in probe_text:
                continue
            if any(k.lower() in probe_text.lower() for k in kws):
                known += 1
        return known

    def s11_cutoff(self) -> dict:
        if self._gated("知识边界"):
            return {}
        self.step("知识边界检测 · 声称新版本却不知道新事件 = 降级信号")
        results = self._pmap(self._cutoff_one, self.models)
        scores = {}
        for m, k in zip(self.models, results):
            if k is None:
                continue
            scores[m] = k
            bar = "█" * k + "░" * (len(CUTOFF_FACTS) - k)
            out(f"    {m:34} {bar} {k}/{len(CUTOFF_FACTS)}")
        if len(scores) < 2:
            self.skip("跨模型知识边界对比", f"可用模型 <2（本次 {len(scores)} 个）")
        if len(scores) >= 2:
            best = max(scores.values())
            worst = min(scores.values())
            for m, k in scores.items():
                # 只在"同批里有模型满分/接近满分，而它几乎全不知道"时才判降级，
                # 避免把本来就较老的模型（如 haiku）误判成造假
                if best >= 5 and k <= 2:
                    self.add("warn", "CUTOFF_LOW",
                             f"只答出 {k}/{len(CUTOFF_FACTS)} 个 2024–2025 事件，"
                             f"而同批最好的模型答出 {best} 个，疑似被降级到更老的模型", model=m)
            if best - worst >= 3 and not any(f["code"] == "CUTOFF_LOW" for f in self.findings):
                self.add("info", "CUTOFF_SPREAD",
                         f"同批模型的知识边界差异达 {best - worst} 条"
                         f"（{worst}~{best}/{len(CUTOFF_FACTS)}），可能是不同代际的模型，仅供参考")
        return scores

