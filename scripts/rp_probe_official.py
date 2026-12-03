# -*- coding: utf-8 -*-
"""rp_probe_official —— 官方基线比对阶段（s17）。

拿同一段文本同时问"中转站"和"官方 API"，比较两边自己算的 prompt_tokens。

两级判定：
1. **声称厂商有官方 key** → 真对账：逐档比较 token 数，偏差 >10% 记
   `OFFICIAL_MISMATCH`；中英两语都偏时升级为 bad。
2. **没有对应 key** → 只能给"最像谁"的排名（info）；
   中英结论不一致时标 `OFFICIAL_INCONCLUSIVE`。

这不是身份证明，但把"像谁"变成了可比较的数字。
"""
from __future__ import annotations

import rp_official
from rp_core import *                       # noqa: F401,F403


class OfficialMixin:
    def s17_official(self) -> dict:
        if self._gated("官方基线比对"):
            return {}
        if not getattr(self, "official", None):
            return {}
        keys = getattr(self, "official_keys", {}) or {}
        usable = [p for p in self.official
                  if p in rp_official.PROVIDERS and keys.get(p)]
        if not usable:
            self.skip("官方基线比对", "没有可用的官方 key")
            return {}

        self.step("官方基线比对 · 同一文本在中转站与官方 API 的 token 数")
        model = self.models[0]
        plan = rp_official.SAMPLE_PLAN

        texts, relay = {}, {}
        for lang, n in plan:
            txt = unique_text(n, seed=9000 + n, lang=lang)
            texts[(lang, n)] = txt
            r = self._small_call(model, txt, 1)
            tok = Adapter.input_tokens(as_json(r))
            if isinstance(tok, int) and tok > 0:
                relay[(lang, n)] = tok
        if not relay:
            self.skip("官方基线比对", "中转站侧没拿到 token")
            return {}

        def factory(lang, n):
            return texts.get((lang, n)) or unique_text(n, seed=9000 + n, lang=lang)

        fps = {}
        for p in usable:
            fp = rp_official.fingerprint_pair(p, keys[p], text_factory=factory)
            if not fp.get("ok"):
                out(f"    {rp_official.cfg_of(p).get('label', p):14} 取样失败："
                    f"{fp.get('error', '')[:50]}")
                continue
            fps[p] = fp
            fits = fp.get("fits", {})
            out(f"    {rp_official.cfg_of(p).get('label', p):14} "
                f"en={fits.get('en', {}).get('ratios')} "
                f"zh={fits.get('zh', {}).get('ratios')}")

        if not fps:
            self.add("info", "OFFICIAL_UNAVAILABLE",
                     "所有官方 API 都没取到样本，本次无法做基线比对")
            return {}

        claimed = rp_official.claim_of(model)
        result = {"relay": {f"{k[0]}{k[1]}": v for k, v in relay.items()},
                  "claimed": claimed, "official": {}}

        if claimed in fps:
            # ---- 真对账：用斜率/截距，而不是逐档原始比值 ----
            # 逐档比值会把"固定前缀"误判成"分词器不同"：
            # 官方 100 token、中转站多 50 token 前缀 → 比值 1.5，但斜率其实一样。
            off_rows = fps[claimed].get("rows", {}) or {}
            off_fits = fps[claimed].get("fits", {}) or {}
            label = rp_official.cfg_of(claimed).get("label", claimed)
            det, slope_bad, overhead = [], False, 0.0

            for lang in ("en", "zh"):
                pts_r = [(n, relay[(lang, n)]) for (lg, n) in relay if lg == lang]
                pts_o = [(x["chars"], x["tokens"])
                         for x in (off_rows.get(lang) or [])]
                if len(pts_r) < 2 or len(pts_o) < 2:
                    continue
                sr, br = rp_official.fit_line(pts_r)
                so, bo = rp_official.fit_line(pts_o)
                if not sr or not so:
                    continue
                ratio = round(sr / so, 3)
                gap = round(br - bo, 1)
                det.append({"lang": lang, "slope_ratio": ratio,
                            "intercept_gap": gap})
                if abs(ratio - 1) > 0.10:
                    slope_bad = True
                overhead = max(overhead, gap)

            if det:
                result["diff"] = det
                out(f"    中转站 vs {label}：" + "  ".join(
                    f"{d['lang']} 斜率×{d['slope_ratio']}"
                    f"(截距{d['intercept_gap']:+.0f})" for d in det))

            # 如果 s18 已经说明"这是自研分词器/计费口径"，那就不能把同一件事
            # 判成硬证据 —— 两份报告会自相矛盾。
            codes_now = {f["code"] for f in self.findings}
            billing_anomaly = "TOKENIZER_BILLING_ANOMALY" in codes_now
            # "家族不符"比"计费口径不同"强得多：两者同时出现时不能再降级，
            # 否则一个既换模型又自研计费的站会被放过。
            family_mismatch = "TOKENIZER_FAMILY_MISMATCH" in codes_now
            if slope_bad:
                detail = (f"与声称厂商 {label} 的**斜率**差超过 10%（{det}）；"
                          f"斜率只由分词器决定，加减前缀不会改变它。"
                          f"注意：这只说明计量口径与该厂商不同，**不必然等于换模型**")
                if family_mismatch:
                    self.add("bad", "OFFICIAL_TOKENIZER_MISMATCH",
                             detail + "（分词器家族检查同时给出家族不符，双重证据）",
                             model)
                elif billing_anomaly:
                    self.add("warn", "OFFICIAL_TOKENIZER_ANOMALY",
                             detail + "（本站在分词器家族检查中已标为计费口径异常）",
                             model)
                else:
                    self.add("bad", "OFFICIAL_TOKENIZER_MISMATCH", detail, model)
            elif overhead > 20:
                self.add("warn", "OFFICIAL_OVERHEAD",
                         f"斜率与 {label} 一致，但每次请求多出约 {overhead:.0f} token "
                         f"的固定开销（system 前缀/对话模板）；"
                         f"不是换模型，是每次都白付这些 token", model)
            elif det:
                self.add("info", "OFFICIAL_MATCH",
                         f"与声称厂商 {label} 的斜率与截距都一致", model)
        else:
            # ---- 没有对应 key：只能排名 ----
            en_fps = {}
            zh_fps = {}
            for p in fps:
                fits = fps[p].get("fits", {})
                e = (fits.get("en", {}).get("ratios") or [None])[0]
                z = (fits.get("zh", {}).get("ratios") or [None])[0]
                if e:
                    en_fps[p] = e
                if z:
                    zh_fps[p] = z
            relay_en = [len(texts[(k[0], k[1])]) / v
                        for k, v in relay.items() if k[0] == "en"]
            if en_fps and relay_en:
                relay_ratio = round(sum(relay_en) / len(relay_en), 2)
                best = min(en_fps, key=lambda k: abs(en_fps[k] - relay_ratio))
                gap = round(abs(en_fps[best] - relay_ratio)
                            / max(0.01, en_fps[best]), 3)
                out(f"    中转站 {relay_ratio} 字符/token；最接近 "
                    f"{rp_official.cfg_of(best).get('label', best)}"
                    f"（{en_fps[best]}）差 {gap:.0%}")
                result.update({"relay_ratio": relay_ratio, "official": en_fps,
                               "official_zh": zh_fps, "nearest": best, "gap": gap})
                self.add("info", "OFFICIAL_NEAREST",
                         "各国产官方指纹：" + "、".join(
                             f"{rp_official.cfg_of(p).get('label', p)}={v}"
                             for p, v in en_fps.items())
                         + f"；中转站={relay_ratio}")
                relay_zh = [len(texts[(k[0], k[1])]) / v
                            for k, v in relay.items() if k[0] == "zh"]
                if zh_fps and relay_zh:
                    rz = round(sum(relay_zh) / len(relay_zh), 2)
                    result["relay_zh"] = rz
                    best_zh = min(zh_fps, key=lambda k: abs(zh_fps[k] - rz))
                    if best_zh != best:
                        self.add("info", "OFFICIAL_INCONCLUSIVE",
                                 f"中英文给出不同的最近厂商（英文→{best}，"
                                 f"中文→{best_zh}），说明分词指纹不足以锁定身份")
                else:
                    self.add("info", "OFFICIAL_CLOSE_TO_OTHER",
                             f"最接近 {rp_official.cfg_of(best).get('label', best)}，"
                             f"但没有任何声称厂商的官方 key，不能作为结论")
        result["labels"] = {p: rp_official.cfg_of(p).get("label", p) for p in fps}
        return result
