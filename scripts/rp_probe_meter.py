# -*- coding: utf-8 -*-
"""rp_probe_meter —— 计量与计费：线性度、前缀、绝对对账、输出约束、缓存行为。"""
from __future__ import annotations

import base64
import concurrent.futures
import json
import random
import re
import time

from rp_evidence import has_output
from rp_core import *                       # noqa: F401,F403
from rp_core import (encoder_for, _TOKEN_ENC, _b64_any, _err_hint, _is_safety_reject,
                     _is_timeout, _to_ascii, SAFE_PREFIX)  # noqa: F401


class MeterMixin:
    PREFIX_SIZES = (1200, 3600, 6000)

    def _prefix_one(self, model):
        """前缀单调性测试：三段文本互为严格前缀。

        同一文本按大跨度延长通常会增加计数，但不把单调性当作分词的数学不变量。

        但提示缓存会破坏可比性：冷启动和命中缓存时，同一个请求报的
        prompt_tokens 能差上千。所以每档测两次取最小值，并把缓存命中量
        一起记下来 —— 只要检测到缓存，单调性就不能作为判据。
        """
        # 前缀测试是 3 档 × 2 次 = 6 次请求，预算紧张时只保留核心计量。
        # 用 plan 判断（而不是 low_quota 属性），这样任何入口都一致。
        if not self.plan.get("prefix", True):
            # 跳过。返回结构与正常分支一致，
            # 否则调用方读 pr["again"] 会 KeyError。
            return {"chars": [], "tokens": [], "again": None, "cached": [],
                    "cached_again": 0, "cache_active": False,
                    "skipped": "low_quota"}
        fam = self.family(model)
        base = unique_text(6000, seed=20261117, lang="en")

        def probe(text):
            if fam == "anthropic":
                r = self._small_call(model, text, 1)
            else:
                r = self._small_call(model, text, 1)
            if r["status"] != 200:
                return None, 0
            body = as_json(r)
            u = body.get("usage") or {}
            cached = Adapter.cache_read(u) if isinstance(u, dict) else 0
            return Adapter.input_tokens(body), cached

        vals, raws, cacheds = [], [], []
        for n in self.PREFIX_SIZES:
            pair = [probe(base[:n]), probe(base[:n])]
            raws.append([p[0] for p in pair])
            cacheds.append(max(p[1] for p in pair))
            got = [p[0] for p in pair if isinstance(p[0], int)]
            v = min(got) if got else None
            if v is None:
                # 可能是 SSL EOF / 连接重置这类抖动，别直接判"不可读"
                time.sleep(0.5)
                retry = probe(base[:n])
                if isinstance(retry[0], int):
                    v = retry[0]
                    raws[-1].append(retry[0])
            vals.append(v)
            time.sleep(0.15)
        again, again_cached = probe(base[:self.PREFIX_SIZES[0]])
        return {"tokens": vals, "raw": raws, "chars": list(self.PREFIX_SIZES),
                "again": again, "cached": cacheds, "cached_again": again_cached,
                "cache_active": any(c > 0 for c in cacheds) or again_cached > 0}

    def _meter_one(self, model, sizes):
        fam = self.family(model)
        vals = []
        for seed, n in enumerate(sizes, start=1):
            if self.cancel():
                raise Cancelled()
            txt = unique_text(n, seed=seed * 97 + n, lang="en")
            if fam == "anthropic":
                r = self._small_call(model, txt, 1)
            else:
                r = self._small_call(model, txt, 1)
            body = as_json(r)
            valid = r["status"] == 200 and has_output(body)
            tok = Adapter.input_tokens(body) if valid else None
            hint = None if r["status"] == 200 else _err_hint(r)
            if r["status"] == 200 and tok is None:
                # 200 但没有 usage：把响应体开头带出来，否则报告只剩"HTTP 200"
                # （实测 风控较严的聚合站 就是这种：能读目录，推理返回 200 却无 usage）
                snippet = (raw_text(r) or "").strip()[:120].replace("\n", " ")
                hint = f"HTTP 200 但无 usage：{snippet or '(空响应)'}"
            ok, why = usage_math(body.get("usage")) if valid else (None, "no valid inference response")
            vals.append({"usage_math": ok, "usage_detail": why, "chars": r.get("_sent_chars") or len(txt), "tokens": tok,
                         "status": r["status"], "hint": hint,
                         "rejected": bool(tok is None and _is_safety_reject(hint or ""))})
            time.sleep(0.15)
        self.meter_counts[model] = sum(v["tokens"] is not None for v in vals)
        self.meter_math[model] = [v["usage_math"] for v in vals]
        return vals

    def s3_meter(self, sizes=(400, 1600, 6400)) -> dict:
        if self._gated("计量审计"):
            return {}
        if self._net_guard("计量审计"):
            return {}
        if getattr(self, "focus", None) and self.focus != "meter":
            self.skip("计量审计", f"focus={self.focus}：本次只跑指定检查")
            return {}
        if not self.plan.get("prefix", True):
            sizes = sizes[:2]      # 低配额：两档就够看放大倍数，省 1 次/模型
        self.meter_attempted = True
        rows = {}
        results = self._pmap(lambda m: self._meter_one(m, sizes), self.models)
        for model, vals in zip(self.models, results):
            if vals is None:          # 熔断跳过，不记异常
                continue
            if isinstance(vals, dict) and vals.get("_error"):
                out(f"    {model:34} 探测异常：{vals['_error'][:60]}")
                self.add("warn", "METER_UNREADABLE", "探测异常", model)
                continue
            rows[model] = vals
            broken = [v for v in vals if v.get('usage_math') is False]
            if broken:
                self.add('warn', 'USAGE_ARITHMETIC_BROKEN', broken[0]['usage_detail'], model)
            got = [v["tokens"] for v in vals if v["tokens"] is not None]
            if len(got) < 2:
                hint = vals[0].get("hint") or f"HTTP {vals[0]['status']}"
                out(f"    {model:34} 计量不可读（{hint}）")
                if is_credit_error(hint):
                    if "BALANCE_EXHAUSTED" not in {f["code"] for f in self.findings}:
                        self.add("fail", "BALANCE_EXHAUSTED",
                                 "账户余额不足，所有模型调用被计费闸门拦截，无法得出任何模型层面的结论")
                elif (lambda st: bool(st) and all(v.get("rejected") for v in st))(
                        [v for v in vals if v.get("status") is not None]):
                    # 是探针文本被安全策略拒绝，不是计量有问题
                    self.skip(f"计量审计（{model}）",
                              "探测文本被该模型的安全策略拒绝，计量无法测量")
                    self.add("info", "PROBE_REJECTED",
                             "随机占位文本被安全策略拒绝（已尝试无害改写），"
                             "该模型的计量本次无法测量；这不代表掺水", model)
                else:
                    self.add("warn", "METER_UNREADABLE", hint, model)
                continue
            self.usable += 1
            lo, hi = min(got), max(got)
            ratio = hi / lo if lo else (999 if hi else 1)
            tag = "✓"
            if hi == lo and ratio < self.th["meter_parallel_ratio"]:
                tag = "✗ 恒定（伪造）"
                self.add("bad", "METER_FAKE",
                         f"输入从 {vals[0]['chars']} 增到 {vals[-1]['chars']} 字符，"
                         f"token 只从 {lo} 变到 {hi}", model)
            elif ratio < self.th["meter_parallel_limit"]:
                tag = "? 增长过缓（可能只是有固定前缀）"
                self.add("info", "METER_SLOW_GROWTH",
                         f"输入放大 {vals[-1]['chars']//max(1,vals[0]['chars'])} 倍，"
                         f"token 仅放大 {round(ratio,2)} 倍", model)
            # 绝对荒谬：平均每个 token 吃掉超过 60 个字符
            biggest = max((v for v in vals if v["tokens"] is not None), key=lambda v: v["chars"])
            if biggest["tokens"] == 0:
                self.add("bad", "METER_ABSURD", "非空长输入的总输入 token 为 0", model)
            elif biggest["tokens"] and biggest["chars"] / biggest["tokens"] > 60:
                tag += "  ✗ 数值荒谬"
                self.add("bad", "METER_ABSURD",
                         f"{biggest['chars']} 字符只报 {biggest['tokens']} token"
                         f"（{round(biggest['chars'] / biggest['tokens'], 1)} 字符/token），"
                         f"任何真实分词器都不可能", model)
            # 三种不同文本之间出现"越长越少"—— 不是硬不变量（文本不同），但很反常
            if len(got) == len(vals) and len(got) >= 3 and got[-1] < got[-2]:
                tag += "  ? 越长报得越少"
                self.add("warn", "METER_SIZE_ANOMALY",
                         f"{vals[-2]['chars']} 字符报 {got[-2]} token，"
                         f"{vals[-1]['chars']} 字符反而只报 {got[-1]} token。"
                         f"文本不同不构成硬证据，但值得复核（可能是截断或缓存计费差异）", model)
            out(f"    {model:34} {str(got):22} 放大 {ratio:5.2f}×  {tag}")

        # 固定开销：一句 "hi" 应该几乎不花钱，多出来的都是附加内容
        ohs = self._pmap(self._overhead_one, list(rows) or self.models)
        for model, oh in zip(list(rows) or self.models, ohs):
            if not isinstance(oh, int):
                continue
            self.overhead[model] = oh
            flag = "✓" if oh <= 300 else ("⚠" if oh <= 2000 else "🔴")
            out(f"    {model:34} 固定开销 ≈ {oh} token/次  {flag}")
            if oh > 2000:
                self.add("warn", "TOKEN_OVERHEAD",
                         f"极短输入 'hi' 的站方上报开销约 {oh} token；"
                         f"建议与模板开销及账单明细核对", model)
            elif oh > 300:
                self.add("info", "TOKEN_OVERHEAD",
                         f"每请求附带约 {oh} token 的固定上下文", model)

        # 长前缀计数：在相同条件下重复测量。
        # 注意：中转站常带提示缓存，偶发的单次读数会抖动，所以违反时必须重测一次，
        # 只有稳定复现才判硬证据。
        pres = self._pmap(self._prefix_one, list(rows) or self.models)
        for idx, (model, pr) in enumerate(zip(list(rows) or self.models, pres)):
            if not isinstance(pr, dict) or pr.get("_error"):
                continue
            toks, chars, again = pr["tokens"], pr["chars"], pr["again"]
            if not all(isinstance(x, int) for x in toks):
                out(f"    {model:34} 前缀测试不可读 {toks}")
                continue
            mono = all(toks[i] <= toks[i + 1] for i in range(len(toks) - 1))
            cached = pr.get("cache_active")
            desc = "  ".join(f"{c}字符={t}" for c, t in zip(chars, toks))
            out(f"    {model:34} {desc}  "
                + ("✓" if mono else ("? 非单调（有缓存，不作判据）" if cached else "? 异常，重测中")))
            if isinstance(again, int) and again != toks[0] and not cached:
                self.add("warn", "METER_UNSTABLE",
                         f"同一段文本两次报出不同 token（{toks[0]} vs {again}），计数不确定", model)
            if not mono:
                if cached:
                    # 有提示缓存时，冷/热两种状态的 prompt_tokens 本就不可比，
                    # 单调性在这里不是有效判据，只能记为"无法验证"
                    self.add("info", "METER_PREFIX_INCONCLUSIVE",
                             f"前缀单调性无法验证：该站启用了提示缓存"
                             f"（cached_tokens={pr.get('cached')}），同一请求在冷/热"
                             f"缓存下报数不同（读数 {' → '.join(f'{c}:{t}' for c, t in zip(chars, toks))}）", model)
                    continue
                # 无缓存干扰时重测一次，只有稳定复现才判硬证据
                again_pr = self._prefix_one(model)
                toks2 = (again_pr or {}).get("tokens") or []
                mono2 = (all(isinstance(x, int) for x in toks2)
                         and all(toks2[i] <= toks2[i + 1] for i in range(len(toks2) - 1)))
                desc2 = "  ".join(f"{c}字符={t}" for c, t in zip(again_pr.get("chars", []), toks2))
                out(f"    {model:34} 重测：{desc2}  {'✓ 恢复正常' if mono2 else '✗ 再次违反'}")
                if len(toks2) != len(toks) or not all(counter(t) for t in toks2):
                    self.skip(f"前缀复测（{model}）", "复测不完整，无法确认初测差异")
                elif mono2:
                    self.add("warn", "METER_NONMONOTONIC_FLAKY",
                             f"首次读数非单调（{' → '.join(f'{c}:{t}' for c, t in zip(chars, toks))}），"
                             f"重测后正常 —— 说明计数会抖动，但不能据此判定造假", model)
                elif (again_pr or {}).get("cache_active"):
                    self.add("info", "METER_PREFIX_INCONCLUSIVE",
                             "重测时出现提示缓存，前缀单调性无法验证", model)
                else:
                    detail = " → ".join(f"{c}字符:{t}" for c, t in zip(chars, toks))
                    self.add("bad", "METER_NONMONOTONIC",
                             f"三段文本互为严格前缀，两次测量 token 都非单调递增"
                             f"（首测 {detail}），且全程无提示缓存干扰。该读数值得复核；边界分词、截断或网关预处理也会影响结果",
                             model)

        # 跨模型同值 → 中转站本地重算
        sigs = {}
        for m, vals in rows.items():
            key = tuple(v["tokens"] for v in vals)
            if all(k is None for k in key):
                continue
            sigs.setdefault(key, []).append(m)
        for key, ms in sigs.items():
            if len(ms) >= 3:
                self.add("warn", "METER_LOCAL_RECOUNT",
                         f"{len(ms)} 个模型对同一文本报出完全相同的 token 序列 {key}，"
                         f"说明 usage 由中转站本地重算而非上游返回", model=", ".join(ms[:6]))
                out(f"    ⚠ {len(ms)} 个模型 token 序列完全相同 {key} → usage 被本地重算")
        return rows

    @staticmethod
    def _usage_fields(body: dict) -> tuple[int | None, int]:
        """返回 (上报输入 token, 缓存命中 token)。"""
        u = body.get("usage") or {}
        rep = Adapter.input_tokens(body)
        # 兼容顶层 / prompt_tokens_details / input_tokens_details /
        # claude_cache_tokens_details 等多种嵌套结构
        return rep, Adapter.cache_read(u)

    def _s12_samples(self, model, sizes):
        fam = self.family(model)
        rows = []
        for k, n in enumerate(sizes):
            if self.cancel():
                raise Cancelled()
            txt, real = unique_token_text(n, seed=7100 + n + k)
            r = self._small_call(model, txt, 4)
            if r["status"] != 200:
                continue
            rep, cached = self._usage_fields(as_json(r))
            if isinstance(rep, int) and real:
                rows.append({"real": real, "reported": rep, "cached": cached,
                             "overhead": rep - real, "ratio": round(rep / real, 2)})
            time.sleep(0.15)
        return rows


    def _official_count(self, model: str, text: str):
        """向被测站的 count_tokens 端点取得第二个读数。

        Anthropic 没有公开分词器，tiktoken 对 Claude 只能给标定带；
        该端点与生成响应来自同一站点，二者一致并不证明实际扣费正确。
        返回 (tokens, status)：status 200 才算拿到。
        """
        r = self.http.post(
            "/v1/messages/count_tokens",
            {"model": model, "messages": [{"role": "user", "content": text}]},
            extra_headers={"anthropic-version": "2023-06-01"})
        if r["status"] == 200:
            return as_json(r).get("input_tokens"), 200
        return None, r["status"]

    def s12_official(self, sizes=(800, 3200)) -> dict:
        if self._gated("官方计数对账"):
            return {}
        """Claude 官方计数对账（tiktoken 覆盖不到的半边）。"""
        claudes = [m for m in self.deep_models() if self.family(m) == "anthropic"]
        if not claudes:
            return {}
        if self._net_guard("官方计数对账"):
            return {}
        self.step("站方计数对账 · Claude count_tokens")
        try:
            sizes = sizes[: max(1, int(self.plan.get("official_sizes", 2)))]
        except Exception:
            pass
        res = {}
        unsupported = 0
        for model in claudes[:2]:
            rows = []
            for n in sizes:
                txt = unique_text(n, seed=4242, lang="en")
                official, status = self._official_count(model, txt)
                if not counter(official) or official == 0:
                    unsupported += 1
                    out(f"    {model:34} count_tokens 不可用（HTTP {status}）")
                    break
                r = self._small_call(model, txt, 1)
                # 安全策略会让 _small_call 加 SAFE_PREFIX 重试，此时上报值
                # 含前缀 token 而官方计数不含——口径要对齐，否则比值虚高。
                sent = r.get("_sent_chars")
                if isinstance(sent, int) and sent != len(txt):
                    official, status = self._official_count(model, SAFE_PREFIX + txt)
                    if not counter(official) or official == 0:
                        continue
                reported = (Adapter.input_tokens(as_json(r))
                            if r["status"] == 200 else None)
                if not isinstance(reported, int):
                    continue
                ratio = round(reported / max(1, official), 3)
                rows.append({"chars": n, "source": "relay_count_tokens", "official": official,
                             "reported": reported, "ratio": ratio})
                out(f"    {model:34} {n} 字符：站方计数 {official} → 上报 {reported}"
                    f"（{ratio}×）")
            if rows:
                self.evidence_ok = True
                res[model] = rows
                bad = [x for x in rows if x["ratio"] > 1.10]
                if len(bad) >= 2:
                    self.add("bad", "METER_OFFICIAL_MISMATCH",
                             f"count_tokens 端点与上报值差 "
                             f"{max(x['ratio'] for x in bad)}×，连续 {len(bad)} 档成立。"
                             f"注意：该读数由**站方端点**返回，只有纯透传才是厂商原值",
                             model)
        if unsupported and not res:
            self.add("info", "COUNT_TOKENS_UNSUPPORTED",
                     "该站没有实现 /v1/messages/count_tokens，Claude 侧只能靠标定带对账")
        elif unsupported:
            self.add("info", "COUNT_TOKENS_UNSUPPORTED",
                     f"有 {unsupported} 个模型不支持 count_tokens，只对其余模型做了站方计数对账")
        return res

    def s12_tokenizer(self, sizes=(200, 1000, 4000)) -> dict:
        if self._gated("绝对计量对账"):
            return {}
        if self._net_guard("绝对计量对账"):
            return {}
        self.step("绝对计量对账 · 上报 token vs 真实分词")
        if _TOKEN_ENC is None:
            self.skip("绝对计量对账", "未安装 tiktoken（pip install tiktoken 后启用）")
            self.add("info", "TOKENIZER_UNAVAILABLE",
                     "未安装 tiktoken，无法把上报 token 与真实分词对账")
            return {"available": False}

        ms = self.deep_models()
        results = self._pmap(lambda m: self._s12_samples(m, sizes), ms)
        res = {}
        for model, rows in zip(ms, results):
            if not isinstance(rows, list) or len(rows) < 2:
                continue
            fam = self.family(model)
            res[model] = rows
            self.tokenizer_ok = True     # 绝对对账拿到数据，计量并非"不可读"
            ohs = [x["overhead"] for x in rows]
            ratios = [x["ratio"] for x in rows]
            spread = max(ohs) - min(ohs)
            med = sorted(ohs)[len(ohs) // 2]
            lo, hi = min(ohs), max(ohs)
            self.overhead_range[model] = (lo, hi)
            cached_any = any(x.get("cached") for x in rows)
            out(f"    {model:34} " + "  ".join(
                f"{x['real']}→{x['reported']}({x['ratio']}×)" for x in rows)
                + f"  固定开销 {lo}~{hi}")
            if cached_any:
                self.add("info", "CACHE_BILLING",
                         f"响应带 cached_tokens（命中提示缓存），上报 token 可能含缓存部分；"
                         f"若中转站对缓存打折，实际支出低于下表估算", model)

            exp = 1.40 if fam == "anthropic" else 1.00
            band = self.th["tokenizer_band"]
            lo_ok, hi_ok = exp * (1 - band), exp * (1 + band)
            in_band = all(lo_ok <= r <= hi_ok for r in ratios)
            stable = len(ratios) >= 2 and (max(ratios) - min(ratios)) <= 0.25 * exp

            if spread <= self.th["overhead_stable_spread"] and med <= self.th["overhead_acceptable"] and in_band:
                self.add("info", "TOKEN_ACCOUNTING_OK",
                         f"上报 token 与真实分词的预期比例一致（{min(ratios)}×~{max(ratios)}×，"
                         f"{'Claude' if fam == 'anthropic' else 'OpenAI'} 期望约 {exp}×）", model)
            elif med > self.th["overhead_acceptable"] and spread < max(200, abs(med) * 0.5):
                self.add("warn", "PREFIX_INJECTED",
                         f"每次请求被强制附带约 {med} token 前缀（波动 {spread}）；"
                         f"100 token 的短请求实际按 {(100 + med) / 100:.1f}× 计费，"
                         f"长 prompt 会摊薄。这是协议层注入，不等于模型掺水", model)
            elif stable and min(ratios) > hi_ok:
                self.add("warn", "METER_INFLATED",
                         f"上报 token 是同族期望值（{exp}×）的 {min(ratios) / exp:.1f}~"
                         f"{max(ratios) / exp:.1f} 倍，比例稳定，计费无法对账", model)
            elif in_band:
                self.add("info", "TOKEN_ACCOUNTING_OK",
                         f"上报 token 落在预期区间（{min(ratios)}×~{max(ratios)}×，"
                         f"期望约 {exp}×）", model)
            else:
                self.add("warn", "METER_NOISY",
                         f"上报 token 波动或偏离预期（{min(ratios)}×~{max(ratios)}×，"
                         f"期望约 {exp}×），无法精确对账", model)
        return res

    def _overhead_one(self, model):
        if not self.plan.get("overhead", True):
            return None
        """用一句 "hi" 探出每次请求被强制附带的额外 token。"""
        fam = self.family(model)
        if fam == "anthropic":
            r = self._small_call(model, "hi", 1)
        else:
            r = self._small_call(model, "hi", 1)
        t = Adapter.input_tokens(as_json(r)) if r["status"] == 200 else None
        if not isinstance(t, int):
            return None
        # "hi" 本身 + 聊天模板大约 7-10 token，多出来的就是附加内容
        return max(0, t - 10)


    def s18_tokenizer_family(self) -> dict:
        """分词器家族判定：用本地 tiktoken 做"官方基线"，不需要任何 key。

        原理：同一段文本，中转站上报的 prompt_tokens 与 o200k 的比值，
        对**任何固定分词器**都应是一条直线 tokens = a*chars + b。
        比较 a（斜率）就能判断它用的是不是 OpenAI 的分词器：
          a ≈ 1.00  → 与 OpenAI 同族
          a ≈ 1.55  → Anthropic 那类（中文更费 token）
        若模型声称是 Claude、斜率却是 1.00，就是"换成 GPT 系"的强证据。
        """
        if self._gated("分词器家族"):
            return {}
        model = self.models[0]
        enc = encoder_for(model) if "encoder_for" in globals() else _TOKEN_ENC
        if enc is None:
            self.skip("分词器家族", "未安装 tiktoken")
            return {}
        pts = []
        for lang, n, seed in (("en", 400, 9400), ("en", 1600, 10600),
                              ("zh", 140, 9140), ("zh", 280, 9280)):
            txt = unique_text(n, seed=seed, lang=lang)
            off = len(enc.encode(txt))
            r = self._small_call(model, txt, 1)
            tok = Adapter.input_tokens(as_json(r)) if r["status"] == 200 else None
            if isinstance(tok, int) and tok > 0 and off > 0:
                pts.append({"lang": lang, "chars": n, "official": off,
                            "relay": tok, "delta": tok - off})
        if len([p for p in pts if p["lang"] == "en"]) < 2:
            self.skip("分词器家族", "样本不足")
            return {}

        en = [p for p in pts if p["lang"] == "en"]
        zh = [p for p in pts if p["lang"] == "zh"]
        def slope(ps):
            if len(ps) < 2:
                return None
            (c1, o1, t1), (c2, o2, t2) = (ps[0]["chars"], ps[0]["official"], ps[0]["relay"]), \
                                         (ps[1]["chars"], ps[1]["official"], ps[1]["relay"])
            return round((t2 - t1) / (o2 - o1), 3) if o2 != o1 else None
        s_en, s_zh = slope(en), slope(zh)
        out(f"    {model:34} 斜率 en={s_en} zh={s_zh}  "
            + "  ".join(f"{p['chars']}字符 官方{p['official']}→上报{p['relay']}" for p in pts))

        import rp_official
        import rp_ref
        claimed = rp_official.claim_of(model)
        # 有该型号的标定参考值时，直接比 tokens/字符（比"相对 o200k 的比值"更准）
        ref = rp_ref.ref_for(model)
        if ref:
            import rp_official as _o
            pts_en = [p for p in pts if p["lang"] == "en"]
            pts_zh = [p for p in pts if p["lang"] == "zh"]
            if len(pts_en) >= 2:
                slope_char, _b = _o.fit_line([(x["chars"], x["relay"]) for x in pts_en])
                # 中文也要对得上：只放大中文的站不能算匹配
                slope_zh = None
                if len(pts_zh) >= 2:
                    slope_zh, _b2 = _o.fit_line([(x["chars"], x["relay"]) for x in pts_zh])
                dev_zh = rp_ref.deviation(slope_zh, ref[1]) if slope_zh else None
                if slope_char and dev_zh is None:
                    # 中文没采到：只能说英文对得上，不能说"整体匹配"
                    self.add("info", "TOKENIZER_FAMILY_MATCH",
                             f"英文分词 {slope_char} 与该型号标定 {ref[0]} 一致；"
                             f"**中文未采样**，未做中文比对", model)
                    self.evidence_ok = True
                    return {"slope_en": s_en, "slope_zh": s_zh, "claimed": claimed,
                            "points": pts, "model_ref": ref[0],
                            "observed": slope_char, "source": "relay-calibrated"}
                if slope_char and dev_zh is not None and dev_zh > rp_ref.TOLERANCE:
                    self.add("warn", "TOKENIZER_BILLING_ANOMALY",
                             f"英文分词 {slope_char} 与标定 {ref[0]} 相符，"
                             f"但中文 {slope_zh} 与标定 {ref[1]} 差 {dev_zh:.0%}；"
                             f"中文用户会被多收", model)
                    self.evidence_ok = True
                    return {"slope_en": s_en, "slope_zh": s_zh, "claimed": claimed,
                            "points": pts, "model_ref": ref[0],
                            "observed": slope_char, "dev_zh": dev_zh}
                if slope_char:
                    dev = rp_ref.deviation(slope_char, ref[0])
                    res_ref = {"model_ref": ref[0], "observed": slope_char,
                               "deviation": dev}
                    if dev is not None and 0.05 < dev <= rp_ref.TOLERANCE:
                        self.add("info", "TOKENIZER_MINOR_DEVIATION",
                                 f"分词 {slope_char} tokens/字符，比该型号标定 "
                                 f"{ref[0]} 高 {dev:.0%}；在容差内，但值得留意", model)
                        self.evidence_ok = True
                        return {"slope_en": s_en, "slope_zh": s_zh,
                                "claimed": claimed, "points": pts, **res_ref}
                    elif dev is not None and dev <= rp_ref.TOLERANCE:
                        self.add("info", "TOKENIZER_FAMILY_MATCH",
                                 f"分词 {slope_char} tokens/字符，与该型号标定值 "
                                 f"{ref[0]} 相差 {dev:.0%}，符合 Anthropic 特征", model)
                        self.evidence_ok = True
                        return {"slope_en": s_en, "slope_zh": s_zh,
                                "claimed": claimed, "points": pts, **res_ref}
                    self.add("warn", "TOKENIZER_BILLING_ANOMALY",
                             f"该型号标定值为 {ref[0]} tokens/字符，"
                             f"实测 {slope_char}（差 {dev:.0%}）；"
                             f"计量口径与该型号不符，不等于换模型", model)
                    self.evidence_ok = True
                    return {"slope_en": s_en, "slope_zh": s_zh,
                            "claimed": claimed, "points": pts, **res_ref}
        res = {"slope_en": s_en, "slope_zh": s_zh, "claimed": claimed, "points": pts}
        self.evidence_ok = True      # 有斜率就说明不是"什么都没测出来"
        if s_en is None:
            self.skip("分词器家族", "斜率算不出来")
            return res

        openai_like = abs(s_en - 1.0) <= 0.04 and (s_zh is None or s_zh <= 1.12)
        # zh 拿不到时，"en 略高于 1.0"本身就与 Anthropic 一致
        anthropic_like = ((0.98 <= s_en <= 1.15)
                          and (s_zh >= 1.25 if s_zh is not None else s_en > 1.02))

        if claimed == "openai" and openai_like:
            self.add("info", "TOKENIZER_FAMILY_MATCH",
                     f"分词器斜率 en={s_en}/zh={s_zh}，与 OpenAI 的 o200k 同族", model)
        elif claimed == "anthropic" and anthropic_like:
            self.add("info", "TOKENIZER_FAMILY_MATCH",
                     f"分词器斜率 en={s_en}/zh={s_zh}，符合 Anthropic 分词器特征"
                     f"（中文明显更费 token）", model)
        elif claimed == "anthropic" and openai_like:
            self.add("warn", "TOKENIZER_FAMILY_MISMATCH",
                     f"声称 Claude，但分词器斜率 en={s_en}/zh={s_zh} 与 OpenAI o200k 一致；"
                     f"Claude 的分词器在中文上要多花 30%+ token，这里没有这个特征", model)
        elif claimed == "openai" and anthropic_like:
            self.add("warn", "TOKENIZER_FAMILY_MISMATCH",
                     f"声称 GPT，但分词器斜率 en={s_en}/zh={s_zh} 呈现 Anthropic 特征"
                     f"（中文多花 token），不像 OpenAI o200k", model)
        else:
            # 既不是 OpenAI 也不是 Anthropic —— 可能是自研分词器。
            # 如果它明显比 o200k 费 token，那就是"计费放大"，值得 warn。
            if (claimed == "anthropic" and s_en is not None
                    and 1.20 <= s_en <= 1.50
                    and (s_zh is None or s_zh >= 1.40)):
                # 很像"还没进表的新一代 Claude"，不要一上来就说计费放大
                note = "（中文未采样，按英文特征归类）" if s_zh is None else ""
                self.add("info", "TOKENIZER_UNKNOWN_GENERATION",
                         f"斜率 en={s_en}/zh={s_zh} 与新一代 Claude 特征一致，"
                         f"但该型号还没标定；不能据此判定计费异常{note}", model)
            elif s_en is not None and s_en >= 1.10:
                self.add("warn", "TOKENIZER_BILLING_ANOMALY",
                         f"分词器斜率 en={s_en}，比 OpenAI o200k 多花 "
                         f"{(s_en - 1) * 100:.0f}% token；"
                         f"可能是自研分词器/计费放大，不等于换模型，但成本会变高",
                         model)
            elif s_en is not None and s_en <= 0.95:
                self.add("warn", "TOKENIZER_BILLING_ANOMALY",
                         f"分词器斜率 en={s_en}，比 o200k 少报 token，"
                         f"计量口径异常（可能少计或分桶不同）", model)
            else:
                self.add("info", "TOKENIZER_PROFILE_UNKNOWN",
                         f"分词器斜率 en={s_en}/zh={s_zh}，无法归入已知家族", model)
        return res

    def s16_cache(self) -> dict:
        if self._gated("缓存行为"):
            return {}
        if self._net_guard("缓存行为"):
            return {}
        self.step("缓存行为 · cached_tokens 是否真的省钱")
        txt, real = unique_token_text(1200, seed=4242)
        res = {}
        for model in self.deep_models(4):
            fam = self.family(model)
            def call():
                return self._small_call(model, txt, 4)
            r1 = call()
            if r1["status"] != 200:
                continue
            p1, c1 = self._usage_fields(as_json(r1))
            time.sleep(0.4)
            r2 = call()
            if r2["status"] != 200:
                continue
            p2, c2 = self._usage_fields(as_json(r2))
            if not isinstance(p1, int) or not isinstance(p2, int):
                continue
            res[model] = {"real": real, "cold": {"prompt": p1, "cached": c1},
                          "warm": {"prompt": p2, "cached": c2}}
            hit = c2 or 0
            # 注意：扣除式计费下 prompt_tokens 只算新增部分，cached 可以大于 prompt，
            # 这是正常的。只有缓存命中数超过冷启动总量才叫矛盾。
            if hit > p1 * 1.5:
                self.add("warn", "CACHE_INCONSISTENT",
                         f"cached_tokens={hit} 超过冷启动 prompt_tokens={p1}，字段自相矛盾",
                         model)
                continue
            if not hit:
                out(f"    {model:34} 冷={p1} 热={p2}  未命中缓存")
                self.add("info", "CACHE_NOT_USED",
                         f"同一 1200 token prompt 连发两次都没命中缓存（冷={p1} 热={p2}）", model)
                continue
            style = "deducted" if p2 < p1 * 0.8 else "priced"
            res[model]["style"] = style
            out(f"    {model:34} 冷={p1} 热={p2}  命中={hit}  风格={style}")
            if style == "deducted":
                self.add("info", "CACHE_BILLED_DEDUCTED",
                         f"命中 {hit} token 后 prompt_tokens 从 {p1} 降到 {p2}，"
                         f"命中后上报量降低；实际折扣需对账", model)
            else:
                self.add("info", "CACHE_BILLED_IN_PRICE",
                         f"命中 {hit} token，但 prompt_tokens 仍是 {p2}（≈冷启动 {p1}）——"
                         f"折扣体现在价格而不是计数里，具体打几折只能看账单", model)
        return res

    def _cap_one(self, model, caps):
        fam = self.family(model)
        rows = []
        for cap in caps:
            if self.cancel():
                raise Cancelled()
            r = (self.a.anthropic(model, "数到一百", cap) if fam == "anthropic"
                 else self.a.openai_chat(model, "数到一百", cap))
            if r["status"] != 200:
                continue
            b = as_json(r)
            u = b.get("usage") or {}
            rep = u.get("completion_tokens")
            if not isinstance(rep, int):
                rep = u.get("output_tokens")
            if not isinstance(rep, int):
                continue
            ok, why = usage_math(u)
            rows.append({"cap": cap, "reported": rep, "math_ok": ok, "math_why": why})
            time.sleep(0.15)
        return rows

    def s15_output(self, caps=(2, 8, 32)) -> dict:
        if self._gated("输出侧约束"):
            return {}
        """输出侧约束：设了 max_tokens 就该被遵守。

        很多中转站把 max_tokens 当摆设，实际按自己的节奏生成，多出来的
        输出 token 照样计费。输入侧检查完全看不出这一点。
        """
        if self._net_guard("输出侧约束"):
            return {}
        self.step("输出侧约束 · max_tokens 是否被遵守")
        res = {}
        ms = self.deep_models(6)
        results = self._pmap(lambda m: self._cap_one(m, caps), ms)
        for model, rows in zip(ms, results):
            if not isinstance(rows, list) or not rows:
                out(f"    {model:34} 不可测")
                continue
            res[model] = rows
            desc = "  ".join(f"cap={r['cap']}→{r['reported']}" for r in rows)
            tol = self.th["output_cap_tolerance"]
            over = [r for r in rows
                    if r["reported"] > max(r["cap"] * tol, r["cap"] + 10)]
            out(f"    {model:34} {desc}  {'✓ 守约' if not over else '✗ 超发'}")
            bad_math = [r for r in rows if r.get("math_ok") is False]
            if bad_math:
                self.add("warn", "USAGE_ARITHMETIC_BROKEN",
                         f"usage 内部对不上：{bad_math[0]['math_why']}。"
                         f"请核对计量字段；该差异不等于实际多扣费", model)
            if over:
                worst = max(over, key=lambda r: r["reported"] / max(1, r["cap"]))
                self.add("bad", "MAX_TOKENS_IGNORED",
                         f"设 max_tokens={worst['cap']}，实际消耗 {worst['reported']} 个输出 token"
                         f"（为限制的 {worst['reported'] / worst['cap']:.1f} 倍）。"
                         f"输出侧完全不受约束，账单无法预估", model)
        if _TOKEN_ENC is not None:
            self._output_honesty(res)
        return res

    def _output_honesty(self, res: dict) -> None:
        """输出 token 是否与真实文本量匹配。

        难点：推理模型的 completion_tokens 含隐藏推理，不能直接和文本比。
        做法是尽量把 reasoning/thinking 字段扣掉再比；扣不掉就只报"无法核实"。
        """
        for model in self.deep_models(4):
            fam = self.family(model)
            # 确定性任务：让它重复同一个词固定次数，输出长度可精确预期，
            # 不依赖模型"愿不愿意说真话"，也不会因为自由发挥而漂移。
            prompt = ("请把单词 HELLO 重复输出 30 次，用空格分隔，"
                      "不要输出任何其他内容。")
            r = (self.a.anthropic(model, prompt, 64) if fam == "anthropic"
                 else self.a.openai_chat(model, prompt, 64))
            if r["status"] != 200:
                continue
            b = as_json(r)
            u = b.get("usage")
            if not isinstance(u, dict):
                continue
            reported = u.get("completion_tokens")
            if not counter(reported):
                reported = u.get("output_tokens")
            if not counter(reported):
                continue
            text = Adapter.output_text(b) or ""
            real = exact_token_count(text)
            if not real:
                continue
            reasoning = None
            for key in ("completion_tokens_details", "output_tokens_details"):
                d = u.get(key)
                if isinstance(d, dict):
                    for k in ("reasoning_tokens", "thinking_tokens"):
                        if counter(d.get(k)):
                            reasoning = d[k]
                            break
                if reasoning is not None:
                    break
            effective = reported - (reasoning or 0)
            if not isinstance(res.get(model), list):
                res.setdefault(model, [])

            gap = reported - real - (reasoning or 0)
            if reasoning is None and reported > real * 5:
                self.add("info", "OUTPUT_UNVERIFIABLE",
                         f"确定性任务下正文只有 {real} token，却上报 {reported} token"
                         f"（差 {gap}）；响应没有 reasoning_tokens 字段，差额来源无法核实。"
                         f"要证伪需要站方开放 logprobs", model)
            elif reasoning is not None and effective > real * 2:
                self.add("warn", "OUTPUT_INFLATED",
                         f"确定性任务下正文 {real} token，扣掉 {reasoning} 个推理 token 后"
                         f"仍上报 {effective} 个 —— 差额 {gap} 无法解释", model)
            elif reasoning is not None and real * 0.5 <= effective <= real * 2:
                self.add("info", "OUTPUT_HONEST",
                         f"确定性任务下输出 {reported} = 正文 {real} + 推理 {reasoning}，"
                         f"差额 {gap} 在噪声范围内", model)

