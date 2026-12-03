# -*- coding: utf-8 -*-
"""rp_mcp_report —— 把检测结果渲染成 MCP 返回的文本报告。

只消费 result 字典，不碰协议，因此可以单独测试。
"""
from __future__ import annotations


import relay_probe as rp


def summarize(result: dict, lang: str) -> str:
    en = (lang == "en")
    sc = result.get("score") or {}
    label = sc.get("label", "?")
    if en:
        label = {'clean': 'No visible inconsistency in the identity samples',
                 'suspect': 'Observed model ID or protocol discrepancy; review required',
                 'unavailable': 'Insufficient identity evidence'}.get(sc.get('verdict'), label)
    L = [f"## {'Verdict' if en else '结论'}：{label}", '']
    if sc.get("verdict") == "unavailable":
        L += ["Identity sample result: **—**" if en else "身份样本结论：**—**（证据不足）", ""]
    from rp_evidence import evidence_lines
    L.extend(evidence_lines(result.get('assessment'), en))

    hard = sc.get("hard_evidence") or []
    if hard:
        L += [f"### {'Hard evidence' if en else '硬证据'}", "",
              f"| {'Model' if en else '模型'} | {'Code' if en else '代码'} | {'Detail' if en else '说明'} |",
              "|---|---|---|"]
        for f in hard:
            L.append(f"| `{f['model']}` | `{f['code']}` | {f['detail']} |")
        cav = (result.get("score") or {}).get("caveat")
        if cav:
            L.append("")
            L.append(f"> **这组证据能说明什么**：{cav}")
        L.append("")

    sig = result.get("signature") or {}
    if sig:
        L += [f"### {'Claude signature validation' if en else 'Claude 签名校验'}", "",
              f"| {'Model' if en else '模型'} | {'Bytes' if en else '签名长度'} | "
              f"{'Original' if en else '原始'} | {'Tampered' if en else '篡改'} | "
              f"{'Random' if en else '随机'} | {'Verdict' if en else '判定'} |",
              "|---|---|---|---|---|---|"]
        for m, r in sig.items():
            if not isinstance(r, dict):
                continue
            L.append(f"| `{m}` | {r.get('sig_bytes')} | {r.get('good')} | "
                     f"{r.get('tampered')} | {r.get('random')} | {r.get('verdict')} |")
        L.append("")

    tp = result.get("tier_profile") or {}
    if tp:
        L += [f"### {'Model tiers' if en else '模型分层画像'}", ""]
        for m, v in (tp.get("rows") or {}).items():
            L.append(f"- `{m}`: {v.get('chars')} chars / {v.get('out_tokens')} tok / "
                     f"{v.get('dt')}s")
        L.append("")

    pc = result.get("peer_compare") or {}
    if pc.get("peers"):
        L += [f"### {'Cross-site comparison' if en else '跨站输出比对'}", ""]
        for name, v in pc["peers"].items():
            L.append(f"- `{name}`: sim={v.get('sim', '-')}")
        L.append("")

    tf = result.get("tokenizer_family") or {}
    if tf:
        L += [f"### {'Tokenizer family' if en else '分词器家族'}", "",
              f"{'slope' if en else '斜率'} en=**{tf.get('slope_en')}** / "
              f"zh=**{tf.get('slope_zh')}**", ""]
        for pt in (tf.get("points") or []):
            L.append(f"- {pt.get('lang')}/{pt.get('chars')}: "
                     f"{pt.get('official')} -> {pt.get('relay')} "
                     f"({pt.get('delta'):+d})")
        L.append("")

    ob = result.get("official_baseline") or {}
    if ob:
        L += [f"### {'Official baseline' if en else '官方基线比对'}", "",
              f"{'Relay' if en else '中转站'} **{ob.get('relay_ratio')} chars/token**; "
              f"{'nearest' if en else '最接近'} **{ob.get('nearest')}**", "",
              f"| {'Vendor' if en else '官方厂商'} | {'EN' if en else '英文'} | "
              f"{'ZH' if en else '中文'} |", "|---|---|---|"]
        zh = ob.get("official_zh") or {}
        for name, ratio in (ob.get("official") or {}).items():
            L.append(f"| `{name}` | {ratio} | {zh.get(name, '-')} |")
        L.append("")

    oc = result.get("official_count") or {}
    if oc:
        L += [f"### {'Relay count_tokens (not an independent reference)' if en else '站方计数对账（非独立对照）'}", "",
              f"| {'Model' if en else '模型'} | {'Chars' if en else '字符'} | "
              f"{'Count endpoint' if en else '站方计数'} | {'Reported' if en else '上报'} | "
              f"{'Ratio' if en else '倍数'} |", "|---|---|---|---|---|"]
        for m, rows in oc.items():
            for r in rows:
                L.append(f"| `{m}` | {r.get('chars')} | {r.get('official')} | "
                         f"{r.get('reported')} | {r.get('ratio')}x |")
        L.append("")

    cc = result.get("claude_cache") or {}
    if cc:
        L += [f"### {'Claude prompt cache' if en else 'Claude 提示缓存'}", "",
              f"| {'Model' if en else '模型'} | {'Created' if en else '写入'} | "
              f"{'Read' if en else '命中'} |", "|---|---|---|"]
        for m, r in cc.items():
            L.append(f"| `{m}` | {r.get('created')} | {r.get('read')} |")
        L.append("")

    lk = result.get("leaks") or {}
    if lk:
        L += [f"### {'Upstream field scan' if en else '上游字段扫描'}", "",
              f"| {'Model' if en else '模型'} | {'Hits' if en else '命中特征'} |",
              "|---|---|"]
        for m, v in lk.items():
            L.append(f"| `{m}` | {', '.join(v) if v else ('clean' if en else '干净')} |")
        L.append("")

    ft = result.get("features") or {}
    if ft:
        L += [f"### {'Feature matrix' if en else '特性矩阵'}", "",
              f"| {'Model' if en else '模型'} | {'Params' if en else '参数'} |",
              "|---|---|"]
        for m, v in ft.items():
            if not isinstance(v, dict):
                continue
            L.append(f"| `{m}` | {' '.join(f'{k}={v[k]}' for k in sorted(v))} |")
        L.append("")

    shp = result.get("shape") or {}
    if shp:
        L += [f"### {'Shape stability' if en else '形态稳定性'}", "",
              f"| {'Model' if en else '模型'} | {'Variants' if en else '形态种类'} | "
              f"{'Unique' if en else '唯一回答'} | {'Reused' if en else '复用样本'} |",
              "|---|---|---|---|"]
        for m, v in shp.items():
            if not isinstance(v, dict):
                continue
            L.append(f"| `{m}` | {v.get('variants')} | {v.get('unique_out')} | "
                     f"{v.get('reused', 0)} |")
        L.append("")

    al = (result.get("alias") or {}).get("pairs") or []
    if al:
        L += [f"### {'Cross-model aliasing' if en else '跨模型同源检测'}", "",
              f"| {'Pair' if en else '模型对'} | {'Similarity' if en else '相似度'} | "
              f"{'Votes' if en else '票数'} |", "|---|---|---|"]
        for pr in al[:8]:
            L.append(f"| `{pr.get('a')}` x `{pr.get('b')}` | {pr.get('sim')} | "
                     f"{pr.get('votes')} |")
        L.append("")

    co = result.get("cutoff") or {}
    if co:
        L += [f"### {'Knowledge cutoff' if en else '知识边界'}", "",
              f"| {'Model' if en else '模型'} | {'Events answered' if en else '答出事件'} |",
              "|---|---|"]
        for m, k in co.items():
            L.append(f"| `{m}` | {k} |")
        L.append("")

    meter = result.get("meter") or {}
    if meter:
        L += [f"### {'Token meter audit' if en else '计量审计'}", "",
              f"| {'Model' if en else '模型'} | 400 chars | 1600 chars | 6400 chars | "
              f"{'Growth' if en else '放大'} |", "|---|---|---|---|---|"]
        for m, vals in meter.items():
            got = [v.get("tokens") for v in vals]
            ok = [g for g in got if g]
            ratio = round(max(ok) / min(ok), 2) if ok and min(ok) else "-"
            L.append("| `%s` | %s | %s |" % (m, " | ".join(str(g) for g in got[:3]), ratio))
        L.append("")

    findings = result.get("findings") or []
    skipped = result.get("skipped") or {}
    if skipped:
        L += [f"### {'Not executed' if en else '未执行的项目'}", "",
              f"| {'Stage' if en else '阶段'} | {'Reason' if en else '原因'} |",
              "|---|---|"]
        for k, v in skipped.items():
            L.append(f"| {k} | {v} |")
        L += ["", ("> These were **not tested** — that is not the same as "
                   "\"no problem found\"." if en
                   else "> 这些项目**没有测**，不等于「没发现问题」。"), ""]

    if findings:
        L += [f"### {'All findings' if en else '全部发现'}", "",
              f"| {'Level' if en else '级别'} | {'Model' if en else '模型'} | "
              f"{'Code' if en else '代码'} | {'Confidence' if en else '置信度'} | "
              f"{'Detail' if en else '说明'} |",
              "|---|---|---|---|---|"]
        order = {"fail": 0, "bad": 1, "warn": 2, "info": 3}
        cm = {"high": "high", "medium": "mid", "low": "low"}
        ordered = sorted(findings, key=lambda x: order.get(x["level"], 9))
        keep = [f for f in ordered if f["level"] in ("bad", "fail")][:60]
        rest = [f for f in ordered if f["level"] not in ("bad", "fail")]
        shown = keep + rest[:max(0, 60 - len(keep))]
        for f in shown:
            L.append(f"| {f['level']} | `{f['model']}` | `{f['code']}` | "
                     f"{cm.get(f.get('confidence') or 'medium', 'mid')} | {f['detail']} |")
        L.append("")

    a = result.get("assessment") or {}
    if a:
        L += [f"### {'Relay assessment' if en else '中转站评估'}", ""]
        rate = a.get("success_rate")
        oh = a.get("overhead_tokens")
        L.append(f"- {'Request success rate' if en else '请求成功率'}："
                 + (f"{rate:.0%}" if isinstance(rate, (int, float)) else "—"))
        L.append(f"- {'Fixed overhead per request' if en else '每请求固定额外开销'}："
                 + (f"≈ {oh} tokens" if oh is not None else "—"))
        rows = a.get("cost_rows") or []
        if rows:
            L += ["", f"| {'Real prompt' if en else '真实提示'} | {'Billed' if en else '实际计费'} "
                      f"| {'Multiplier' if en else '多付倍数'} |", "|---|---|---|"]
            for r in rows:
                L.append(f"| {r['prompt_tokens']} tokens | {r['billed_tokens']} tokens "
                         f"| **{r['multiplier']}×** |")
        ready = a.get("production_ready")
        mark = ("unknown" if en else "未评估") if ready is None else ("✅" if ready else "❌")
        L += ["", f"- {'Production ready' if en else '生产可用性'}：{mark} "
                  + ("" if ready else ("；".join(a.get("blockers") or [])))]
        L.append("")

        rec = a.get("recommendation") or {}
        if rec:
            L += [f"### {'Where it fits' if en else '用法建议'}：{rec.get('label', '')}", ""]
            srows = rec.get("scenarios") or []
            if srows and any(x.get("multiplier") for x in srows):
                L.append(f"| {'Use case' if en else '用法'} | {'Real prompt' if en else '真实提示'} "
                         f"| {'Billed' if en else '实际计费'} | {'Multiplier' if en else '多付'} "
                         f"| {'Fit' if en else '计费结论'} |")
                L.append("|---|---|---|---|---|")
                mk = {"good": "✅", "ok": "⚠️", "bad": "❌", "unknown": "—"}
                for x in srows:
                    L.append(f"| {x['name']} | {x['prompt_tokens']} | {x['billed_tokens']} "
                             f"| **{x['multiplier']}×** | {mk.get(x['fit'], '—')} |")
                L.append("")
            for rs in (rec.get("reasons") or []):
                L.append(f"- ⚠️ {rs}")
            for nt in (rec.get("notes") or []):
                L.append(f"- 💡 {nt}")
            L.append("")

    models = result.get("models") or []
    L.append(("Sampled %d model(s): " % len(models) if en else "采样模型（%d）：" % len(models))
             + "、".join(f"`{m}`" for m in models))
    L.append("")
    L.append("> base_url and API key were redacted; nothing was written to disk."
             if en else "> base_url 与 API Key 已脱敏，未写入任何文件。")
    if not hard and sc.get("score", 0) == 0:
        L.append("> Sampling is probabilistic; absence of evidence is not proof. "
                 "Re-run with mode='full' before concluding." if en else
                 "> 混池是概率性的，本次采样未命中不代表绝对没有。要下结论请用 mode=full 复测。")
    return rp.SecretBox.scrub("\n".join(L))
