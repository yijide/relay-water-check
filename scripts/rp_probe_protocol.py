# -*- coding: utf-8 -*-
"""rp_probe_protocol —— 协议层：模型目录、端点探测、流式骨架、跨协议、工具调用。"""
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


class ProtocolMixin:
    def s1_models(self) -> list[str]:
        self.step("连通性与模型目录")
        res = self.http.get("/v1/models")
        if res["status"] != 200:
            hint = _err_hint(res)
            if is_credit_error(hint):
                self.add("fail", "BALANCE_EXHAUSTED",
                         "账户余额不足，连模型列表都被计费闸门拦截")
                out("    ✗ 账户余额不足 —— 请先充值再检测")
            else:
                self.add("fail", "NO_MODELS", f"/v1/models 不可用（{hint}）")
                out(f"    ✗ /v1/models 失败：{hint}")
            return []
        body = as_json(res)
        data = body.get("data") or body.get("models") or []
        ids = []
        for m in data if isinstance(data, list) else []:
            if isinstance(m, dict):
                mid = m.get("id") or m.get("name")
                if isinstance(mid, str) and mid:
                    ids.append(mid)
                    self.model_meta[mid] = m
            elif isinstance(m, str):
                ids.append(m)
        ids = [i for i in ids if i]
        out(f"    ✓ 共 {len(ids)} 个模型")
        if ids:
            out("    " + ", ".join(ids[:40]) + (" …" if len(ids) > 40 else ""))
        # 目录里如果出现多家厂商，说明是聚合站
        fams = set()
        for i in ids:
            if re.search(r"claude|opus|sonnet|haiku", i, re.I): fams.add("anthropic")
            if re.search(r"gpt|o[1-9]|codex", i, re.I): fams.add("openai")
            if re.search(r"gemini", i, re.I): fams.add("gemini")
            if re.search(r"deepseek|qwen|glm|kimi|doubao|ernie", i, re.I): fams.add("cn")
        if len(fams) > 1:
            self.add("info", "MULTI_VENDOR",
                     f"目录同时包含 {sorted(fams)}，是聚合中转站")
        return ids

    def s2_protocol(self) -> dict:
        if self._gated("协议端点探测"):
            return {}
        self.step("协议端点探测")
        avail = {"openai_chat": None, "anthropic": None, "responses": None}
        errors = []
        sample = self.models[0] if self.models else "gpt-4o-mini"
        r = self._small_call(sample, "hi", 8, kind="chat")
        avail["openai_chat"] = (r["status"] == 200)
        if not avail["openai_chat"]:
            hint = _err_hint(r)
            errors.append(hint)
            out(f"    /v1/chat/completions : ✗ {hint}")
            # 上游整体挂了（超时 / 502 upstream_error）时，另外两个入口同一个上游，
            # 再各等一次超时毫无意义，直接判定不可用
            if is_credit_error(hint):
                self.add("fail", "BALANCE_EXHAUSTED",
                         f"额度/余额不足（{hint[:80]}），无法继续检测")
                raise RelayDown("额度不足，无法继续检测", errors)
            if re.search(r"upstream_error|upstream request failed|超时|timed? ?out|TimeoutError|\b50[234]\b",
                         hint, re.I):
                raise RelayDown("上游请求失败，服务无法提供任何模型输出", errors)
        else:
            out("    /v1/chat/completions : ✓")

        if (getattr(self, "low_quota", False) or getattr(self, "focus", None)) \
                and avail.get("openai_chat"):
            # 低配额模式：chat 能用就不再探另外两个入口，省下 2 次请求。
            # 如果 chat 不通，继续往下走——单端点失败不能判"整站不可用"。
            out("    /v1/messages        : (低配额模式跳过)")
            out("    /v1/responses        : (低配额模式跳过)")
            return avail

        claude = next((m for m in self.models if self.family(m) == "anthropic"), None)
        if claude:
            r = self._small_call(claude, "hi", 8, kind="messages")
            avail["anthropic"] = (r["status"] == 200)
            if not avail["anthropic"]:
                errors.append(_err_hint(r))
            out(f"    /v1/messages        : {'✓' if avail['anthropic'] else '✗ ' + str(r['error'])}")
        else:
            avail["anthropic"] = None

        r = self.http.post("/v1/responses",
                           {"model": sample, "input": "hi", "max_output_tokens": 64})
        avail["responses"] = (r["status"] == 200)
        if not avail["responses"]:
            errors.append(_err_hint(r))
        out(f"    /v1/responses        : {'✓' if avail['responses'] else '✗'}")

        # 三个入口全挂：先分清"没额度"还是"真挂了"
        if not any(avail.values()):
            if any(is_credit_error(e) for e in errors):
                self.add("fail", "BALANCE_EXHAUSTED",
                         "额度/余额不足，所有请求被计费闸门拦截，无法得出任何模型层面的结论")
                raise RelayDown("额度不足，无法继续检测", errors)
            raise RelayDown("所有协议端点都不可用", errors)
        return avail

    def _stream_responses(self, model: str) -> dict:
        """OpenAI Responses 接口的流式骨架（很多站只在 chat 上实现了流式）。"""
        payload = {"model": model, "input": "用一句话解释快速排序",
                   "stream": True, "max_output_tokens": 120}
        t0 = time.time()
        r = self.http.stream("/v1/responses", payload)
        if not r.get("resp"):
            return {"ok": False, "error": _err_hint(r) or r.get("error"), "events": [],
                    "deltas": 0, "ttft": None, "duration": round(time.time() - t0, 2)}
        events, deltas, arrivals = [], 0, []
        for line in r["resp"]:
            sline = line.decode("utf-8", "replace").strip()
            if sline.startswith("event:"):
                ev = sline[6:].strip()
                if ev:
                    events.append(ev)
                continue
            if not sline.startswith("data:"):
                continue
            raw = sline[5:].strip()
            if raw == "[DONE]":
                break
            try:
                j = json.loads(raw)
            except Exception:
                continue
            t = j.get("type") or ""
            if t:
                events.append(t)
            if t.endswith("output_text.delta") or t.endswith("text.delta"):
                deltas += 1
                arrivals.append(time.time())
        dur = max(0.0, time.time() - t0)
        return {"ok": deltas > 0, "events": sorted(set(events)), "deltas": deltas,
                "ttft": round(arrivals[0] - t0, 2) if arrivals else None,
                "duration": round(dur, 2)}

    def s8_stream(self) -> dict:
        if self._gated("流式 SSE 骨架"):
            return {}
        if self._net_guard("流式 SSE 骨架"):
            return {}
        res = {}
        seen_openai = 0
        for model in self.deep_models(6):
            fam = self.family(model)
            if fam == "anthropic":
                payload = {"model": model, "max_tokens": 80, "stream": True,
                           "messages": [{"role": "user", "content": "用一句话解释快速排序"}]}
                t0 = time.time()
                r = self.http.stream("/v1/messages", payload,
                                     extra_headers={"anthropic-version": "2023-06-01"})
                events, ids, arrivals = [], set(), []
                if r.get("resp"):
                    for line in r["resp"]:
                        s = line.decode("utf-8", "replace").strip()
                        if s.startswith("event:"):
                            events.append(s[6:].strip())
                        elif s.startswith("data:"):
                            try:
                                j = json.loads(s[5:].strip())
                                if j.get("type") == "message_start":
                                    ids.add((j.get("message") or {}).get("id"))
                                if j.get("id"):
                                    ids.add(j["id"])
                                if j.get("type") == "content_block_delta":
                                    d = j.get("delta") or {}
                                    if d.get("text"):
                                        arrivals.append(time.time())
                            except Exception:
                                # 单帧 JSON 坏了不该终止整条流，跳过继续读
                                pass
                dur = max(0.0, time.time() - t0)
                span = arrivals[-1] - arrivals[0] if len(arrivals) > 1 else 0.0
                burst = len(arrivals) >= 20 and dur > 2.0 and span < 0.15 * dur
                need = {"message_start", "content_block_start", "content_block_delta",
                        "message_stop"}
                ok = need.issubset(set(events))
                res[model] = {"events": sorted(set(events)), "ok": ok,
                              "chunks": len(arrivals), "duration": round(dur, 2),
                              "span": round(span, 2),
                              "ttft": round(arrivals[0] - t0, 2) if arrivals else None,
                              "burst": burst}
                out(f"    {model:34} {'✓' if ok else '✗'} 事件={sorted(set(events))}"
                    f" 帧={len(arrivals)} TTFT={res[model]['ttft']}s span={span:.2f}s")
                if not ok and events:
                    self.add("warn", "SSE_SHAPE", f"Anthropic 事件序列缺失：{sorted(set(events))}", model)
                if burst:
                    self.add("info", "STREAM_BURST",
                             f"首字后 {span:.2f}s 内回放完 {len(arrivals)} 帧"
                             f"（总耗时 {dur:.2f}s），是先聚合再回放，不是真流式", model)
            else:
                payload = {"model": model, "max_tokens": 80, "stream": True,
                           "messages": [{"role": "user", "content": "用一句话解释快速排序"}]}
                t0 = time.time()
                r = self.http.stream("/v1/chat/completions", payload)
                chunks = 0
                arrivals = []
                id_prefixes = set()
                extra_leak = False
                upstream_error = False
                if not r.get("resp"):
                    hint = _err_hint(r)
                    out(f"    {model:34} 流式请求失败：{hint}")
                    if is_credit_error(hint):
                        if "BALANCE_EXHAUSTED" not in {x["code"] for x in self.findings}:
                            self.add("fail", "BALANCE_EXHAUSTED",
                                     f"额度不足导致流式请求被拒（{hint[:80]}）")
                    else:
                        self.add("warn", "STREAM_FAILED", f"流式请求失败：{hint}", model)
                    res[model] = {"chunks": 0, "error": r.get("error")}
                    time.sleep(0.2)
                    continue
                if r.get("resp"):
                    for line in r["resp"]:
                        s = line.decode("utf-8", "replace").strip()
                        if not s.startswith("data:"):
                            continue
                        d = s[5:].strip()
                        if d == "[DONE]":
                            break
                        try:
                            j = json.loads(d)
                        except Exception:
                            continue
                        chunks += 1
                        if j.get("id"):
                            id_prefixes.add(str(j["id"])[:8])
                        delta = ((j.get("choices") or [{}])[0].get("delta") or {})
                        if delta.get("content"):
                            arrivals.append(time.time())
                        if "extra_content" in d or "thought_signature" in d:
                            extra_leak = True
                        if "upstream_error" in d or "Upstream request failed" in d:
                            upstream_error = True
                dur = max(0.0, time.time() - t0)
                span = arrivals[-1] - arrivals[0] if len(arrivals) > 1 else 0.0
                burst = len(arrivals) >= 20 and dur > 2.0 and span < 0.15 * dur
                res[model] = {"chunks": chunks, "content_chunks": len(arrivals),
                              "id_prefixes": sorted(id_prefixes),
                              "extra_leak": extra_leak,
                              "upstream_error": upstream_error,
                              "duration": round(dur, 2), "span": round(span, 2),
                              "ttft": round(arrivals[0] - t0, 2) if arrivals else None,
                              "burst": burst}

                # Responses 接口单独探一次：只在 chat 上修好流式的站很常见
                if seen_openai < 3:
                    seen_openai += 1
                    rr = self._stream_responses(model)
                    res[model]["responses_stream"] = rr
                    if rr.get("ok"):
                        out(f"    {model:34} /v1/responses 流 ✓ 帧={rr['deltas']} "
                            f"TTFT={rr['ttft']}s")
                    elif rr.get("events"):
                        out(f"    {model:34} /v1/responses 流 △ 有事件无增量：{rr['events'][:5]}")
                        self.add("warn", "RESPONSES_STREAM_NO_DELTA",
                                 f"/v1/responses 支持流式但没吐任何增量事件"
                                 f"（收到 {rr['events'][:4]}），前端会一直转圈", model)
                    elif rr.get("error"):
                        self.add("info", "RESPONSES_STREAM_FAILED",
                                 f"/v1/responses 流式不可用（{str(rr['error'])[:60]}）", model)
                out(f"    {model:34} {chunks} 帧 id前缀={sorted(id_prefixes)}"
                    f" TTFT={res[model]['ttft']}s span={span:.2f}s"
                    + ("  🔴 extra_content" if extra_leak else "")
                    + ("  🔴 流内报上游失败" if upstream_error else ""))
                if len(id_prefixes) > 1:
                    self.add("warn", "ID_SWITCH",
                             f"同一条流里出现 {sorted(id_prefixes)} 多种 id 前缀，说明中间被改写", model)
                if extra_leak:
                    self.add("bad", "STREAM_LEAK", "流式帧里出现 extra_content/thought_signature", model)
                if upstream_error:
                    self.add("bad", "UPSTREAM_BROKEN",
                             "HTTP 200 之后流内报 upstream_error，模型实际没有产出", model)
                elif chunks and chunks <= 3:
                    self.add("warn", "STREAM_EMPTY",
                             f"整条流只有 {chunks} 帧，基本没有实际内容", model)
                if burst:
                    self.add("info", "STREAM_BURST",
                             f"首字后 {span:.2f}s 内回放完 {len(arrivals)} 个内容帧"
                             f"（总耗时 {dur:.2f}s），是先聚合再回放，不是真流式", model)
            time.sleep(0.2)
        return res

    def _probe_protocol(self, model: str, txt: str) -> dict:
        rows = {}
        r = self._small_call(model, txt, 4, timeout=60, kind="chat/completions")
        if r["status"] == 200:
            rep, cached = self._usage_fields(as_json(r))
            rows["chat/completions"] = {"reported": rep, "cached": cached}
        for attempt in range(self.scale_samples(4, floor=2)):   # 签名偶发出现（实测约 1/3）
            r = self._small_call(model, txt, 4, timeout=60, kind="messages")
            if r["status"] != 200:
                continue
            body = as_json(r)
            rep, cached = self._usage_fields(body)
            if attempt == 0:
                rows["messages"] = {"reported": rep, "cached": cached}
            vendors = set()
            empty_think = False
            for blk in (body.get("content") or []):
                if isinstance(blk, dict) and blk.get("type") == "thinking":
                    if not (blk.get("thinking") or "").strip():
                        empty_think = True
                    v = signature_vendor(blk.get("signature") or "")
                    if v != "unknown":
                        vendors.add(v)
            if vendors:
                rows.setdefault("messages", {})["sig_vendors"] = sorted(vendors)
            if empty_think:
                rows.setdefault("messages", {})["empty_think"] = True
        r = self.http.post("/v1/responses",
                           {"model": model, "input": txt, "max_output_tokens": 64},
                           timeout=45)
        if r["status"] == 200:
            rep, cached = self._usage_fields(as_json(r))
            rows["responses"] = {"reported": rep, "cached": cached}
        return rows

    def _s13_one(self, model):
        txt, real = unique_token_text(800, seed=8137)
        rows = self._probe_protocol(model, txt)
        return real, rows

    def s13_protocols(self) -> dict:
        if self._gated("跨协议对照"):
            return {}
        if self._net_guard("跨协议对照"):
            return {}
        self.step("跨协议对照 · 同一 prompt 走三种端点")
        ms = self.deep_models()
        results = self._pmap(self._s13_one, ms)
        res = {}
        for model, item in zip(ms, results):
            if not isinstance(item, tuple):
                continue
            real, rows = item
            vals = {}
            for k, v in rows.items():
                rep = v.get("reported")
                if not isinstance(rep, int):
                    continue
                # 明显低于真实 prompt 的上报值不可信（桩数据/没有真分词），不参与比较
                if real and rep < real * 0.3:
                    v["implausible"] = True
                    continue
                vals[k] = rep
            if len(vals) < 2:
                continue

            msg_rec = rows.get("messages") or {}
            sv = msg_rec.get("sig_vendors") or []
            empty_think = bool(msg_rec.get("empty_think"))
            expect_vendor = "anthropic" if self.family(model) == "anthropic" else "openai"

            if "fernet" in sv:
                detail = ("thinking 签名是 Fernet 令牌（0x80 + 当前时间戳 + IV + 密文 + HMAC），"
                          "是中转站本地加密生成的，不是任何厂商的原生签名")
                if empty_think:
                    detail += "；而且 thinking 正文为空 —— 这个 thinking 块完全是包装出来的"
                self.add("bad", "THINKING_RELAY_MADE", detail, model)
            else:
                known = [v for v in sv if v in ("anthropic", "openai")]
                foreign = [v for v in known if v != expect_vendor]
                if foreign:
                    self.add("bad", "SIGNATURE_FOREIGN_VENDOR",
                             f"声称是 {expect_vendor}，但 thinking 签名里的明文字段是 {foreign}",
                             model)
                elif known:
                    self.add("info", "SIGNATURE_VENDOR_OK",
                             f"thinking 签名来源与声称一致（{known}）", model)
                elif empty_think:
                    self.add("warn", "THINKING_EMPTY",
                             "返回了 thinking 块但正文为空（签名来源无法识别）", model)
                elif sv:
                    self.add("info", "SIGNATURE_UNRECOGNIZED",
                             f"签名格式无法识别（{sv}），既不能证实也不能证伪", model)

            res[model] = {"real": real, "endpoints": rows}
            out(f"    {model:34} " + "  ".join(f"{k}={v}" for k, v in vals.items()))
            self.endpoint_profile[model] = dict(vals)
            lo, hi = min(vals.values()), max(vals.values())
            low_name = min(vals, key=vals.get)
            high_name = max(vals, key=vals.get)
            self.endpoint_advice[model] = {
                "best": low_name, "best_tokens": lo,
                "worst": high_name, "worst_tokens": hi,
                "factor": round(hi / lo, 1),
            }
            if hi >= lo * 2 and hi - lo >= 500:
                # 同一个站里端点之间差 2 倍以上，就是站内自相矛盾，不需要外部基准
                self.add("warn", "PROTOCOL_ASYMMETRY",
                         f"同一 prompt 真实 {real} token：{low_name}={lo}，"
                         f"{high_name}={hi}，相差 {hi / lo:.1f}×。"
                         f"**优先用 /v1/{'messages' if low_name == 'messages' else low_name}**，"
                         f"同样的内容便宜 {hi / lo:.1f} 倍", model)
        self._fingerprint_alias(getattr(self, "_alias_answers", {}) or {})
        return res

    @staticmethod
    def _check_tool_args(args) -> tuple[bool, str]:
        if not isinstance(args, dict):
            return False, "arguments 不是 JSON 对象"
        if set(args.keys()) != {"city", "unit", "days"}:
            return False, f"字段集不符：{sorted(args.keys())}"
        if not isinstance(args.get("city"), str) or args["city"].strip().lower() != "shanghai":
            return False, f"city={args.get('city')!r}"
        if args.get("unit") not in ("celsius", "fahrenheit"):
            return False, f"unit={args.get('unit')!r} 不在 enum"
        d = args.get("days")
        if not isinstance(d, int) or isinstance(d, bool) or not (1 <= d <= 7):
            return False, f"days={d!r} 不是 1-7 的整数"
        return True, "ok"

    def s14_tools(self) -> dict:
        if self._gated("工具调用保真度"):
            return {}
        if self._net_guard("工具调用保真度"):
            return {}
        schema = {"type": "object",
                  "properties": {"city": {"type": "string"},
                                 "unit": {"type": "string", "enum": ["celsius", "fahrenheit"]},
                                 "days": {"type": "integer", "minimum": 1, "maximum": 7}},
                  "required": ["city", "unit", "days"],
                  "additionalProperties": False}
        prompt = "Get the weather in Shanghai for 3 days in celsius. Use the tool."
        res = {}
        for model in self.deep_models():
            fam = self.family(model)
            args, raw = None, None
            if fam == "anthropic":
                tools = [{"name": "get_weather", "description": "Get weather",
                          "input_schema": schema}]
                r = self.a.anthropic(model, prompt, 200, tools=tools,
                                     tool_choice={"type": "tool", "name": "get_weather"},
                                     timeout=90)
                d = as_json(r)
                blocks = [b for b in (d.get("content") or []) if b.get("type") == "tool_use"]
                if blocks:
                    args = blocks[0].get("input")
                    raw = json.dumps(args, ensure_ascii=False)
            else:
                tools = [{"type": "function", "function": {
                    "name": "get_weather", "description": "Get weather",
                    "strict": True, "parameters": schema}}]
                r = self.a.openai_chat(model, prompt, 150, tools=tools,
                                       tool_choice={"type": "function",
                                                    "function": {"name": "get_weather"}},
                                       timeout=90)
                d = as_json(r)
                calls = (d.get("choices") or [{}])[0].get("message", {}).get("tool_calls") or []
                if calls:
                    raw = calls[0].get("function", {}).get("arguments")
                    try:
                        args = json.loads(raw)
                    except Exception:
                        args = None
            if r.get("status") != 200:
                res[model] = {"called": None, "valid": None,
                              "reason": f"请求失败（{r.get('status')}）"}
                out(f"    {model:34} ? 请求失败 {r.get('status')}，无法判断工具调用")
                self.add("info", "TOOL_UNVERIFIABLE",
                         f"工具调用探测请求本身失败（HTTP {r.get('status')}），"
                         f"不能据此认定兼容层丢弃了 tools", model)
                time.sleep(0.15)
                continue
            ok, why = self._check_tool_args(args) if args is not None else (False, "没有 tool_call")
            res[model] = {"called": args is not None, "valid": ok,
                          "reason": why, "arguments": raw}
            out(f"    {model:34} {'✓' if ok else '✗'} {why}")
            if args is None:
                self.add("info", "TOOL_ABSENT",
                         "强制 tool_choice 后仍没有返回 tool_call（兼容层可能丢弃了 tools）", model)
            elif not ok:
                self.add("warn", "TOOL_SCHEMA_DRIFT",
                         f"工具参数不符合严格 schema：{why}；原始参数 {raw}", model)
            time.sleep(0.15)
        return res

