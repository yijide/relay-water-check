# -*- coding: utf-8 -*-
"""rp_probe_leak —— 上游字段扫描、特性矩阵、响应形态稳定性。"""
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
import hashlib
import struct


from rp_evidence import has_output, id_relation


class LeakMixin:
    def _leak_one(self, model, samples):
        fam = self.family(model)
        prompt = "用一句话解释什么是二分查找。"
        found_all, errs = set(), 0
        struct_all = set()
        id_prefixes = set()
        shapes = []          # 结构签名，s9 直接复用，避免再发一遍相同请求
        ptd_keys = set()
        used = 0
        series = {"planned": samples, "observations": []}
        self.sample_series[model] = series
        for index in range(samples):
            if self.cancel():
                raise Cancelled()
            try:
                if fam == "anthropic":
                    r = self.a.anthropic(model, prompt, max_tokens=120,
                                         thinking={"type": "adaptive"})
                    if r["status"] != 200:
                        r = self.a.anthropic(model, prompt, max_tokens=120)
                else:
                    r = self.a.openai_chat(model, prompt, max_tokens=120)
            except RelayDown as exc:
                self.interrupted = True
                series['stop_reason'] = exc.reason
                break
            body = as_json(r)
            row = {'sample': index + 1, 'http_status': r['status'],
                   'valid': r['status'] == 200 and has_output(body)}
            series['observations'].append(row)
            if not row["valid"]:
                errs += 1
                last_hint = _err_hint(r)
                time.sleep(0.2)
                continue
            used += 1
            # Fingerprints only see the expected envelope, never arbitrary prose.
            body = dict(body)
            if not isinstance(body.get('usage'), dict):
                body['usage'] = {}
            if not isinstance(body.get('id'), str):
                body.pop('id', None)
            if not isinstance(body.get('choices'), list) or not all(isinstance(c, dict) for c in body['choices']):
                body.pop('choices', None)
            if not isinstance(body.get('content'), list) and fam == 'anthropic':
                body.pop('content', None)
            fp = shape_fingerprint(body, fam)
            shapes.append(shapesig(body, fam))
            if fp.get("id_prefix"):
                id_prefixes.add(fp["id_prefix"])
            ptd_keys.update(fp.get("ptd_keys") or ())
            # 只读已知的协议路径，继续采满预算，不因首次命中而高估占比。
            hits = struct_anomalies(fp, fam)
            # Only recognized provider metadata on clearly named GPT/Claude targets.
            vendor_paths = []
            if re.match(r'^(gpt-|o[1-9](?:-|$)|claude-)', model, re.I):
                for key in ('provider', 'upstream_provider'):
                    value = body.get(key)
                    if not isinstance(value, str):
                        continue
                    vendor = {'google': 'gemini/vertex', 'gemini': 'gemini/vertex',
                              'vertexai': 'gemini/vertex', 'openai': 'openai', 'anthropic': 'anthropic',
                              'deepseek': 'deepseek', 'qwen': 'qwen/aliyun'}.get(value.strip().lower())
                    if vendor and vendor != fam:
                        found_all.add(vendor)
                        vendor_paths.append(f'top.{key}')
            struct_all.update(hits)
            returned = body.get('model')
            ok, why = usage_math(body['usage'])
            row.update(returned_model=returned if isinstance(returned, str) else None,
                       id_relation=id_relation(model, returned), protocol_paths=hits + vendor_paths,
                       input_tokens=Adapter.input_tokens(body), usage_math=ok, usage_detail=why)
            time.sleep(0.15)
        return {"found": sorted(found_all), "errs": errs, "used": used,
                "struct": sorted(struct_all), "id_prefixes": sorted(id_prefixes),
                "shapes": shapes, "last_hint": locals().get("last_hint", ""),
                "ptd_keys": sorted(ptd_keys)}

    def s4_leaks(self, samples: int = 3) -> dict:
        if self._gated("上游泄漏扫描"):
            return {}
        if self._net_guard("上游泄漏扫描"):
            return {}
        if getattr(self, "focus", None) and self.focus != "leak":
            self.skip("上游泄漏扫描", f"focus={self.focus}：本次只跑指定检查")
            return {}
        self.step(f"上游泄漏扫描 · 响应结构与自报型号（采样 {samples} 次）")
        hits = {}
        for m in self.models:
            self.sample_series[m] = {"planned": samples, "observations": []}
        results = self._pmap(lambda m: self._leak_one(m, samples), self.models)
        for model, rec in zip(self.models, results):
            if rec is None:           # 熔断跳过
                continue
            if not isinstance(rec, dict) or rec.get("_error"):
                out(f"    {model:34} 采样异常，跳过")
                self.add("warn", "LEAK_UNSAMPLED", "采样异常", model)
                continue
            fam = self.family(model)
            found, errs = rec["found"], rec["errs"]
            struct = rec.get("struct") or []
            if rec.get("shapes"):
                with self._lock:
                    self._leak_shapes[model] = rec["shapes"]
            hits[model] = found
            expect = "anthropic" if fam == "anthropic" else "openai"
            allowed = FAMILY_ALLOWED.get(expect, {expect, "aggregator"})
            foreign = [f for f in found if f not in allowed]

            # 0) usage 里多出子字段：计费口径差异，不是换模型的证据
            extras = usage_field_extras({"ptd_keys": rec.get("ptd_keys") or []})
            if extras:
                self.add("info", "USAGE_FIELD_EXTRA",
                         f"usage 里有非常规子字段 {extras}；聚合站做字段归一化也会这样，"
                         f"不作为掺水证据", model)

            # 1) 结构指纹只表示指定路径有差异，不认证实际后端。
            obs = self.sample_series.get(model, {}).get('observations', [])
            mismatches = [r for r in obs if r.get('id_relation') == 'unexplained']
            bad_math = [r for r in obs if r.get('usage_math') is False]
            if bad_math and not any(f['model'] == model and f['code'] == 'USAGE_ARITHMETIC_BROKEN' for f in self.findings):
                self.add("warn", "USAGE_ARITHMETIC_BROKEN",
                         f"身份采样中 {len(bad_math)} 个响应的计数不自洽，例如 {bad_math[0]['usage_detail']}；这不是替换证据", model)
            if mismatches:
                self.add("warn", "RETURNED_MODEL_MISMATCH",
                         f"{len(mismatches)} 个响应的 model 与请求不一致，例如 {mismatches[0]['returned_model']}；映射未经验证", model)
            if struct:
                self.add("bad", "STRUCT_LEAK",
                         f"声称是 {expect}，响应里却出现不该有的字段 "
                         f"{', '.join(struct)}", model)
                out(f"    {model:34} 🔴 结构异常 {struct}")
                continue
            # 2) 正则特征
            if errs and errs == samples:
                out(f"    {model:34} 全部采样失败，跳过")
                hint = rec.get("last_hint") or ""
                if is_credit_error(hint):
                    if "BALANCE_EXHAUSTED" not in {x["code"] for x in self.findings}:
                        self.add("fail", "BALANCE_EXHAUSTED",
                                 f"额度不足导致请求被拒（{hint[:80]}），结论不可信")
                else:
                    self.add("warn", "LEAK_UNSAMPLED",
                             f"{samples} 次采样全部失败", model)
            elif foreign:
                self.add("bad", "VENDOR_LEAK",
                         f"声称是 {expect}，但 {rec['used']} 次有效采样中出现 "
                         f"{foreign} 的字段特征", model)
                out(f"    {model:34} 🔴 泄漏 {foreign}")
            else:
                extra = ""
                if len(rec.get("id_prefixes") or []) > 1:
                    extra = f"  ⚠ id 前缀 {rec['id_prefixes']}"
                out(f"    {model:34} {rec['used']}/{samples} 次有效；未见异源协议标记{extra}")
        return hits

    def s7_features(self) -> dict:
        if self._gated("特性矩阵"):
            return {}
        if self._net_guard("特性矩阵"):
            return {}
        res = {}
        for model in self.deep_models():
            fam = self.family(model)
            rec = {}
            if fam == "openai":
                r = self.a.openai_chat(model, "hello", 3, logprobs=True, top_logprobs=2)
                b = as_json(r)
                lp = (b.get("choices") or [{}])[0].get("logprobs")
                rec["logprobs"] = bool(lp)
                rec["system_fingerprint"] = b.get("system_fingerprint")

                r = self.a.openai_chat(model, "count 1-3", 16, n=2)
                b = as_json(r)
                rec["n"] = len(b.get("choices") or [])

                r = self.a.openai_chat(model, "hi", 8,
                                       tools=[{"type": "function", "function": {
                                           "name": "f", "parameters": {"type": "object",
                                                                       "properties": {}}}}],
                                       tool_choice="required")
                b = as_json(r)
                rec["tool_calls"] = bool((b.get("choices") or [{}])[0]
                                         .get("message", {}).get("tool_calls"))
                if not rec["logprobs"]:
                    self.add("info", "NO_LOGPROBS",
                             "logprobs 参数被接受但未返回（多数中转站会丢弃）", model)
                if rec["n"] < 2:
                    self.add("info", "NO_N", "n=2 被忽略，只返回 1 个 choice", model)
                out(f"    {model:34} logprobs={rec['logprobs']} n={rec['n']} "
                    f"tools={rec['tool_calls']} sysfp={rec['system_fingerprint']}")
            else:
                r = self.a.anthropic(model, "北京天气", 200,
                                     tools=[{"name": "get_weather", "description": "查天气",
                                             "input_schema": {"type": "object",
                                                              "properties": {"city": {"type": "string"}}}}],
                                     tool_choice={"type": "any"})
                b = as_json(r)
                tb = [x for x in (b.get("content") or []) if x.get("type") == "tool_use"]
                rec["tool_use"] = bool(tb)
                rec["stop_reason"] = b.get("stop_reason")
                out(f"    {model:34} tool_use={rec['tool_use']} stop={rec['stop_reason']}")
            res[model] = rec
            time.sleep(0.15)
        return res

    def s9_shape(self, repeats=4) -> dict:
        if self._gated("响应形态稳定性"):
            return {}
        if self._net_guard("响应形态稳定性"):
            return {}
        res = {}
        for model in self.deep_models():
            fam = self.family(model)
            shapes, lats, outs = {}, [], set()
            usage_keysets: dict[tuple, int] = {}

            # 优先复用 S4 已经采到的样本（省掉 4 次/模型的重复调用）
            reused = self._leak_shapes.get(model) or []
            if len(reused) >= 2:
                for sig in reused:
                    shapes[sig] = shapes.get(sig, 0) + 1
                    usage_keysets[(sig[3] if len(sig) > 3 else (),)] = \
                        usage_keysets.get((sig[3] if len(sig) > 3 else (),), 0) + 1
                out(f"    {model:34} 复用 {len(reused)} 个样本  形态 {len(shapes)} 种")
                res[model] = {"variants": len(shapes), "lats": [],
                              "unique_out": 0, "reused": len(reused)}
                if len(shapes) > 3:
                    self.add("warn", "SHAPE_SPLIT",
                             f"{len(reused)} 次采样出现 {len(shapes)} 种响应结构，可能有多个上游",
                             model)
                continue

            for _ in range(repeats):
                if fam == "anthropic":
                    r = self.a.anthropic(model, "用一句话解释什么是二分查找。", 100)
                else:
                    r = self.a.openai_chat(model, "用一句话解释什么是二分查找。", 100)
                if r["status"] != 200:
                    shapes[("ERR", str(r["status"]))] = shapes.get(("ERR", str(r["status"])), 0) + 1
                    continue
                b = as_json(r)
                # 只比较"结构"，不比较数值 —— 数值随回答不同是正常的
                if fam == "anthropic":
                    inner = tuple(sorted((b.get("usage") or {}).keys()))
                    inner2 = tuple(sorted({x.get("type") for x in (b.get("content") or [])}))
                else:
                    msg = (b.get("choices") or [{}])[0].get("message") or {}
                    inner = tuple(sorted(msg.keys()))
                    inner2 = tuple(sorted((b.get("usage") or {}).keys()))
                key = (tuple(sorted(b.keys())), inner, inner2)
                shapes[key] = shapes.get(key, 0) + 1
                u = b.get("usage") or {}
                ukey = (tuple(sorted(u.keys())),
                        tuple(sorted((u.get("prompt_tokens_details") or {}).keys())),
                        tuple(sorted((u.get("input_tokens_details") or {}).keys())))
                usage_keysets[ukey] = usage_keysets.get(ukey, 0) + 1
                lats.append(round(r["dt"], 1))
                outs.add(hashlib.md5(Adapter.output_text(b).encode()).hexdigest())
                time.sleep(0.15)
            res[model] = {"variants": len(shapes), "lats": lats,
                          "unique_out": len(outs), "reused": 0,
                          "usage_keysets": [list(k[0]) for k in usage_keysets]}
            flag = "✓" if len(shapes) <= 2 else "⚠"
            out(f"    {model:34} 形态 {len(shapes)} 种 {flag} | 唯一回答 {len(outs)} | "
                f"延迟 {min(lats) if lats else '-'}~{max(lats) if lats else '-'}s")
            if len(shapes) > 3:
                self.add("warn", "SHAPE_SPLIT",
                         f"{repeats} 次同样请求出现 {len(shapes)} 种响应结构，可能有多个上游", model)
            # usage 字段集分裂 = 换上游的铁证（不同厂商的 usage 结构不同）
            if len(usage_keysets) > 1:
                def _desc(k):
                    parts = ["+".join(k[0]) or "空"]
                    if k[1]:
                        parts.append("prompt_details{" + "+".join(k[1]) + "}")
                    if k[2]:
                        parts.append("input_details{" + "+".join(k[2]) + "}")
                    return " | ".join(parts)
                desc = "  ⟂  ".join(_desc(k) for k in usage_keysets)
                self.add("bad", "USAGE_SHAPE_SPLIT",
                         f"{repeats} 次同样请求出现 {len(usage_keysets)} 套不同的 usage 结构，"
                         f"说明请求被分发到了不同的上游：{desc}", model)
                out(f"    {'':34}   🔴 usage 结构分裂：")
                for k, cnt in usage_keysets.items():
                    out(f"    {'':36} ×{cnt}  {_desc(k)}")
        return res

