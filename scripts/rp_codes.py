# -*- coding: utf-8 -*-
"""rp_codes —— 所有 finding 代码的**单一事实来源**。"""
from __future__ import annotations

# code -> {level, confidence, trigger, notes}
CODES = {
    "RETURNED_MODEL_MISMATCH": {"level": "warn", "confidence": "medium", "trigger": "$.model 与请求不一致，未解释的别名或不同型号", "notes": "站点自报，不能证明后端身份。"},
    "ALIASED_BY_METER": {
        "level": "warn",
        "confidence": "medium",
        "trigger": 'f"{a} 与 {b} 在 {len(shared)} 个端点上报 token 完全一致" f"（{shared}），回答相似度 {avg:.2f} —— 同一后端换名字"',
        "notes": "",
    },
    "ALIASED_MODELS": {
        "level": "warn",
        "confidence": "high",
        "trigger": 'f"{a} 与 {b} 在 {votes}/{len(prompts)} 个提示上相似度 ≥{threshold}" f"（平均 {avg:.3f}），很可能是同一个后端挂了两个名字"',
        "notes": "",
    },
    "ALIAS_UNAVAILABLE": {
        "level": "info",
        "confidence": "low",
        "trigger": '"本次只测了 1 个模型（或样本不足），跨模型同源检测无法进行；" "这不是没发现问题，而是这项没测"',
        "notes": "",
    },
    "BALANCE_EXHAUSTED": {
        "level": "fail",
        "confidence": "low",
        "trigger": 'f"额度不足导致请求被拒（{hint[:80]}），结论不可信" | "账户余额不足，所有模型调用被计费闸门拦截，无法得出任何模型层面的结论"',
        "notes": "",
    },
    "CACHE_AND_METER_BROKEN": {
        "level": "bad",
        "confidence": "low",
        "trigger": 'f"{len(big)} 字符的 system 只报 {accounted} token" f"（input={in1} + cache_creation={created or 0}），" f"任何',
        "notes": "",
    },
    "CACHE_BILLED_DEDUCTED": {
        "level": "info",
        "confidence": "low",
        "trigger": 'f"命中 {hit} token 后 prompt_tokens 从 {p1} 降到 {p2}，" f"缓存直接从账单里扣掉了"',
        "notes": "",
    },
    "CACHE_BILLED_IN_PRICE": {
        "level": "info",
        "confidence": "low",
        "trigger": 'f"命中 {hit} token，但 prompt_tokens 仍是 {p2}（≈冷启动 {p1}）——" f"折扣体现在价格而不是计数里，具体打几折只能看账单"',
        "notes": "",
    },
    "CACHE_BILLING": {
        "level": "info",
        "confidence": "low",
        "trigger": 'f"响应带 cached_tokens（命中提示缓存），上报 token 可能含缓存部分；" f"若中转站对缓存打折，实际支出低于下表估算"',
        "notes": "",
    },
    "CACHE_INCONSISTENT": {
        "level": "warn",
        "confidence": "medium",
        "trigger": 'f"cached_tokens={hit} 超过冷启动 prompt_tokens={p1}，字段自相矛盾"',
        "notes": "",
    },
    "CACHE_MISS": {
        "level": "warn",
        "confidence": "low",
        "trigger": 'f"system 已按缓存计入（cache_creation={created}），" f"但第二次相同请求没有命中 read；可能是兼容层丢弃了 " f"cache_control，不等于掺水" | "第二次调用未命中缓存"',
        "notes": "",
    },
    "CACHE_NOT_USED": {
        "level": "info",
        "confidence": "low",
        "trigger": 'f"同一 1200 token prompt 连发两次都没命中缓存（冷={p1} 热={p2}）"',
        "notes": "",
    },
    "COUNT_TOKENS_UNSUPPORTED": {
        "level": "info",
        "confidence": "low",
        "trigger": '"该站没有实现 /v1/messages/count_tokens，Claude 侧只能靠标定带对账" | f"有 {unsupported} 个模型不支持 count_tokens，只对其余模型做了官方对账"',
        "notes": "",
    },
    "CUTOFF_LOW": {
        "level": "warn",
        "confidence": "high",
        "trigger": 'f"只答出 {k}/{len(CUTOFF_FACTS)} 个 2024–2025 事件，" f"而同批最好的模型答出 {best} 个，疑似被降级到更老的模型"',
        "notes": "",
    },
    "CUTOFF_SPREAD": {
        "level": "info",
        "confidence": "low",
        "trigger": 'f"同批模型的知识边界差异达 {best - worst} 条" f"（{worst}~{best}/{len(CUTOFF_FACTS)}），可能是不同代际的模型，仅供参考"',
        "notes": "",
    },
    "ENDPOINT_FORBIDDEN": {
        "level": "info",
        "confidence": "low",
        "trigger": 'f"有 {forb} 次请求返回 403（权限/地区限制/风控），" f"相关模型或端点标为不可测；这不代表模型掺水"',
        "notes": "",
    },
    "FINDING_CONFLICT": {
        "level": "info",
        "confidence": "high",
        "trigger": '"判据之间出现矛盾：" + "；".join(conflicts[:3])',
        "notes": "",
    },
    "ID_SWITCH": {
        "level": "warn",
        "confidence": "low",
        "trigger": 'f"同一条流里出现 {sorted(id_prefixes)} 多种 id 前缀，说明中间被改写"',
        "notes": "",
    },
    "LEAK_UNSAMPLED": {
        "level": "warn",
        "confidence": "low",
        "trigger": '"采样异常" | f"{samples} 次采样全部失败"',
        "notes": "",
    },
    "MAX_TOKENS_ADAPTED": {
        "level": "info",
        "confidence": "low",
        "trigger": 'f"该模型的推理 token 超出预算，计量探针自动放宽到 " f"max_tokens={b} 才拿到结果"',
        "notes": "",
    },
    "MAX_TOKENS_IGNORED": {
        "level": "bad",
        "confidence": "high",
        "trigger": 'f"设 max_tokens={worst[\'cap\']}，实际消耗 {worst[\'reported\']} 个输出 token" f"（超 {worst[\'reported\'] / worst[\'c',
        "notes": "",
    },
    "METER_ABSURD": {
        "level": "bad",
        "confidence": "low",
        "trigger": 'f"{biggest[\'chars\']} 字符只报 {biggest[\'tokens\']} token" f"（{round(biggest[\'chars\'] / biggest[\'tokens\'],',
        "notes": "",
    },
    "METER_FAKE": {
        "level": "bad",
        "confidence": "high",
        "trigger": 'f"输入从 {vals[0][\'chars\']} 增到 {vals[-1][\'chars\']} 字符，" f"token 只从 {lo} 变到 {hi}"',
        "notes": "",
    },
    "METER_FINGERPRINT_SHARED": {
        "level": "info",
        "confidence": "low",
        "trigger": 'f"{a} 与 {b} 上报 token 完全一致（{shared}），但回答差异较大" f"（相似度 {avg:.2f}）——更像同分词器家族的不同版本，不判同源"',
        "notes": "",
    },
    "METER_INFLATED": {
        "level": "warn",
        "confidence": "medium",
        "trigger": 'f"上报 token 是同族期望值（{exp}×）的 {min(ratios) / exp:.1f}~" f"{max(ratios) / exp:.1f} 倍，比例稳定，计费无法对账"',
        "notes": "",
    },
    "METER_LOCAL_RECOUNT": {
        "level": "warn",
        "confidence": "low",
        "trigger": 'f"{len(ms)} 个模型对同一文本报出完全相同的 token 序列 {key}，" f"说明 usage 由中转站本地重算而非上游返回"',
        "notes": "",
    },
    "METER_NOISY": {
        "level": "warn",
        "confidence": "low",
        "trigger": 'f"上报 token 波动或偏离预期（{min(ratios)}×~{max(ratios)}×，" f"期望约 {exp}×），无法精确对账"',
        "notes": "",
    },
    "METER_NONMONOTONIC": {
        "level": "bad",
        "confidence": "medium",
        "trigger": 'f"三段文本互为严格前缀，两次测量 token 都非单调递增" f"（首测 {detail}），且全程无提示缓存干扰。长文本完整包含" f"短文本，任何真实分词器都不可能报得更少 —— usage 不',
        "notes": "",
    },
    "METER_NONMONOTONIC_FLAKY": {
        "level": "warn",
        "confidence": "low",
        "trigger": 'f"首次读数非单调（{\' → \'.join(f\'{c}:{t}\' for c, t in zip(chars, toks))}），" f"重测后正常 —— 说明计数会抖动，但不能据此判定造假"',
        "notes": "",
    },
    "METER_OFFICIAL_MISMATCH": {
        "level": "bad",
        "confidence": "low",
        "trigger": 'f"count_tokens 端点与上报值差 " f"{max(x[\'ratio\'] for x in bad)}×，连续 {len(bad)} 档成立。" f"注意：该读数由**站方端点**返回，只',
        "notes": "",
    },
    "METER_PREFIX_INCONCLUSIVE": {
        "level": "info",
        "confidence": "low",
        "trigger": 'f"前缀单调性无法验证：该站启用了提示缓存" f"（cached_tokens={pr.get(\'cached\')}），同一请求在冷/热" f"缓存下报数不同（读数 {\' → \'.join(f\'{c} | "重测时出现提示缓存，前缀单调性无法验证"',
        "notes": "",
    },
    "METER_SIZE_ANOMALY": {
        "level": "warn",
        "confidence": "low",
        "trigger": 'f"{vals[-2][\'chars\']} 字符报 {got[-2]} token，" f"{vals[-1][\'chars\']} 字符反而只报 {got[-1]} token。" f"文本不同不构成',
        "notes": "",
    },
    "METER_SLOW_GROWTH": {
        "level": "info",
        "confidence": "low",
        "trigger": 'f"输入放大 {vals[-1][\'chars\']//max(1,vals[0][\'chars\'])} 倍，" f"token 仅放大 {round(ratio,2)} 倍"',
        "notes": "",
    },
    "METER_UNREADABLE": {
        "level": "warn",
        "confidence": "low",
        "trigger": '"探测异常" | hint',
        "notes": "",
    },
    "METER_UNSTABLE": {
        "level": "warn",
        "confidence": "low",
        "trigger": 'f"同一段文本两次报出不同 token（{toks[0]} vs {again}），计数不确定"',
        "notes": "",
    },
    "MODEL_TIER_COLLAPSE": {
        "level": "info",
        "confidence": "low",
        "trigger": 'f"`{top[\'a\']}` 与 `{top[\'b\']}` 的回答相似度 {top[\'sim\']}、" f"长度比 {top[\'len_ratio\']}；**这只是相似度提示，不能判定降级**" f"',
        "notes": "",
    },
    "MODEL_TIER_DISTINCT": {
        "level": "info",
        "confidence": "low",
        "trigger": 'f"不同档次回答差异明显（最高相似度 {top[\'sim\']}），" f"未见降级迹象"',
        "notes": "",
    },
    "MULTI_VENDOR": {
        "level": "info",
        "confidence": "low",
        "trigger": 'f"目录同时包含 {sorted(fams)}，是聚合中转站"',
        "notes": "",
    },
    "NO_LOGPROBS": {
        "level": "info",
        "confidence": "low",
        "trigger": '"logprobs 参数被接受但未返回（多数中转站会丢弃）"',
        "notes": "",
    },
    "NO_MODELS": {
        "level": "fail",
        "confidence": "low",
        "trigger": 'f"/v1/models 不可用（{hint}）"',
        "notes": "",
    },
    "NO_N": {
        "level": "info",
        "confidence": "low",
        "trigger": '"n=2 被忽略，只返回 1 个 choice"',
        "notes": "",
    },
    "OFFICIAL_CLOSE_TO_OTHER": {
        "level": "info",
        "confidence": "low",
        "trigger": 'f"最接近 {rp_official.cfg_of(best).get(\'label\', best)}，" f"但没有任何声称厂商的官方 key，不能作为结论"',
        "notes": "",
    },
    "OFFICIAL_INCONCLUSIVE": {
        "level": "info",
        "confidence": "low",
        "trigger": 'f"中英文给出不同的最近厂商（英文→{best}，" f"中文→{best_zh}），说明分词指纹不足以锁定身份"',
        "notes": "",
    },
    "OFFICIAL_MATCH": {
        "level": "info",
        "confidence": "low",
        "trigger": 'f"与声称厂商 {label} 的斜率与截距都一致"',
        "notes": "",
    },
    "OFFICIAL_NEAREST": {
        "level": "info",
        "confidence": "low",
        "trigger": '"各国产官方指纹：" + "、".join( f"{rp_official.cfg_of(p).get(\'label\', p)}={v}" for p, v in en_fps.items()) + ',
        "notes": "",
    },
    "OFFICIAL_OVERHEAD": {
        "level": "warn",
        "confidence": "medium",
        "trigger": 'f"斜率与 {label} 一致，但每次请求多出约 {overhead:.0f} token " f"的固定开销（system 前缀/对话模板）；" f"不是换模型，是每次都白付这些 token"',
        "notes": "",
    },
    "OFFICIAL_TOKENIZER_ANOMALY": {
        "level": "warn",
        "confidence": "medium",
        "trigger": 'detail + "（本站在分词器家族检查中已标为计费口径异常）"',
        "notes": "",
    },
    "OFFICIAL_TOKENIZER_MISMATCH": {
        "level": "bad",
        "confidence": "high",
        "trigger": 'detail + "（分词器家族检查同时给出家族不符，双重证据）" | detail',
        "notes": "",
    },
    "OFFICIAL_UNAVAILABLE": {
        "level": "info",
        "confidence": "low",
        "trigger": '"所有官方 API 都没取到样本，本次无法做基线比对"',
        "notes": "",
    },
    "OUTPUT_HONEST": {
        "level": "info",
        "confidence": "low",
        "trigger": 'f"确定性任务下输出 {reported} = 正文 {real} + 推理 {reasoning}，" f"差额 {gap} 在噪声范围内"',
        "notes": "",
    },
    "OUTPUT_INFLATED": {
        "level": "warn",
        "confidence": "medium",
        "trigger": 'f"确定性任务下正文 {real} token，扣掉 {reasoning} 个推理 token 后" f"仍上报 {effective} 个 —— 差额 {gap} 无法解释"',
        "notes": "",
    },
    "OUTPUT_UNVERIFIABLE": {
        "level": "info",
        "confidence": "low",
        "trigger": 'f"确定性任务下正文只有 {real} token，却上报 {reported} token" f"（差 {gap}）；响应没有 reasoning_tokens 字段，差额来源无法核实。" f"要证',
        "notes": "",
    },
    "PARTIAL_RESULTS": {
        "level": "info",
        "confidence": "low",
        "trigger": 'f"检测因「{gate}」中途中断，以下结论仅基于中断前已完成的采样"',
        "notes": "",
    },
    "PEER_IDENTICAL_OUTPUT": {
        "level": "warn",
        "confidence": "medium",
        "trigger": 'f"与 `{best[\'name\']}` 的输出几乎逐字相同（相似度 {best[\'sim\']}）；" f"两个独立上游不该这样，可能是同一家转卖或共享缓存"',
        "notes": "",
    },
    "PEER_OUTPUT_DIFFERS": {
        "level": "info",
        "confidence": "low",
        "trigger": 'f"与对比站的输出不同（最高相似度 {best[\'sim\'] if best else \'-\'}），" f"不像是同一份缓存"',
        "notes": "",
    },
    "PEER_UNAVAILABLE": {
        "level": "info",
        "confidence": "low",
        "trigger": '"所有对比站点都不可用"',
        "notes": "",
    },
    "PREFIX_INJECTED": {
        "level": "warn",
        "confidence": "medium",
        "trigger": 'f"每次请求被强制附带约 {med} token 前缀（波动 {spread}）；" f"100 token 的短请求实际按 {(100 + med) / 100:.1f}× 计费，" f"长 pro',
        "notes": "",
    },
    "PRICING_LISTED": {
        "level": "info",
        "confidence": "low",
        "trigger": 'f"该站公开了 {len(table)} 个模型的价格，已按实测计费倍数折算成" f"「每一百万真实 token 的实际成本」"',
        "notes": "",
    },
    "PROBE_REJECTED": {
        "level": "info",
        "confidence": "low",
        "trigger": '"随机占位文本被安全策略拒绝（已尝试无害改写），" "该模型的计量本次无法测量；这不代表掺水"',
        "notes": "",
    },
    "PROTOCOL_ASYMMETRY": {
        "level": "warn",
        "confidence": "medium",
        "trigger": 'f"同一 prompt 真实 {real} token：{low_name}={lo}，" f"{high_name}={hi}，相差 {hi / lo:.1f}×。" f"**优先用 /v1/{\'m',
        "notes": "",
    },
    "RATE_LIMITED": {
        "level": "info",
        "confidence": "low",
        "trigger": 'f"连续 {rl} 次 429 限流，采样量从 {want} 收缩到 {got}；" f"该站的限流阈值较低"',
        "notes": "",
    },
    "RELAY_DOWN": {
        "level": "fail",
        "confidence": "low",
        "trigger": 'e.reason + "：" + "；".join(e.errors[:3])',
        "notes": "",
    },
    "RELAY_ERROR_200": {
        "level": "warn",
        "confidence": "medium",
        "trigger": 'f"HTTP 200 但响应体是错误：{str(msg)[:140]}"',
        "notes": "",
    },
    "RESPONSES_STREAM_FAILED": {
        "level": "info",
        "confidence": "low",
        "trigger": 'f"/v1/responses 流式不可用（{str(rr[\'error\'])[:60]}）"',
        "notes": "",
    },
    "RESPONSES_STREAM_NO_DELTA": {
        "level": "warn",
        "confidence": "medium",
        "trigger": 'f"/v1/responses 支持流式但没吐任何增量事件" f"（收到 {rr[\'events\'][:4]}），前端会一直转圈"',
        "notes": "",
    },
    "SHAPE_SPLIT": {
        "level": "warn",
        "confidence": "low",
        "trigger": 'f"{repeats} 次同样请求出现 {len(shapes)} 种响应结构，可能有多个上游" | f"{len(reused)} 次采样出现 {len(shapes)} 种响应结构，可能有多个上游"',
        "notes": "",
    },
    "SIGNATURE_ABSENT": {
        "level": "info",
        "confidence": "low",
        "trigger": '"Claude 模型都没有返回 thinking 块，签名校验无法进行；" "正常的 Anthropic 兼容实现会返回 thinking"',
        "notes": "",
    },
    "SIGNATURE_FOREIGN_VENDOR": {
        "level": "bad",
        "confidence": "high",
        "trigger": 'f"声称是 {expect_vendor}，但 thinking 签名里的明文字段是 {foreign}"',
        "notes": "",
    },
    "SIGNATURE_UNRECOGNIZED": {
        "level": "info",
        "confidence": "low",
        "trigger": 'f"签名格式无法识别（{sv}），既不能证实也不能证伪"',
        "notes": "",
    },
    "SIGNATURE_VENDOR_OK": {
        "level": "info",
        "confidence": "low",
        "trigger": 'f"thinking 签名来源与声称一致（{known}）"',
        "notes": "",
    },
    "SIG_NOT_VALIDATED": {
        "level": "bad",
        "confidence": "low",
        "trigger": '"原始/篡改/随机签名全部 200。官方文档明确签名用于校验回传的 " "thinking 块，且 Anthropic/Bedrock/Vertex 三家拒收彼此的签名；" "全 200 说明该站没有',
        "notes": "",
    },
    "SIG_WEAK": {
        "level": "warn",
        "confidence": "low",
        "trigger": '"篡改签名仍被接受"',
        "notes": "",
    },
    "SITE_INCONSISTENT": {
        "level": "warn",
        "confidence": "medium",
        "trigger": 'f"同站模型开销差 {x[\'factor\']}×：`{x[\'costly\']}` " f"{x[\'costly_tokens\']} token vs `{x[\'cheap\']}` " f"{x[\'ch',
        "notes": "",
    },
    "SSE_SHAPE": {
        "level": "warn",
        "confidence": "medium",
        "trigger": 'f"Anthropic 事件序列缺失：{sorted(set(events))}"',
        "notes": "",
    },
    "STREAM_BURST": {
        "level": "info",
        "confidence": "low",
        "trigger": 'f"首字后 {span:.2f}s 内回放完 {len(arrivals)} 帧" f"（总耗时 {dur:.2f}s），是先聚合再回放，不是真流式" | f"首字后 {span:.2f}s 内回放完 {len(arrivals)} 个内容帧" f"（总耗时 {dur:.2f}s），是先聚合再回放，不是真流式"',
        "notes": "",
    },
    "STREAM_EMPTY": {
        "level": "warn",
        "confidence": "low",
        "trigger": 'f"整条流只有 {chunks} 帧，基本没有实际内容"',
        "notes": "",
    },
    "STREAM_FAILED": {
        "level": "warn",
        "confidence": "low",
        "trigger": 'f"流式请求失败：{hint}"',
        "notes": "",
    },
    "STREAM_LEAK": {
        "level": "bad",
        "confidence": "low",
        "trigger": '"流式帧里出现 extra_content/thought_signature"',
        "notes": "",
    },
    "STRUCT_LEAK": {
        "level": "bad",
        "confidence": "high",
        "trigger": 'f"声称是 {expect}，响应里却出现不该有的字段 " f"{\', \'.join(struct)}"',
        "notes": "",
    },
    "THINKING_EMPTY": {
        "level": "warn",
        "confidence": "low",
        "trigger": '"返回了 thinking 块但正文为空（签名来源无法识别）"',
        "notes": "",
    },
    "THINKING_REJECTED": {
        "level": "warn",
        "confidence": "medium",
        "trigger": '"原始/篡改/随机签名全部返回 400，该站拒绝接收 thinking 块；" "多轮推理与工具调用会因此降级"',
        "notes": "",
    },
    "THINKING_RELAY_MADE": {
        "level": "bad",
        "confidence": "high",
        "trigger": 'detail',
        "notes": "",
    },
    "TIME_BUDGET_TRUNCATED": {
        "level": "info",
        "confidence": "low",
        "trigger": 'f"时间预算紧张，单模型采样次数从 {want} 收缩到 {got}" | f"时间预算即将用尽，深度检查从 {len(ms)} 个模型收缩到 {keep} 个"',
        "notes": "",
    },
    "TOKENIZER_BILLING_ANOMALY": {
        "level": "warn",
        "confidence": "medium",
        "trigger": 'f"英文分词 {slope_char} 与标定 {ref[0]} 相符，" f"但中文 {slope_zh} 与标定 {ref[1]} 差 {dev_zh:.0%}；" f"中文用户会被多收" | f"该型号标定值为 {ref[0]} tokens/字符，" f"实测 {slope_char}（差 {dev:.0%}）；" f"计量口径与该型号不符，不等于换模型"',
        "notes": "",
    },
    "TOKENIZER_FAMILY_MATCH": {
        "level": "info",
        "confidence": "low",
        "trigger": 'f"分词器斜率 en={s_en}/zh={s_zh}，与 OpenAI 的 o200k 同族" | f"分词器斜率 en={s_en}/zh={s_zh}，符合 Anthropic 分词器特征" f"（中文明显更费 token）"',
        "notes": "",
    },
    "TOKENIZER_FAMILY_MISMATCH": {
        "level": "warn",
        "confidence": "high",
        "trigger": 'f"声称 Claude，但分词器斜率 en={s_en}/zh={s_zh} 与 OpenAI o200k 一致；" f"Claude 的分词器在中文上要多花 30%+ token，这里没有这个特征" | f"声称 GPT，但分词器斜率 en={s_en}/zh={s_zh} 呈现 Anthropic 特征" f"（中文多花 token），不像 OpenAI o200k"',
        "notes": "",
    },
    "TOKENIZER_MINOR_DEVIATION": {
        "level": "info",
        "confidence": "low",
        "trigger": 'f"分词 {slope_char} tokens/字符，比该型号标定 " f"{ref[0]} 高 {dev:.0%}；在容差内，但值得留意"',
        "notes": "",
    },
    "TOKENIZER_PROFILE_UNKNOWN": {
        "level": "info",
        "confidence": "low",
        "trigger": 'f"分词器斜率 en={s_en}/zh={s_zh}，无法归入已知家族"',
        "notes": "",
    },
    "TOKENIZER_UNAVAILABLE": {
        "level": "info",
        "confidence": "low",
        "trigger": '"未安装 tiktoken，无法把上报 token 与真实分词对账"',
        "notes": "",
    },
    "TOKENIZER_UNKNOWN_GENERATION": {
        "level": "info",
        "confidence": "low",
        "trigger": 'f"斜率 en={s_en}/zh={s_zh} 与新一代 Claude 特征一致，" f"但该型号还没标定；不能据此判定计费异常{note}"',
        "notes": "",
    },
    "TOKEN_ACCOUNTING_OK": {
        "level": "info",
        "confidence": "low",
        "trigger": 'f"上报 token 与真实分词的预期比例一致（{min(ratios)}×~{max(ratios)}×，" f"{\'Claude\' if fam == \'anthropic\' else \'Open | f"上报 token 落在预期区间（{min(ratios)}×~{max(ratios)}×，" f"期望约 {exp}×）"',
        "notes": "",
    },
    "TOKEN_OVERHEAD": {
        "level": "info",
        "confidence": "medium",
        "trigger": 'f"每请求被强制附带约 {oh} token（一句 \'hi\' 也要收这么多），" f"短请求的实际单价是名义价的多倍" | f"每请求附带约 {oh} token 的固定上下文"',
        "notes": "",
    },
    "TOOL_ABSENT": {
        "level": "info",
        "confidence": "low",
        "trigger": '"强制 tool_choice 后仍没有返回 tool_call（兼容层可能丢弃了 tools）"',
        "notes": "",
    },
    "TOOL_SCHEMA_DRIFT": {
        "level": "warn",
        "confidence": "medium",
        "trigger": 'f"工具参数不符合严格 schema：{why}；原始参数 {raw}"',
        "notes": "",
    },
    "TOOL_UNVERIFIABLE": {
        "level": "info",
        "confidence": "low",
        "trigger": 'f"工具调用探测请求本身失败（HTTP {r.get(\'status\')}），" f"不能据此认定兼容层丢弃了 tools"',
        "notes": "",
    },
    "UPSTREAM_BROKEN": {
        "level": "bad",
        "confidence": "low",
        "trigger": '"HTTP 200 之后流内报 upstream_error，模型实际没有产出"',
        "notes": "",
    },
    "USAGE_ARITHMETIC_BROKEN": {
        "level": "warn",
        "confidence": "low",
        "trigger": 'f"usage 内部对不上：{bad_math[0][\'math_why\']}。" f"total_tokens 与分项不一致，说明计数是拼出来的"',
        "notes": "",
    },
    "USAGE_FIELD_EXTRA": {
        "level": "info",
        "confidence": "low",
        "trigger": 'f"usage 里有非常规子字段 {extras}；聚合站做字段归一化也会这样，" f"不作为掺水证据"',
        "notes": "",
    },
    "USAGE_SHAPE_SPLIT": {
        "level": "bad",
        "confidence": "low",
        "trigger": 'f"{repeats} 次同样请求出现 {len(usage_keysets)} 套不同的 usage 结构，" f"说明请求被分发到了不同的上游：{desc}"',
        "notes": "",
    },
    "VENDOR_LEAK": {
        "level": "bad",
        "confidence": "low",
        "trigger": 'f"声称是 {expect}，但 {rec[\'used\']} 次有效采样中出现 " f"{foreign} 的字段特征"',
        "notes": "",
    },
}


# ---- 互斥：同一份报告里不该同时出现 ----
EXCLUSIVE = [
    ("OFFICIAL_OVERHEAD", "OFFICIAL_TOKENIZER_MISMATCH",
     "斜率相同 vs 斜率不同，二者只能有一个"),
    ("OFFICIAL_MATCH", "OFFICIAL_OVERHEAD", "一致就不该有额外开销告警"),
    ("OFFICIAL_MATCH", "OFFICIAL_TOKENIZER_MISMATCH", "一致就不该有斜率差"),
    ("OFFICIAL_NEAREST", "OFFICIAL_MATCH", "没 key 只能排名 vs 有 key 才对账"),
    ("PEER_IDENTICAL_OUTPUT", "PEER_OUTPUT_DIFFERS", "逐字相同 vs 不同"),
    ("MODEL_TIER_COLLAPSE", "MODEL_TIER_DISTINCT", "雷同 vs 有差异"),
    ("PEER_UNAVAILABLE", "PEER_IDENTICAL_OUTPUT", "都不可用就不可能有相同输出"),
    ("OFFICIAL_UNAVAILABLE", "OFFICIAL_MATCH", "没样本 vs 对账成功"),
]

# ---- 抑制：前者出现时，后者必须被降级或不产生 ----
# (压制方, 被压制方, 理由, 例外)  —— 例外出现时不构成冲突
SUPPRESSES = [
    ("TOKENIZER_BILLING_ANOMALY", "OFFICIAL_TOKENIZER_MISMATCH",
     "已判为自研分词器/计费口径，斜率差不能再当硬证据",
     "TOKENIZER_FAMILY_MISMATCH"),
    ("TOKENIZER_FAMILY_MATCH", "TOKENIZER_FAMILY_MISMATCH", "家族一致与不符互斥"),
    ("TOKENIZER_FAMILY_MATCH", "TOKENIZER_BILLING_ANOMALY", "家族一致就不该报计费异常"),
    ("TOKENIZER_FAMILY_MISMATCH", "TOKENIZER_FAMILY_MATCH", "反向同样成立"),
]


def violations(findings) -> list[str]:
    """检查一组 findings 是否违反互斥/抑制规则。返回人类可读的问题列表。"""
    codes = {f["code"] for f in findings if isinstance(f, dict)}
    bad = []
    for a, b, why in EXCLUSIVE:
        if a in codes and b in codes:
            bad.append(f"{a} 与 {b} 不该同时出现（{why}）")
    for rule in SUPPRESSES:
        a, b, why = rule[0], rule[1], rule[2]
        unless = rule[3] if len(rule) > 3 else None
        if a in codes and b in codes:
            if unless and unless in codes:
                continue          # 例外成立：允许同时出现
            bad.append(f"{a} 出现时 {b} 应被压制（{why}）")
    return bad


def render_table() -> str:
    """把登记表渲染成 markdown（scoring.md 由它生成，CI 校验一致）。"""
    rows = ["| 代码 | 等级 | 置信度 | 触发条件 |", "|---|---|---|---|"]
    for code in sorted(CODES):
        r = CODES[code]
        trig = (r.get("trigger") or "").replace("|", "\\|")[:80]
        rows.append(f"| `{code}` | {r['level']} | {r['confidence']} | {trig} |")
    return "\n".join(rows)
