# -*- coding: utf-8 -*-
"""rp_compare —— 多个中转站横向对比：谁便宜、谁稳、谁适合进项目。

不依赖 Probe 的完整流水线：每个站只跑一组**等价的轻量探针**，
保证横向可比（同一模型名、同一 prompt、同一预算）。

维度：
- 可用性：请求成功率、p50 延迟
- 计量：小 prompt 的固定 token 开销（直接影响短请求成本）
- 能力：流式、工具调用、count_tokens
- 价格：/v1/models 里若带 pricing 就换算成"每 1000 次短请求的成本"
"""
from __future__ import annotations

import json
import statistics
import time

import rp_core

TINY = "hi"
MEDIUM = ("用一句话解释什么是二分查找，不要用列表，不要加标题。")
TOOLS = [{"type": "function",
          "function": {"name": "get_weather",
                       "description": "查天气",
                       "parameters": {"type": "object",
                                      "properties": {"city": {"type": "string"}},
                                      "required": ["city"]}}}]


def _call(h, model, prompt, max_tokens=64, stream=False):
    """Claude 类模型先走 /v1/messages，失败再回退 chat/completions。"""
    t0 = time.time()
    if "claude" in (model or "").lower():
        r = h.post("/v1/messages",
                   {"model": model, "max_tokens": max_tokens,
                    "messages": [{"role": "user", "content": prompt}]},
                   extra_headers={"anthropic-version": "2023-06-01"})
    else:
        r = h.post("/v1/chat/completions",
                   {"model": model, "max_tokens": max_tokens,
                    "messages": [{"role": "user", "content": prompt}],
                    "stream": bool(stream)})
    r["wall"] = round(time.time() - t0, 2)
    return r


def _price_of(catalog, model):
    from rp_probe_judge import JudgeMixin
    for m in catalog.get('data') or []:
        if isinstance(m, dict) and m.get('id') == model:
            return JudgeMixin.parse_pricing(m)
    return None


def probe_site(name, base, key, model, timeout=90):
    """对一个站跑标准探针。返回可直接进表格的 dict。"""
    res = {"name": name, "base": base, "model": model, "ok": False,
           "success": 0, "total": 0, "latencies": [], "overhead": None,
           "stream": False, "tools": False, "count_tokens": None,
           "price": None, "errors": []}
    try:
        h = rp_core.Http(base, key, timeout=timeout, retries=1)
        r0 = h.get("/v1/models")
        res["total"] += 1
        if r0["status"] == 200:
            res["success"] += 1
        else:
            res["errors"].append(f"models {r0['status']}")
        res["price"] = _price_of(rp_core.as_json(r0), model) if r0["status"] == 200 else None

        # 1) 极短请求：固定开销 + 延迟
        r1 = _call(h, model, TINY, 8)
        res["total"] += 1
        if r1["status"] == 200:
            res["success"] += 1
            res["latencies"].append(r1["wall"])
            tok = rp_core.Adapter.input_tokens(rp_core.as_json(r1))
            if isinstance(tok, int):
                res["overhead"] = tok
        else:
            res["errors"].append(f"tiny {r1['status']}")

        # 2) 中等请求：延迟样本
        r2 = _call(h, model, MEDIUM, 200)
        res["total"] += 1
        if r2["status"] == 200:
            res["success"] += 1
            res["latencies"].append(r2["wall"])
        else:
            res["errors"].append(f"medium {r2['status']}")

        # 3) 流式：按家族选端点，且必须收到**带内容的** delta
        is_claude = "claude" in (model or "").lower()
        if is_claude:
            r3 = h.stream("/v1/messages",
                          {"model": model, "max_tokens": 100, "stream": True,
                           "messages": [{"role": "user", "content": MEDIUM}]},
                          extra_headers={"anthropic-version": "2023-06-01"})
        else:
            r3 = h.stream("/v1/chat/completions",
                          {"model": model, "max_tokens": 100, "stream": True,
                           "messages": [{"role": "user", "content": MEDIUM}]})
        res["total"] += 1
        content = 0
        try:
            resp = (r3 or {}).get("resp")
            if resp is not None:
                for line in resp:
                    low = line if isinstance(line, bytes) else str(line).encode()
                    if not low.startswith(b'data:'):
                        continue
                    try:
                        event = json.loads(low[5:].strip())
                    except (ValueError, UnicodeError):
                        continue
                    if not isinstance(event, dict):
                        continue
                    delta = event.get('delta') or {}
                    if is_claude and event.get('type') == 'content_block_delta':
                        text = delta.get('text') or delta.get('thinking')
                    else:
                        choices = event.get('choices') or [{}]
                        text = (choices[0].get('delta') or {}).get('content')
                    if isinstance(text, str) and text:
                        content += 1
                    if content >= 1:
                        break
        except Exception:                       # noqa: BLE001
            content = 0
        finally:
            if resp is not None:
                resp.close()
        if r3.get("status") == 200 and content >= 1:
            res["success"] += 1
            res["stream"] = True
        else:
            res["errors"].append(f"stream {r3.get('status')}/delta={content}")

        # 4) 工具调用：Claude 走 messages，且强制要求调用
        if is_claude:
            r4 = h.post("/v1/messages",
                        {"model": model, "max_tokens": 100,
                         "tools": [{"name": "get_weather",
                                    "description": "查天气",
                                    "input_schema": {"type": "object",
                                                     "properties": {"city": {"type": "string"}},
                                                     "required": ["city"]}}],
                         "tool_choice": {"type": "tool", "name": "get_weather"},
                         "messages": [{"role": "user", "content": "北京天气怎么样？"}]},
                        extra_headers={"anthropic-version": "2023-06-01"})
        else:
            r4 = h.post("/v1/chat/completions",
                        {"model": model, "max_tokens": 100,
                         "messages": [{"role": "user", "content": "北京天气怎么样？"}],
                         "tools": TOOLS,
                         "tool_choice": {"type": "function",
                                         "function": {"name": "get_weather"}}})
        res["total"] += 1
        if r4["status"] == 200:
            res["success"] += 1
            body = rp_core.as_json(r4) or {}
            if is_claude:
                res["tools"] = any(b.get("type") == "tool_use"
                                   for b in (body.get("content") or [])
                                   if isinstance(b, dict))
            else:
                msg = ((body.get("choices") or [{}])[0].get("message") or {})
                res["tools"] = bool(msg.get("tool_calls"))
        else:
            res["errors"].append(f"tools {r4['status']}")

        # 5) count_tokens：只对 Claude 有意义，且不计入成功率（GPT 站不该被扣分）
        if "claude" in (model or "").lower():
            r5 = h.post("/v1/messages/count_tokens",
                        {"model": model,
                         "messages": [{"role": "user", "content": MEDIUM}]},
                        extra_headers={"anthropic-version": "2023-06-01"})
            res["count_tokens"] = (r5["status"] == 200)
    except Exception as e:                      # noqa: BLE001
        res["errors"].append(f"{type(e).__name__}: {e}"[:80])

    res["ok"] = res["success"] > 0
    res["rate"] = round(res["success"] / max(1, res["total"]), 2)
    res["p50"] = (round(statistics.median(res["latencies"]), 2)
                  if res["latencies"] else None)
    return res


def score_of(row) -> float:
    """综合分（0~100）：可用性 45 + 延迟 25 + 固定开销 15 + 能力 15。"""
    s = row["rate"] * 45
    p50 = row.get("p50")
    if p50 is not None:
        s += max(0.0, 25 * (1 - min(p50, 20) / 20))
    oh = row.get("overhead")
    if isinstance(oh, int):
        s += max(0.0, 15 * (1 - min(oh, 2000) / 2000))
    # count_tokens 只有 Claude 侧才有；GPT 站天然没有，不能因此扣分
    caps = [1 if row.get("stream") else 0, 1 if row.get("tools") else 0]
    if row.get("count_tokens") is not None:
        caps.append(1 if row.get("count_tokens") else 0)
    s += 15 * (sum(caps) / max(1, len(caps)))
    return round(s, 1)


def render(rows) -> str:
    rows = sorted(rows, key=lambda r: score_of(r), reverse=True)
    L = ["## 中转站横向对比\n",
         "> 这是**可用性 / 性能 / 能力**的参考排名，"
         "**不是掺水结论**；综合分是加权和，不代表模型质量。\n",
         "| 排名 | 站点 | 模型 | 综合分 | 成功率 | p50 延迟 | 固定开销 | 流式 | 工具 | count_tokens |",
         "|---|---|---|---|---|---|---|---|---|---|"]
    for i, r in enumerate(rows, 1):
        L.append(f"| {i} | `{r['name']}` | `{r.get('model', '-')}` | "
                 f"**{score_of(r)}** | {r['rate']:.0%} | "
                 f"{r.get('p50') or '-'}s | {r.get('overhead') or '-'} tok | "
                 f"{'✓' if r.get('stream') else '✗'} | "
                 f"{'✓' if r.get('tools') else '✗'} | "
                 f"{'✓' if r.get('count_tokens') else ('—' if r.get('count_tokens') is None else '✗')} |")
    L.append("")
    priced = [r for r in rows if r.get("price")]
    if priced:
        L.append("### 价格（来自各站 /v1/models 的 pricing 字段）\n")
        L.append("| 站点 | 币种 | 输入/1M | 输出/1M |")
        L.append("|---|---|---|---|")
        for r in priced:
            p = r['price']
            vals = [p.get(k) if p.get(k) is not None else '—' for k in ('currency','in_per_1m','out_per_1m')]
            L.append(f"| `{r['name']}` | " + ' | '.join(map(str, vals)) + ' |')
        L.append("")
    else:
        L.append("> 各站 `/v1/models` 都没有返回 pricing 字段，"
                 "所以只能比较「固定开销」（非实际扣费），无法给出单价。\n")
    bad = [r for r in rows if r.get("errors")]
    if bad:
        L.append("### 失败详情\n")
        for r in bad:
            L.append(f"- `{r['name']}`：{'；'.join(r['errors'][:3])}")
        L.append("")
    return "\n".join(L)


def run_compare(target, peers) -> dict:
    """target = (name, base, key, model)；peers = [(name, base, key, model), ...]"""
    rows = [probe_site(*target)]
    for p in peers:
        rows.append(probe_site(*p))
    return {"rows": rows,
            "ranked": [{"name": r["name"], "score": score_of(r)} for r in
                       sorted(rows, key=score_of, reverse=True)]}
