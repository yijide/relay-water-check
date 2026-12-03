# -*- coding: utf-8 -*-
"""rp_probe_tier —— 模型分层画像 + 跨站输出比对（s19 / s20）。

两个盲区的补丁：

1. **同族降级**：同一站把 Haiku 当 Opus 卖，分词器完全一样，前面的检查全过。
   这里用"同站多型号的响应长度 / 延迟 / 输出 token"做弱信号——
   如果三个档次的模型表现几乎一模一样，值得怀疑。**只能给 info/warn，不能给 bad。**

2. **多站同一上游**：三个站如果转卖同一家上游，输出会高度相似。
   同一 prompt 打多个站，比较归一化后的文本相似度。
"""
from __future__ import annotations

import difflib

import rp_core
from rp_core import *                       # noqa: F401,F403

TIER_PROMPT = ("请用恰好三句话解释什么是二分查找，不要用列表，"
               "不要加标题，直接给答案。")
# 必须是**开放式**问题：照抄类任务任何模型都会给出同一句话，相似度没有意义。
# 开放式问题下，两个独立上游的措辞本该不同；逐字相同才可疑。
PEER_PROMPT = ("用一句话解释为什么冬天的白天比夏天短。"
               "只给一句话，不要解释，不要列点。")


def _norm(text: str) -> str:
    return " ".join((text or "").lower().split())


class TierMixin:
    def s19_tier_profile(self) -> dict:
        """同站多型号的分层画像（降级检测）。"""
        if self._gated("模型分层画像"):
            return {}
        models = [m for m in self.models if self.family(m) == "anthropic"] or list(self.models)
        if len(models) < 2:
            self.skip("模型分层画像", "需要 ≥2 个模型才能比较档次")
            return {}
        self.step("模型分层画像 · 同站不同型号的表现是否雷同")
        rows = {}
        for m in models[:3]:
            r = self._small_call(m, TIER_PROMPT, 300)
            if r["status"] != 200:
                continue
            body = as_json(r)
            text = Adapter.output_text(body)          # 别叫 out，会遮住打印函数
            u = body.get("usage") or {}
            rows[m] = {"chars": len(text),
                       "out_tokens": u.get("completion_tokens")
                       or u.get("output_tokens") or 0,
                       "dt": round(r.get("dt") or 0, 2),
                       "text": _norm(text)[:400]}
            out(f"    {m:34} 输出 {rows[m]['chars']} 字 / "
                f"{rows[m]['out_tokens']} token / {rows[m]['dt']}s")

        if len(rows) < 2:
            self.skip("模型分层画像", "有效样本不足")
            return {}

        # 两两比较：文本相似度 + 长度比
        pairs = []
        keys = list(rows)
        for i in range(len(keys)):
            for j in range(i + 1, len(keys)):
                a, b = rows[keys[i]], rows[keys[j]]
                sim = round(difflib.SequenceMatcher(
                    None, a["text"], b["text"]).ratio(), 3)
                ratio = round(max(a["chars"], b["chars"])
                              / max(1, min(a["chars"], b["chars"])), 2)
                pairs.append({"a": keys[i], "b": keys[j], "sim": sim,
                              "len_ratio": ratio})
        top = max(pairs, key=lambda p: p["sim"])
        if top["sim"] >= 0.95 and top["len_ratio"] <= 1.15:
            self.add("info", "MODEL_TIER_COLLAPSE",
                     f"`{top['a']}` 与 `{top['b']}` 的回答相似度 {top['sim']}、"
                     f"长度比 {top['len_ratio']}；**这只是相似度提示，不能判定降级**"
                     f"（速度/长度/相似度三项已被实测证伪，见 limitations.md）",
                     top["a"])
        else:
            self.add("info", "MODEL_TIER_DISTINCT",
                     f"不同档次回答差异明显（最高相似度 {top['sim']}），"
                     f"未见降级迹象")
        return {"rows": {k: {kk: vv for kk, vv in v.items() if kk != "text"}
                         for k, v in rows.items()}, "pairs": pairs}

    def s20_peer_compare(self) -> dict:
        """跨站输出比对：多个站对同一 prompt 的回答有多像。"""
        if self._gated("跨站输出比对"):
            return {}
        peers = getattr(self, "peers", None) or {}
        if not peers:
            return {}
        self.step("跨站输出比对 · 同一 prompt 在不同站的回答相似度")
        mine = None
        r = self._small_call(self.models[0], PEER_PROMPT, 120)
        if r["status"] == 200:
            mine = _norm(Adapter.output_text(as_json(r)))
        if not mine:
            self.skip("跨站输出比对", "目标站没拿到输出")
            return {}

        res, best = {}, None
        target = self.models[0]
        for name, (base, key) in peers.items():
            h = rp_core.Http(base, key, timeout=90, retries=1)
            model = target
            rp = _peer_call(h, self, model, PEER_PROMPT)
            if rp["status"] in (404, 400, 503):
                # 各站模型命名不一致：退回"同族前缀"或第一个 Claude
                alt = _resolve_peer_model(h, target)
                if alt and alt != target:
                    model = alt
                    rp = _peer_call(h, self, model, PEER_PROMPT)
            if rp["status"] != 200:
                res[name] = {"ok": False, "status": rp["status"]}
                out(f"    {name:14} 不可用（HTTP {rp['status']}，model={model}）")
                continue
            text = _norm(Adapter.output_text(as_json(rp)))
            sim = round(difflib.SequenceMatcher(None, mine, text).ratio(), 3)
            res[name] = {"ok": True, "sim": sim, "chars": len(text), "model": model}
            out(f"    {name:14} 相似度 {sim}（{len(text)} 字，model={model}）")
            if best is None or sim > best["sim"]:
                best = {"name": name, "sim": sim}

        if not any(v.get("ok") for v in res.values()):
            self.add("info", "PEER_UNAVAILABLE", "所有对比站点都不可用")
            return {"peers": res}

        if best and best["sim"] >= 0.98:
            self.add("warn", "PEER_IDENTICAL_OUTPUT",
                     f"与 `{best['name']}` 的输出几乎逐字相同（相似度 {best['sim']}）；"
                     f"两个独立上游不该这样，可能是同一家转卖或共享缓存",
                     self.models[0])
        else:
            self.add("info", "PEER_OUTPUT_DIFFERS",
                     f"与对比站的输出不同（最高相似度 {best['sim'] if best else '-'}），"
                     f"不像是同一份缓存")
        return {"peers": res, "best": best}

def _peer_call(h, probe, model: str, prompt: str):
    """按模型家族选端点：Claude 优先 /v1/messages。"""
    if probe.family(model) == "anthropic":
        return h.post("/v1/messages",
                      {"model": model, "max_tokens": 120,
                       "messages": [{"role": "user", "content": prompt}]},
                      extra_headers={"anthropic-version": "2023-06-01"})
    return h.post("/v1/chat/completions",
                  {"model": model, "max_tokens": 120,
                   "messages": [{"role": "user", "content": prompt}]})


def _resolve_peer_model(h, target: str) -> str:
    """对手站的模型名可能不一样，按"同族关键字"找一个可用的。"""
    r = h.get("/v1/models")
    if r["status"] != 200:
        return ""
    ids = [m.get("id") for m in (as_json(r).get("data") or [])
           if isinstance(m, dict) and m.get("id")]
    low = (target or "").lower()
    is_claude = "claude" in low
    if is_claude:
        # 只找 Claude，别拿 GPT 去比 Claude
        for kw in ("opus", "sonnet", "haiku"):
            if kw in low:
                hit = [i for i in ids if kw in i.lower() and "claude" in i.lower()]
                if hit:
                    return hit[0]
        cl = [i for i in ids if "claude" in i.lower()]
        return cl[0] if cl else ""
    for kw in ("gpt", "o3", "o4"):
        if kw in low:
            hit = [i for i in ids if kw in i.lower()]
            if hit:
                return hit[0]
    return ""
