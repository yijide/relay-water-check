# -*- coding: utf-8 -*-
"""rp_report —— 报告渲染与跨次基线。

只消费 result 字典，不依赖 Probe，因此可以单独渲染历史数据。
"""
from __future__ import annotations

import hashlib
import json
import time

from rp_core import *                       # noqa: F401,F403
from rp_core import VERSION, CUTOFF_FACTS, SecretBox  # noqa: F401


def site_fingerprint(base: str) -> str:
    """站点指纹：哈希后无法反推地址，但能区分是不是同一个站。"""
    return hashlib.sha256((base or "").encode("utf-8")).hexdigest()[:12]


def baseline_payload(probe, result: dict, base: str) -> dict:
    a = result.get("assessment") or {}
    tok = result.get("tokenizer") or {}
    ratios = []
    for rows in tok.values():
        for r in (rows or []):
            if isinstance(r, dict) and isinstance(r.get("ratio"), (int, float)):
                ratios.append(r["ratio"])
    return {
        "version": VERSION,
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "site": site_fingerprint(base),
        "models": list(result.get("models") or []),
        "verdict": (result.get("score") or {}).get("verdict"),
        "score": (result.get("score") or {}).get("score"),
        "success_rate": a.get("success_rate"),
        "overhead_tokens": a.get("overhead_tokens"),
        "ratio_min": round(min(ratios), 3) if ratios else None,
        "ratio_max": round(max(ratios), 3) if ratios else None,
        "endpoints": probe.endpoint_profile,
        "codes": sorted({f["code"] for f in result.get("findings") or []}),
    }


def save_baseline(path: str, payload: dict) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)


def compare_baseline(path: str, payload: dict) -> list[str]:
    """把本次和上次的指标摆在一起，专挑"往坏的方向变"的说。"""
    try:
        with open(path, encoding="utf-8") as fh:
            old = json.load(fh)
    except Exception as e:
        return [f"读不到基线文件（{type(e).__name__}），跳过对比"]
    if old.get("site") != payload.get("site"):
        return ["基线属于另一个站点（指纹不同），跳过对比"]

    notes = []
    def num(v):
        return v if isinstance(v, (int, float)) else None

    o_oh, n_oh = num(old.get("overhead_tokens")), num(payload.get("overhead_tokens"))
    if o_oh is not None and n_oh is not None and o_oh > 0:
        delta = (n_oh - o_oh) / o_oh * 100
        if abs(delta) >= 15:
            arrow = "↑" if delta > 0 else "↓"
            notes.append(f"固定开销 {o_oh} → {n_oh} token（{arrow}{abs(delta):.0f}%）")

    o_r, n_r = num(old.get("success_rate")), num(payload.get("success_rate"))
    if o_r is not None and n_r is not None and abs(n_r - o_r) >= 0.1:
        notes.append(f"成功率 {o_r:.0%} → {n_r:.0%}")

    o_max, n_max = num(old.get("ratio_max")), num(payload.get("ratio_max"))
    if o_max is not None and n_max is not None and abs(n_max - o_max) >= 0.2:
        notes.append(f"最大 token 倍数 {o_max} → {n_max}")

    added = sorted(set(payload.get("codes") or []) - set(old.get("codes") or []))
    gone = sorted(set(old.get("codes") or []) - set(payload.get("codes") or []))
    if added:
        notes.append("新增问题：" + "、".join(added))
    if gone:
        notes.append("已消失：" + "、".join(gone))
    if not notes:
        notes.append("与上次相比没有明显变化")
    notes.insert(0, f"上次检测：{old.get('ts', '?')}（{old.get('verdict', '?')}）")
    return notes


def render_markdown(result: dict) -> str:
    L = []
    L.append("# 中转站掺水检测报告\n")
    L.append(f"- 检测器：relay_probe.py v{VERSION}")
    L.append(f"- 目标：`<REDACTED_BASE_URL>`  *(地址已脱敏，不落盘)*")
    L.append(f"- 时间：{time.strftime('%Y-%m-%d %H:%M:%S')}")
    L.append(f"- 模型数：{len(result.get('models') or [])}\n")

    from rp_evidence import evidence_lines
    v = result["score"]
    L.append(f"## 结论：{v['label']}\n")
    if v.get("verdict") == "unavailable" or v.get("show_score") is False:
        L.append("带标记样本数：**—**（本次身份检查不足以评价）\n")
    else:
        L.append(f"带标记样本数：**{v['score']}**\n")

    L.extend(evidence_lines(result.get("assessment")))

    def _cf(f):
        return {"high": "高", "medium": "中", "low": "低"}.get(
            f.get("confidence") or "medium", "中")

    hard = v.get("hard_evidence") or []
    if hard:
        L.append("### 硬证据级问题\n")
        L.append("| 模型 | 代码 | 置信度 | 说明 |")
        L.append("|---|---|---|---|")
        for f in hard:
            L.append(f"| `{f['model']}` | `{f['code']}` | {_cf(f)} | {f['detail']} |")
        cav = (v.get("caveat"))
        if cav:
            L.append("")
            L.append(f"> **这组证据能说明什么**：{cav}")
        L.append("")

    L.append("### 全部发现\n")
    L.append("| 级别 | 模型 | 代码 | 置信度 | 说明 |")
    L.append("|---|---|---|---|---|")
    order = {"fail": 0, "bad": 1, "warn": 2, "info": 3}
    for f in sorted(result["findings"], key=lambda x: order.get(x["level"], 9)):
        L.append(f"| {f['level']} | `{f['model']}` | `{f['code']}` | "
                 f"{_cf(f)} | {f['detail']} |")
    L.append("")

    allf = result["findings"]
    n_hi = sum(1 for f in allf if f.get("confidence") == "high")
    n_lo = sum(1 for f in allf if f.get("confidence") == "low")
    n_mid = len(allf) - n_hi - n_lo
    if allf:
        L.append(f"> 置信度：高 {n_hi} 条（针对所述观测，不认证身份）／中 {n_mid} 条（需配合其他证据）"
                 f"／低 {n_lo} 条（仅供参考）\n")

    skipped = result.get("skipped") or {}
    if skipped:
        L.append("### 未执行的项目\n")
        L.append("| 阶段 | 原因 |")
        L.append("|---|---|")
        for k, v in skipped.items():
            L.append(f"| {k} | {v} |")
        L.append("")
        L.append("> 这些项目**没有测**，不等于「没发现问题」。\n")

    oc = result.get("output_cap") or {}
    if oc:
        L.append("### 输出侧约束（max_tokens 是否被遵守）\n")
        L.append("| 模型 | 各档 max_tokens → 实际输出 | 结论 |")
        L.append("|---|---|---|")
        for m, rows in list(oc.items())[:10]:
            pairs = [x for x in (rows or []) if isinstance(x, dict) and "cap" in x]
            desc = "  ".join(f"{x['cap']}→{x['reported']}" for x in pairs)
            ok = all(x["reported"] <= max(x["cap"] * 2, x["cap"] + 10) for x in pairs) \
                if pairs else True
            L.append(f"| `{m}` | {desc} | {'✅ 守约' if ok else '❌ 超发'} |")
        L.append("")

    ca = result.get("cache") or {}
    if ca:
        L.append("### 缓存行为\n")
        L.append("| 模型 | 冷启动 prompt | 命中后 prompt | cached_tokens | 风格 |")
        L.append("|---|---|---|---|---|")
        for m, row in list(ca.items())[:10]:
            if not isinstance(row, dict):
                continue
            cold = (row.get("cold") or {}).get("prompt")
            warm = (row.get("warm") or {}).get("prompt")
            hit = (row.get("warm") or {}).get("cached")
            L.append(f"| `{m}` | {cold} | {warm} | {hit} | {row.get('style') or '—'} |")
        L.append("")
        L.append("> `deducted` = 缓存直接从 prompt_tokens 里扣掉；"
                 "`priced` = 计数不变，折扣体现在价格里（具体几折只能看账单）。\n")

    pr = result.get("pricing") or {}
    if pr:
        L.append("### 公开价格与折算成本\n")
        L.append("| 模型 | 币种 | 输入/1M | 输出/1M | 估算倍数 | 折算后输入/1M |")
        L.append("|---|---|---|---|---|---|")
        def fmt(row, k):
            return row[k] if row.get(k) is not None else "—"
        for m, row in list(pr.items())[:15]:
            L.append(f"| `{m}` | {row.get('currency', 'unknown')} | {fmt(row, 'in_per_1m')} | {fmt(row, 'out_per_1m')} "
                     f"| {row.get('multiplier', '—')}× | {fmt(row, 'effective_in_per_1m')} |")
        L.append("")
        L.append("> 折算值是站点公开标价与本次输入开销推算的场景估计，不是账单。单位不明不折算；币种不明不可跨站比较。\n")

    sig = result.get("signature") or {}
    if sig:
        L.append("### Claude thinking 签名校验\n")
        L.append("把签名改一个字节或换成随机串发回去，真 Anthropic 会拒绝。\n")
        L.append("| 模型 | 签名长度 | 原始 | 篡改 | 随机 | 判定 |")
        L.append("|---|---|---|---|---|---|")
        for m, r in sig.items():
            if not isinstance(r, dict):
                continue
            L.append(f"| `{m}` | {r.get('sig_bytes')} B | {r.get('good')} | "
                     f"{r.get('tampered')} | {r.get('random')} | {r.get('verdict')} |")
        L.append("")

    tp = result.get("tier_profile") or {}
    if tp:
        L.append("### 模型分层画像\n")
        L.append("| 模型 | 输出字数 | 输出 token | 延迟 |")
        L.append("|---|---|---|---|")
        for m, v in (tp.get("rows") or {}).items():
            L.append(f"| `{m}` | {v.get('chars')} | {v.get('out_tokens')} | "
                     f"{v.get('dt')}s |")
        L.append("")
        for pr in (tp.get("pairs") or []):
            L.append(f"- `{pr['a']}` 与 `{pr['b']}`：相似度 {pr['sim']}，"
                     f"长度比 {pr['len_ratio']}")
        L.append("")

    pc = result.get("peer_compare") or {}
    if pc.get("peers"):
        L.append("### 跨站输出比对\n")
        L.append("| 对比站 | 相似度 | 输出字数 |")
        L.append("|---|---|---|")
        for name, v in pc["peers"].items():
            L.append(f"| `{name}` | {v.get('sim', '-')} | {v.get('chars', '-')} |")
        L.append("")

    tf = result.get("tokenizer_family") or {}
    if tf:
        L.append("### 分词器家族（本地 tiktoken 排除法）\n")
        L.append(f"斜率 en=**{tf.get('slope_en')}** / zh=**{tf.get('slope_zh')}** "
                 f"（1.000 = OpenAI 的 o200k）；声称家族：`{tf.get('claimed') or '未知'}`\n")
        L.append("| 长度 | 官方 o200k | 上报 | 差值 |")
        L.append("|---|---|---|---|")
        for pt in (tf.get("points") or []):
            L.append(f"| {pt.get('lang')}/{pt.get('chars')} | {pt.get('official')} | "
                     f"{pt.get('relay')} | {pt.get('delta'):+d} |")
        L.append("")

    ob = result.get("official_baseline") or {}
    if ob:
        L.append("### 官方基线比对（分词指纹）\n")
        L.append(f"中转站：英文 **{ob.get('relay_ratio')}** / 中文 "
                 f"**{ob.get('relay_zh')}** 字符/token；"
                 f"最接近 **{ob.get('nearest')}**（差 {ob.get('gap', 0):.0%}）\n")
        L.append("| 官方厂商 | 英文 字符/token | 中文 字符/token |")
        L.append("|---|---|---|")
        zh = ob.get("official_zh") or {}
        for name, ratio in (ob.get("official") or {}).items():
            L.append(f"| `{name}` | {ratio} | {zh.get(name, '-')} |")
        L.append("")

    oc = result.get("official_count") or {}
    if oc:
        L.append("### 站方计数对账（Claude count_tokens，非独立对照）\n")
        L.append("| 模型 | 字符 | 站方计数 | 上报 | 倍数 |")
        L.append("|---|---|---|---|---|")
        for m, rows in oc.items():
            for r in rows:
                L.append(f"| `{m}` | {r.get('chars')} | {r.get('official')} | "
                         f"{r.get('reported')} | {r.get('ratio')}× |")
        L.append("")

    cc = result.get("claude_cache") or {}
    if cc:
        L.append("### Claude 提示缓存校验\n")
        L.append("| 模型 | 首次写入 | 第二次命中 | 输入 token（两次） |")
        L.append("|---|---|---|---|")
        for m, r in cc.items():
            L.append(f"| `{m}` | {r.get('created')} | {r.get('read')} | "
                     f"{r.get('in1')} / {r.get('in2')} |")
        L.append("")

    lk = result.get("leaks") or {}
    if lk:
        L.append("### 上游字段扫描\n")
        L.append("| 模型 | 命中特征 |")
        L.append("|---|---|")
        for m, v in lk.items():
            L.append(f"| `{m}` | {', '.join(v) if v else '干净'} |")
        L.append("")

    ft = result.get("features") or {}
    if ft:
        L.append("### 特性矩阵\n")
        L.append("| 模型 | 参数 |")
        L.append("|---|---|")
        for m, v in ft.items():
            if not isinstance(v, dict):
                continue
            parts = [f"{k}={v[k]}" for k in sorted(v)]
            L.append(f"| `{m}` | {' '.join(parts)} |")
        L.append("")

    sh = result.get("shape") or {}
    if sh:
        L.append("### 响应形态稳定性\n")
        L.append("| 模型 | 形态种类 | 唯一回答 | 复用样本 |")
        L.append("|---|---|---|---|")
        for m, v in sh.items():
            if not isinstance(v, dict):
                continue
            L.append(f"| `{m}` | {v.get('variants')} | {v.get('unique_out')} | "
                     f"{v.get('reused', 0)} |")
        L.append("")

    al = result.get("alias") or {}
    pairs = al.get("pairs") or []
    if pairs:
        L.append("### 跨模型同源检测\n")
        L.append("| 模型对 | 平均相似度 | 票数 |")
        L.append("|---|---|---|")
        for pr in pairs[:8]:
            L.append(f"| `{pr.get('a')}` × `{pr.get('b')}` | {pr.get('sim')} | "
                     f"{pr.get('votes')} |")
        L.append("")

    co = result.get("cutoff") or {}
    if co:
        L.append("### 知识边界\n")
        L.append("| 模型 | 答出的 2024–2025 事件 |")
        L.append("|---|---|")
        total = len(CUTOFF_FACTS)
        for m, k in co.items():
            L.append(f"| `{m}` | {k}/{total} |")
        L.append("")

    if result.get("meter"):
        L.append("### 计量审计明细\n")
        L.append("| 模型 | 400字符 | 1600字符 | 6400字符 | 放大倍数 |")
        L.append("|---|---|---|---|---|")
        for m, vals in result["meter"].items():
            got = [v.get("tokens") for v in vals]
            ok = [g for g in got if g]
            ratio = round(max(ok) / min(ok), 2) if ok and min(ok) else "-"
            L.append(f"| `{m}` | {got[0]} | {got[1] if len(got) > 1 else '-'} | "
                     f"{got[2] if len(got) > 2 else '-'} | {ratio} |")
        L.append("")

    a = result.get("assessment") or {}
    if a:
        L.append("### 中转站评估\n")
        rate = a.get("success_rate")
        oh = a.get("overhead_tokens")
        L.append(f"- 请求成功率：{('%.0f%%' % (rate*100)) if isinstance(rate,(int,float)) else '—'}")
        L.append(f"- 每请求固定额外开销：{('≈ %d token' % oh) if oh is not None else '—'}")
        rows = a.get("cost_rows") or []
        if rows:
            L.append("")
            L.append("| 真实提示 | 实际计费 | 多付倍数 |")
            L.append("|---|---|---|")
            for r in rows:
                L.append(f"| {r['prompt_tokens']} token | {r['billed_tokens']} token | **{r['multiplier']}×** |")
        L.append("")
        L.append(f"- 计费可信度：`{a.get('billing_trust', 'unknown')}`")
        flags = a.get("production_flags") or []
        L.append(f"- 生产可用性：{'未评估' if a.get('production_ready') is None else '存在阻断项'}"
                 + ("" if not (flags or a.get("blockers"))
                    else "（" + "；".join((a.get("blockers") or []) + flags) + "）"))
        L.append("")

        rel = a.get("relative") or {}
        if rel.get("endpoint_outliers") or rel.get("model_outliers"):
            L.append("### 站内相对异常（不需要外部基准）\n")
            for x in rel.get("endpoint_outliers") or []:
                L.append(f"- `{x['model']}`：{x['worst']} 比 {x['best']} 贵 "
                         f"**{x['factor']}×**，同一个站内部自相矛盾")
            for x in rel.get("model_outliers") or []:
                L.append(f"- `{x['costly']}`（{x['costly_tokens']} token）是 "
                         f"`{x['cheap']}`（{x['cheap_tokens']} token）的 "
                         f"**{x['factor']}×**，同站模型不该差这么多")
            L.append("")

        rec = a.get("recommendation") or {}
        if rec:
            L.append(f"### 用法建议：{rec.get('label', '')}\n")
            srows = rec.get("scenarios") or []
            if srows and any(x.get("multiplier") for x in srows):
                L.append("| 用法 | 真实提示 | 实际计费 | 多付 | 计费结论 |")
                L.append("|---|---|---|---|---|")
                mark = {"good": "✅ 合适", "ok": "⚠️ 勉强", "bad": "❌ 不合适",
                        "unknown": "—"}
                for x in srows:
                    L.append(f"| {x['name']} | {x['prompt_tokens']} token | "
                             f"{x['billed_tokens']} token | **{x['multiplier']}×** | "
                             f"{mark.get(x['fit'], '—')} |")
                L.append("")
            for rs in (rec.get("reasons") or []):
                L.append(f"- ⚠️ {rs}")
            for nt in (rec.get("notes") or []):
                L.append(f"- 💡 {nt}")
            L.append("")

    tok = result.get("tokenizer") or {}
    if tok and tok.get("available") is not False:
        L.append("### 绝对计量对账（真实分词 vs 上报）\n")
        L.append("| 模型 | 真实 | 上报 | 缓存 | 固定开销 | 倍数 |")
        L.append("|---|---|---|---|---|---|")
        for m, rows in tok.items():
            for r in rows:
                L.append(f"| `{m}` | {r['real']} | {r['reported']} | {r['cached']} | "
                         f"{r['overhead']:+d} | {r['ratio']}× |")
        L.append("")

    pr = result.get("protocols") or {}
    if pr:
        L.append("### 跨协议对照（同一 prompt）\n")
        L.append("| 模型 | 真实 | chat/completions | messages | responses |")
        L.append("|---|---|---|---|---|")
        for m, v in pr.items():
            ep = v.get("endpoints") or {}
            def _v(k):
                x = ep.get(k) or {}
                if x.get("implausible"):
                    return "—（不可信）"
                return x.get("reported", "—")
            L.append(f"| `{m}` | {v.get('real')} | {_v('chat/completions')} | "
                     f"{_v('messages')} | {_v('responses')} |")
        L.append("")

    tl = result.get("tools") or {}
    if tl:
        L.append("### 工具调用保真度\n")
        L.append("| 模型 | 是否调用 | schema 合规 | 说明 |")
        L.append("|---|---|---|---|")
        for m, v in tl.items():
            L.append(f"| `{m}` | {'✓' if v.get('called') else '✗'} | "
                     f"{'✓' if v.get('valid') else '✗'} | {v.get('reason')} |")
        L.append("")

    st = result.get("stream") or {}
    if st:
        L.append("### 流式粒度\n")
        L.append("| 模型 | 内容帧 | TTFT | 回放跨度 | 总耗时 | 判定 |")
        L.append("|---|---|---|---|---|---|")
        for m, v in st.items():
            if not isinstance(v, dict) or "ttft" not in v:
                continue
            def _num(x, unit="s"):
                return ("%.2f%s" % (x, unit)) if isinstance(x, (int, float)) else "—"
            L.append(f"| `{m}` | {v.get('chunks', v.get('content_chunks', '—'))} | "
                     f"{_num(v.get('ttft'))} | {_num(v.get('span'))} | "
                     f"{_num(v.get('duration'))} | "
                     f"{'假流式' if v.get('burst') else '正常/未判定'} |")
        L.append("")

    L.append("---\n")
    L.append("> 本报告由 relay_probe.py 生成。base_url 与 API Key 未写入任何文件，")
    L.append("> 报告中的地址与密钥均已替换为占位符。")
    return "\n".join(L)
