# -*- coding: utf-8 -*-
"""rp_plan —— 一次检测"跑哪些阶段、各采样几次、预算多少"的唯一来源。

以前 CLI 和 MCP 各写一套跳过逻辑，结果同名的 `low_quota` 在两边行为不同
（CLI 9 个请求，MCP 33 个请求）。这里把它收敛成一份计划，两边都消费它，
阶段自己在入口检查 `_gated()`。
"""
from __future__ import annotations

# 阶段标签 -> 是否属于"核心"（任何模式都跑）
LABELS = [
    "连通性与模型目录",
    "协议端点探测",
    "计量审计",
    "上游泄漏扫描",
    "Claude 签名校验",
    "Claude 提示缓存",
    "特性矩阵",
    "流式 SSE 骨架",
    "响应形态稳定性",
    "跨模型同源检测",
    "跨协议对照",
    "工具调用保真度",
    "输出侧约束",
    "绝对计量对账",
    "官方计数对账",
    "缓存行为",
    "公开价格",
    "知识边界",
    "官方基线比对",
    "分词器家族",
    "模型分层画像",
    "跨站输出比对",
]

# 低配额下砍掉的（都是请求大户）
LOW_QUOTA_SKIP = {
    "特性矩阵", "跨协议对照", "工具调用保真度", "输出侧约束",
    "绝对计量对账", "缓存行为", "知识边界", "跨模型同源检测",
    "响应形态稳定性",        # 要 2 次采样，低配额下优先保住计量与官方计数
    "官方基线比对",          # 要问好几家官方 API，低配额下不做
    "分词器家族",            # 要 4 次采样
    "跨站输出比对",          # 要打外部站点
}

FOCUS_ALLOW = {
    # 签名模式：只留目录/协议/签名/缓存
    "signature": {"连通性与模型目录", "协议端点探测",
                  "Claude 签名校验", "Claude 提示缓存"},
    # 计量模式：计量 + 官方计数（后者正是最精确的那半个）
    # 计量模式不探协议：计量失败本身就会暴露站点问题，省下的请求
    # 留给"官方计数"——那才是这个模式的价值所在
    "meter": {"连通性与模型目录", "计量审计", "官方计数对账", "官方基线比对", "分词器家族"},
    "leak": {"连通性与模型目录", "协议端点探测", "上游泄漏扫描"},
    # 分层画像：同站多个型号比表现，需要 >=2 个模型
    "tier": {"连通性与模型目录", "模型分层画像"},
    # 跨站比对：目标站 + 若干 peer
    "peer": {"连通性与模型目录", "跨站输出比对"},
}


def build_plan(mode: str = "quick", focus: str | None = None,
               low_quota: bool = False) -> dict:
    full = (mode == "full")
    plan = {
        "allowed": set(LABELS),
        "limit": None,              # None = 不覆盖调用方的 --limit
        "max_requests": 0,          # 0 = 不限
        "leaks": 12 if full else 8,
        "shape": 6 if full else 4,
        "prefix": True,
        "official_sizes": 2,     # count_tokens 跑几档
        "overhead": True,        # 是否测固定开销（每模型 1-2 次请求）
        "family": None,          # 只在这个家族里挑模型（focus=signature 要 Claude）
        "note": None,
    }

    # 分层画像是弱信号，别让它进每次 quick 的评分
    if not full and focus != "tier":
        plan["allowed"].discard("模型分层画像")
    if focus:
        plan["allowed"] = set(FOCUS_ALLOW.get(focus, set(LABELS)))
        plan["limit"] = 3 if focus == "tier" else 1
        if focus == "signature":
            plan["family"] = "anthropic"
        if focus == "meter":
            plan["official_sizes"] = 1     # 一档就够判断比值，省 2 个请求
            plan["overhead"] = False       # 固定开销另跑，本次不测
            plan["prefix"] = False         # 前缀测试要 6 次请求，会把预算吃光
            plan["meter_sizes"] = 2
        plan["max_requests"] = 12
        plan["note"] = f"focus={focus}：本次只跑指定检查"

    if low_quota:
        plan["allowed"] -= LOW_QUOTA_SKIP
        plan["limit"] = 1          # 只测一个模型，否则预算根本不够
        plan["leaks"] = 2
        plan["shape"] = 2
        plan["prefix"] = False
        plan["official_sizes"] = 1     # 省 2 个请求
        if not plan["max_requests"]:
            plan["max_requests"] = 12
        # 聚焦时的说明更具体，别被低配额覆盖
        plan["note"] = plan["note"] or "低配额模式：本次只跑最高信噪比的几项"

    return plan


def describe(plan: dict) -> str:
    """给日志用的一句话。"""
    n = len(plan["allowed"])
    bits = [f"{n} 个阶段"]
    if plan["max_requests"]:
        bits.append(f"预算 {plan['max_requests']} 次")
    if plan["limit"]:
        bits.append(f"{plan['limit']} 个模型")
    return "，".join(bits)


def set_samples(plan, samples):
    if samples is not None:
        if type(samples) is not int or not 1 <= samples <= 200:
            raise ValueError('samples 必须为 1–200 的整数')
        plan['leaks'] = samples
    return plan


def select_models(probe, ids, limit):
    probe._all_ids = list(ids)
    family = probe.plan.get('family')
    probe.models = [m for m in ids if not family or probe.family(m) == family][:limit]
    if family and not probe.models:
        probe.focus_unmet = True
        probe.skip('Claude 签名校验', '未找到匹配家族')


def execute(probe, result, run, full=False, meter_only=False):
    plan = probe.plan
    stages = [('meter', '计量审计', probe.s3_meter),
              ('tokenizer_family', '分词器家族', probe.s18_tokenizer_family),
              ('official_count', '官方计数对账', probe.s12_official),
              ('official_baseline', '官方基线比对', probe.s17_official)]
    if not meter_only:
        stages.append(('leaks', '上游泄漏扫描', lambda: probe.s4_leaks(plan['leaks'])))
        if full:
            stages += [('signature','Claude 签名校验',probe.s5_signature), ('claude_cache','Claude 提示缓存',probe.s6_cache)]
        stages += [('features','特性矩阵',probe.s7_features), ('stream','流式 SSE 骨架',probe.s8_stream),
                   ('shape','响应形态稳定性',lambda: probe.s9_shape(plan['shape'])), ('alias','跨模型同源检测',probe.s10_alias),
                   ('protocols','跨协议对照',probe.s13_protocols), ('tools','工具调用保真度',probe.s14_tools),
                   ('output_cap','输出侧约束',probe.s15_output), ('tokenizer','绝对计量对账',probe.s12_tokenizer),
                   ('cache','缓存行为',probe.s16_cache), ('pricing','公开价格',probe.pricing_report),
                   ('tier_profile','模型分层画像',probe.s19_tier_profile), ('peer_compare','跨站输出比对',probe.s20_peer_compare)]
        if full:
            stages.append(('cutoff','知识边界',probe.s11_cutoff))
    for key, label, fn in stages:
        result[key] = run(fn, label)
