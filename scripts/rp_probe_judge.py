# -*- coding: utf-8 -*-
"""rp_probe_judge —— 评分、闸门、站内相对判据、用法建议、公开价格。"""
from __future__ import annotations

import base64
import concurrent.futures
import json
import math
import random
import re
import time

from rp_core import *                       # noqa: F401,F403
from rp_core import (_TOKEN_ENC, _b64_any, _err_hint, _is_safety_reject,
                     _is_timeout, _to_ascii, SAFE_PREFIX)  # noqa: F401


from rp_evidence import summarize_samples, meter_summary


class JudgeMixin:
    SCENARIOS = (("chat", "普通对话", 800),
                 ("light", "轻量项目", 3000),
                 ("heavy", "大型项目", 20000))

    COST_CODES = {"TOKEN_OVERHEAD", "PREFIX_INJECTED", "PROTOCOL_ASYMMETRY",
                  "TOKEN_ACCOUNTING_OK"}

    def success_rate(self):
        st = self.http.stats
        total = st.get("ok", 0) + st.get("fail", 0)
        return (st.get("ok", 0) / total) if total else None

    def typical_overhead(self):
        """取各模型固定开销的中位数；优先用 tiktoken 对账的区间中值。"""
        vals = []
        for m in self.models:
            rng = self.overhead_range.get(m)
            if rng:
                vals.append((rng[0] + rng[1]) / 2)
            elif isinstance(self.overhead.get(m), int):
                vals.append(self.overhead[m])
        return sorted(vals)[len(vals) // 2] if vals else None

    def scenarios(self) -> tuple[list, int | None]:
        """按三种用法算实际计费，判断各自是否合适。"""
        oh = self.typical_overhead()
        rows = []
        for key, name, p in self.SCENARIOS:
            if oh is None:
                rows.append({"key": key, "name": name, "prompt_tokens": p,
                             "billed_tokens": None, "multiplier": None, "fit": "unknown"})
                continue
            billed = p + int(oh)
            mult = billed / p
            fit = "good" if mult <= 1.5 else ("ok" if mult <= 4 else "bad")
            rows.append({"key": key, "name": name, "prompt_tokens": p,
                         "billed_tokens": billed, "multiplier": round(mult, 2),
                         "fit": fit})
        return rows, (int(oh) if oh is not None else None)

    @staticmethod
    def parse_pricing(meta: dict) -> dict | None:
        """把 /v1/models 里的价格字段归一化成"每 100 万 token 多少货币"。

        各家格式不统一：有的写每 token 字符串，有的写每 1M 的数值，
        还有的把价格拆成 input/output。统一成每 1M 便于横向比。
        """
        if not isinstance(meta, dict):
            return None
        raw = meta.get("pricing")
        if not isinstance(raw, dict):
            raw = {k: v for k, v in meta.items()
                   if k in ("input_price", "output_price", "prompt_price",
                            "completion_price", "price_in", "price_out")}
            if not raw:
                return None

        def pick(*names):
            for n in names:
                v = raw.get(n)
                if v is None:
                    continue
                try:
                    n = float(v)
                    if not isinstance(v, bool) and math.isfinite(n) and n >= 0:
                        return n
                except (TypeError, ValueError):
                    continue
            return None

        pin = pick("prompt", "input", "input_price", "prompt_price", "price_in")
        pout = pick("completion", "output", "output_price", "completion_price", "price_out")
        if pin is None and pout is None:
            return None
        unit = raw.get('unit') or meta.get('price_unit')
        scale = {'per_token': 1000000, 'per_1k': 1000, 'per_1m': 1}.get(unit) if isinstance(unit, str) else None
        def normalized(v):
            return round(v * scale, 6) if scale and v is not None else None
        return {'in_per_1m': normalized(pin), 'out_per_1m': normalized(pout),
                'raw_input': pin, 'raw_output': pout, 'unit': unit or 'unknown',
                'currency': raw.get('currency') or meta.get('currency') or 'unknown', 'source': 'relay_catalog'}

    def pricing_report(self) -> dict:
        if self._gated("公开价格"):
            return {}
        """公开价格 + 按实测计费倍数折算出的"每一百万真实 token 实际花多少"。"""
        table = {}
        oh = self.typical_overhead()
        for m, meta in self.model_meta.items():
            pr = self.parse_pricing(meta)
            if not pr:
                continue
            row = dict(pr)
            if oh is not None:
                # 按 1000 token 的真实提示估算：实际计费 1000+oh
                mult = (1000 + oh) / 1000
                row["multiplier"] = round(mult, 2)
                if pr.get("in_per_1m") is not None:
                    row["effective_in_per_1m"] = round(pr["in_per_1m"] * mult, 4)
            table[m] = row
        if table:
            self.add("info", "PRICING_LISTED",
                     f"该站公开了 {len(table)} 个模型的价格，单位明确时按观测开销估算；非实际扣费")
        return table

    def relative_judgement(self) -> dict:
        """不跟绝对值比，跟同站其它端点 / 其它模型比。

        结果缓存，重复调用不会重复产生 finding。
        """
        cached = getattr(self, "_relative_cache", None)
        if cached is not None:
            return cached
        eps = {m: v for m, v in self.endpoint_profile.items() if len(v) >= 2}
        ohs = {m: (r[0] + r[1]) / 2 for m, r in self.overhead_range.items()}

        out = {"endpoint_outliers": [], "model_outliers": [], "notes": []}

        # 1) 同一模型的不同端点之间比
        for m, vals in eps.items():
            lo, hi = min(vals.values()), max(vals.values())
            if lo <= 0:
                continue
            factor = hi / lo
            if factor >= 2.0 and hi - lo >= 500:
                worst = max(vals, key=vals.get)
                best = min(vals, key=vals.get)
                out["endpoint_outliers"].append(
                    {"model": m, "factor": round(factor, 2), "worst": worst, "best": best})

        # 2) 同一站的不同模型之间比 —— 必须同家族、且端点集合一致才有可比性：
        #    多家族聚合站里 GPT 走 chat、Claude 走 messages，开销本来就不同。
        groups = {}
        for m, v in self.overhead_range.items():
            ep = frozenset((self.endpoint_profile.get(m) or {}).keys())
            groups.setdefault((self.family(m), ep), []).append(m)
        for (fam, ep), members in groups.items():
            if len(members) < 2:
                continue
            mid = {m: (self.overhead_range[m][0] + self.overhead_range[m][1]) / 2
                   for m in members}
            lo_m, hi_m = min(mid, key=mid.get), max(mid, key=mid.get)
            lo, hi = mid[lo_m], mid[hi_m]
            if lo > 0 and hi / lo >= 3.0 and hi - lo >= 1000:
                out["model_outliers"].append(
                    {"cheap": lo_m, "cheap_tokens": int(lo),
                     "costly": hi_m, "costly_tokens": int(hi),
                     "factor": round(hi / lo, 2), "group": f"{fam}/{','.join(sorted(ep))}"})

        for x in out["model_outliers"]:
            self.add("warn", "SITE_INCONSISTENT",
                     f"同站模型开销差 {x['factor']}×：`{x['costly']}` "
                     f"{x['costly_tokens']} token vs `{x['cheap']}` "
                     f"{x['cheap_tokens']} token。同一个站不该差这么多",
                     model=f"{x['cheap']} / {x['costly']}")

        if not out["endpoint_outliers"] and not out["model_outliers"]:
            out["notes"].append("站内各端点、各模型的开销处在同一量级，没有相对异常")
        self._relative_cache = out
        return out

    def recommendation(self) -> dict:
        """综合掺水结论、稳定性、计费结构，给出"适合怎么用"的判断。"""
        sc = self.score()
        rate = self.success_rate()
        codes = {f["code"] for f in self.findings}
        rows, oh = self.scenarios()
        fit = {r["key"]: r["fit"] for r in rows}
        notes, reasons = [], []

        if sc["verdict"] == "unavailable" and not self.overhead_range:
            return {"tier": "unknown", "label": "⚫ 样本不足，无法判断用法",
                    "scenarios": rows, "overhead": oh, "reasons": ["没有拿到可用的模型响应"],
                    "notes": []}

        has_bad = any(f["level"] == "bad" for f in self.findings)
        if has_bad:
            codes_bad = sorted({f["code"] for f in self.findings if f["level"] == "bad"})
            reasons.append("检测到硬证据（" + "、".join(codes_bad) + "），项目里使用会直接影响产出")
        if rate is not None and rate < 0.85:
            reasons.append(f"请求成功率仅 {rate:.0%}，中途断连对长流程是灾难")
        if oh is not None and oh > 2000:
            reasons.append(f"每请求固定多付约 {oh} token，短对话单价被放大到 "
                           f"{(800 + oh) / 800:.1f} 倍")

        all_good = all(fit.get(k) == "good" for k in ("chat", "light", "heavy"))
        if has_bad:
            tier, label = "chat", "🔴 只建议用于普通对话，不建议进项目"
        elif rate is not None and rate < 0.85:
            tier, label = "chat", "🟡 稳定性不足，只建议普通对话"
        elif all_good:
            tier, label = "all", "🟢 全场景可用（对话、轻量项目、大项目都合适）"
        elif fit.get("heavy") == "good" and fit.get("chat") == "bad":
            tier, label = "heavy", "🟡 只适合长上下文批处理，短对话非常不划算"
        elif fit.get("heavy") == "good" and fit.get("light") in ("good", "ok"):
            tier, label = "heavy", "🟢 可用于大型项目（长上下文摊薄了固定开销）"
        elif fit.get("light") == "good":
            tier, label = "light", "🟢 可用于轻量项目"
        elif fit.get("chat") == "good":
            tier, label = "chat", "🟢 可用于普通对话，长上下文不划算"
        else:
            tier, label = "chat", "🟡 计费结构不理想，只建议零散使用"

        # 端点建议
        eps = [v for v in self.endpoint_advice.values() if v]
        if eps:
            best = sorted(eps, key=lambda v: v["factor"])[-1]
            if best["factor"] >= 2:
                notes.append(f"同一内容走 {best['best']} 比 {best['worst']} 便宜 "
                             f"{best['factor']} 倍，优先用前者")
        if oh is not None and oh > 2000:
            notes.append("固定开销对短 prompt 伤害最大；如果只是问一两句话，用别家更省")
        if "CACHE_BILLING" in codes:
            notes.append("响应带 cached_tokens，实际支出可能低于上面的估算")

        return {"tier": tier, "label": label, "scenarios": rows,
                "overhead": oh, "reasons": reasons, "notes": notes,
                "success_rate": round(rate, 3) if rate is not None else None}

    def assessment(self) -> dict:
        """综合结论：掺水与否 + 稳定性 + 成本倍数 + 生产可用性。"""
        sc = self.score()
        rate = self.success_rate()
        oh = self.typical_overhead()
        if oh is None:
            ohs = [v for v in self.overhead.values() if isinstance(v, int)]
            oh = sorted(ohs)[len(ohs) // 2] if ohs else None

        blockers = []
        if sc["verdict"] in ("badly_watered", "watered"):
            blockers.append("存在掺水风险")
        if rate is not None and rate < 0.9:
            blockers.append("请求失败率 %.0f%%" % ((1 - rate) * 100))
        if oh is not None and oh > 500:
            blockers.append("每次请求固定多付约 %d token" % oh)
        has_overhead = (any(isinstance(v, int) for v in self.overhead.values())
                        or bool(self.overhead_range))
        if not has_overhead and self.meter_attempted:
            blockers.append("未能测出固定开销")

        rows = []
        if oh is not None:
            for pt in (100, 1000, 10000):
                billed = pt + oh
                rows.append({"prompt_tokens": pt, "billed_tokens": billed,
                             "multiplier": round(billed / pt, 2)})

        codes = {f["code"] for f in self.findings}
        metering = meter_summary(self.findings, sc['identity'], self.models, self.meter_counts, self.meter_math)
        billing = metering['status']
        if billing in ('anomaly', 'review'):
            blockers.append('token 计量存在异常或待核实差异')
        if sc['verdict'] == 'suspect':
            blockers.append('身份或协议不一致，需复核')
        production = []
        if "STREAM_BURST" in codes:
            production.append("假流式（先聚合再回放）")
        if "STREAM_EMPTY" in codes:
            production.append("流式内容为空")
        if "TOOL_SCHEMA_DRIFT" in codes:
            production.append("工具参数不符合严格 schema")
        if "TOOL_ABSENT" in codes:
            production.append("tools 被丢弃")
        if rate is not None and rate < 0.9:
            production.append("请求失败率 %.0f%%" % ((1 - rate) * 100))

        return {
            "verdict": sc["verdict"],
            "label": sc["label"],
            "success_rate": round(rate, 3) if rate is not None else None,
            "overhead_tokens": oh,
            "cost_rows": rows,
            "recommendation": {"tier": "unknown", "label": "本检测不作生产准入推荐"},
            "relative": self.relative_judgement(),
            "billing_trust": billing,
            "production_flags": production,
            "production_ready": False if blockers or production else None,
            "identity": sc["identity"], "metering": metering,
            "blockers": blockers,
        }

    def score(self) -> dict:
        # 403 是"这个模型/端点没权限"，属于观测事实，任何入口都该看到
        forb = getattr(getattr(self, "http", None), "forbidden", 0)
        if forb and not any(f["code"] == "ENDPOINT_FORBIDDEN" for f in self.findings):
            self.add("info", "ENDPOINT_FORBIDDEN",
                     f"有 {forb} 次请求返回 403（权限/地区限制/风控），"
                     f"相关模型或端点标为不可测；这不代表模型掺水")
        import rp_codes
        codes = {f['code'] for f in self.findings}
        conflicts = rp_codes.violations(self.findings)
        if conflicts and 'FINDING_CONFLICT' not in codes:
            self.add("info", "FINDING_CONFLICT", '；'.join(conflicts[:3]))
        auth = getattr(self.http, 'auth_failed', False)
        stopped = self.interrupted or auth or 'BALANCE_EXHAUSTED' in codes
        if stopped and any(f['level'] == 'bad' for f in self.findings) and 'PARTIAL_RESULTS' not in codes:
            self.add("info", "PARTIAL_RESULTS", '检测中断，保留各维度已采集证据')
        identity = {m: summarize_samples(v) for m, v in self.sample_series.items()}
        marked = sum(v['marked'] for v in identity.values())
        if marked:
            verdict, label = 'suspect', '样本存在自报型号或协议结构不一致，需复核'
        elif (self.models and all(m in identity and identity[m]['comparable_ids']
                                  and identity[m]['valid'] == identity[m]['planned']
                                  and identity[m]['comparable_ids'] == identity[m]['valid'] for m in self.models)):
            verdict, label = 'clean', '本次有效样本未见型号或结构不一致（不证明后端身份）'
        else:
            verdict, label = 'unavailable', '⚫ 身份检查未能完成，样本不足；计量结果请单独查看'
            if auth:
                label += '（鉴权失败）'
            elif getattr(self, 'focus_unmet', False):
                label += '（聚焦检查无法执行）'
        return {'verdict': verdict, 'label': label, 'score': marked, 'hard_evidence': [],
                'show_score': verdict != 'unavailable', 'identity': identity}
