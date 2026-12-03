# 证据判读（1.54.1）

身份 verdict 不再累加 finding 权重。仅对固定采样窗口输出 `clean`（未见可见标记）、`suspect`（出现可复核的不一致）、`unavailable`（未测或样本不全）。一次响应出现多个标记在分子中只计一次。结构字段证明协议有差异，不认证供应商；型号由站点自报。日期后缀只是快照形式相容，并非注册别名。观察比例不能外推为全站的模型替换率。

计量独立输出 anomaly / review / no_anomaly_observed / unknown。回算相等只能说明字段自洽。计数端点若在被测站内，不是独立官方对照；本地分词与站方分词不一定一致。缺样本不能判正常，账单须用供应商侧记录另行核对。以下为探针信号索引，不是替换证明或加权表。

## 失败处理与结论隔离

401（`auth_failed`）、余额不足（`BALANCE_EXHAUSTED`）、网络熔断或预算用尽可能使窗口不完整。403 只说明该次请求被拒。无有效输出不作身份匹配；已取得的异常不会因随后中断而消失，未执行的检查也不视为通过。

<!-- BEGIN GENERATED: codes -->

以下表格由 `rp_codes.py` 自动生成，**不要手改**；
改判据请改表，再跑 `tools/gen_codes_doc.py`。

| 代码 | 等级 | 置信度 | 触发条件 |
|---|---|---|---|
| `ALIASED_BY_METER` | warn | medium | f"{a} 与 {b} 在 {len(shared)} 个端点上报 token 完全一致" f"（{shared}），回答相似度 {avg:.2f} —— 同一 |
| `ALIASED_MODELS` | warn | high | f"{a} 与 {b} 在 {votes}/{len(prompts)} 个提示上相似度 ≥{threshold}" f"（平均 {avg:.3f}），很可能是 |
| `ALIAS_UNAVAILABLE` | info | low | "本次只测了 1 个模型（或样本不足），跨模型同源检测无法进行；" "这不是没发现问题，而是这项没测" |
| `BALANCE_EXHAUSTED` | fail | low | f"额度不足导致请求被拒（{hint[:80]}），结论不可信" \| "账户余额不足，所有模型调用被计费闸门拦截，无法得出任何模型层面的结论" |
| `CACHE_AND_METER_BROKEN` | bad | low | f"{len(big)} 字符的 system 只报 {accounted} token" f"（input={in1} + cache_creation={c |
| `CACHE_BILLED_DEDUCTED` | info | low | f"命中 {hit} token 后 prompt_tokens 从 {p1} 降到 {p2}，" f"缓存直接从账单里扣掉了" |
| `CACHE_BILLED_IN_PRICE` | info | low | f"命中 {hit} token，但 prompt_tokens 仍是 {p2}（≈冷启动 {p1}）——" f"折扣体现在价格而不是计数里，具体打几折只能看账 |
| `CACHE_BILLING` | info | low | f"响应带 cached_tokens（命中提示缓存），上报 token 可能含缓存部分；" f"若中转站对缓存打折，实际支出低于下表估算" |
| `CACHE_INCONSISTENT` | warn | medium | f"cached_tokens={hit} 超过冷启动 prompt_tokens={p1}，字段自相矛盾" |
| `CACHE_MISS` | warn | low | f"system 已按缓存计入（cache_creation={created}），" f"但第二次相同请求没有命中 read；可能是兼容层丢弃了 " f"ca |
| `CACHE_NOT_USED` | info | low | f"同一 1200 token prompt 连发两次都没命中缓存（冷={p1} 热={p2}）" |
| `COUNT_TOKENS_UNSUPPORTED` | info | low | "该站没有实现 /v1/messages/count_tokens，Claude 侧只能靠标定带对账" \| f"有 {unsupported} 个模型不支持  |
| `CUTOFF_LOW` | warn | high | f"只答出 {k}/{len(CUTOFF_FACTS)} 个 2024–2025 事件，" f"而同批最好的模型答出 {best} 个，疑似被降级到更老的模型 |
| `CUTOFF_SPREAD` | info | low | f"同批模型的知识边界差异达 {best - worst} 条" f"（{worst}~{best}/{len(CUTOFF_FACTS)}），可能是不同代际的 |
| `ENDPOINT_FORBIDDEN` | info | low | f"有 {forb} 次请求返回 403（权限/地区限制/风控），" f"相关模型或端点标为不可测；这不代表模型掺水" |
| `FINDING_CONFLICT` | info | high | "判据之间出现矛盾：" + "；".join(conflicts[:3]) |
| `ID_SWITCH` | warn | low | f"同一条流里出现 {sorted(id_prefixes)} 多种 id 前缀，说明中间被改写" |
| `LEAK_UNSAMPLED` | warn | low | "采样异常" \| f"{samples} 次采样全部失败" |
| `MAX_TOKENS_ADAPTED` | info | low | f"该模型的推理 token 超出预算，计量探针自动放宽到 " f"max_tokens={b} 才拿到结果" |
| `MAX_TOKENS_IGNORED` | bad | high | f"设 max_tokens={worst['cap']}，实际消耗 {worst['reported']} 个输出 token" f"（超 {worst['r |
| `METER_ABSURD` | bad | low | f"{biggest['chars']} 字符只报 {biggest['tokens']} token" f"（{round(biggest['chars']  |
| `METER_FAKE` | bad | high | f"输入从 {vals[0]['chars']} 增到 {vals[-1]['chars']} 字符，" f"token 只从 {lo} 变到 {hi}" |
| `METER_FINGERPRINT_SHARED` | info | low | f"{a} 与 {b} 上报 token 完全一致（{shared}），但回答差异较大" f"（相似度 {avg:.2f}）——更像同分词器家族的不同版本，不判 |
| `METER_INFLATED` | warn | medium | f"上报 token 是同族期望值（{exp}×）的 {min(ratios) / exp:.1f}~" f"{max(ratios) / exp:.1f} 倍 |
| `METER_LOCAL_RECOUNT` | warn | low | f"{len(ms)} 个模型对同一文本报出完全相同的 token 序列 {key}，" f"说明 usage 由中转站本地重算而非上游返回" |
| `METER_NOISY` | warn | low | f"上报 token 波动或偏离预期（{min(ratios)}×~{max(ratios)}×，" f"期望约 {exp}×），无法精确对账" |
| `METER_NONMONOTONIC` | bad | medium | f"三段文本互为严格前缀，两次测量 token 都非单调递增" f"（首测 {detail}），且全程无提示缓存干扰。长文本完整包含" f"短文本，任何真实分词 |
| `METER_NONMONOTONIC_FLAKY` | warn | low | f"首次读数非单调（{' → '.join(f'{c}:{t}' for c, t in zip(chars, toks))}），" f"重测后正常 —— 说明 |
| `METER_OFFICIAL_MISMATCH` | bad | low | f"count_tokens 端点与上报值差 " f"{max(x['ratio'] for x in bad)}×，连续 {len(bad)} 档成立。" f |
| `METER_PREFIX_INCONCLUSIVE` | info | low | f"前缀单调性无法验证：该站启用了提示缓存" f"（cached_tokens={pr.get('cached')}），同一请求在冷/热" f"缓存下报数不同（ |
| `METER_SIZE_ANOMALY` | warn | low | f"{vals[-2]['chars']} 字符报 {got[-2]} token，" f"{vals[-1]['chars']} 字符反而只报 {got[-1 |
| `METER_SLOW_GROWTH` | info | low | f"输入放大 {vals[-1]['chars']//max(1,vals[0]['chars'])} 倍，" f"token 仅放大 {round(ratio |
| `METER_UNREADABLE` | warn | low | "探测异常" \| hint |
| `METER_UNSTABLE` | warn | low | f"同一段文本两次报出不同 token（{toks[0]} vs {again}），计数不确定" |
| `MODEL_TIER_COLLAPSE` | info | low | f"`{top['a']}` 与 `{top['b']}` 的回答相似度 {top['sim']}、" f"长度比 {top['len_ratio']}；**这 |
| `MODEL_TIER_DISTINCT` | info | low | f"不同档次回答差异明显（最高相似度 {top['sim']}），" f"未见降级迹象" |
| `MULTI_VENDOR` | info | low | f"目录同时包含 {sorted(fams)}，是聚合中转站" |
| `NO_LOGPROBS` | info | low | "logprobs 参数被接受但未返回（多数中转站会丢弃）" |
| `NO_MODELS` | fail | low | f"/v1/models 不可用（{hint}）" |
| `NO_N` | info | low | "n=2 被忽略，只返回 1 个 choice" |
| `OFFICIAL_CLOSE_TO_OTHER` | info | low | f"最接近 {rp_official.cfg_of(best).get('label', best)}，" f"但没有任何声称厂商的官方 key，不能作为结论" |
| `OFFICIAL_INCONCLUSIVE` | info | low | f"中英文给出不同的最近厂商（英文→{best}，" f"中文→{best_zh}），说明分词指纹不足以锁定身份" |
| `OFFICIAL_MATCH` | info | low | f"与声称厂商 {label} 的斜率与截距都一致" |
| `OFFICIAL_NEAREST` | info | low | "各国产官方指纹：" + "、".join( f"{rp_official.cfg_of(p).get('label', p)}={v}" for p, v i |
| `OFFICIAL_OVERHEAD` | warn | medium | f"斜率与 {label} 一致，但每次请求多出约 {overhead:.0f} token " f"的固定开销（system 前缀/对话模板）；" f"不是换 |
| `OFFICIAL_TOKENIZER_ANOMALY` | warn | medium | detail + "（本站在分词器家族检查中已标为计费口径异常）" |
| `OFFICIAL_TOKENIZER_MISMATCH` | bad | high | detail + "（分词器家族检查同时给出家族不符，双重证据）" \| detail |
| `OFFICIAL_UNAVAILABLE` | info | low | "所有官方 API 都没取到样本，本次无法做基线比对" |
| `OUTPUT_HONEST` | info | low | f"确定性任务下输出 {reported} = 正文 {real} + 推理 {reasoning}，" f"差额 {gap} 在噪声范围内" |
| `OUTPUT_INFLATED` | warn | medium | f"确定性任务下正文 {real} token，扣掉 {reasoning} 个推理 token 后" f"仍上报 {effective} 个 —— 差额 {g |
| `OUTPUT_UNVERIFIABLE` | info | low | f"确定性任务下正文只有 {real} token，却上报 {reported} token" f"（差 {gap}）；响应没有 reasoning_token |
| `PARTIAL_RESULTS` | info | low | f"检测因「{gate}」中途中断，以下结论仅基于中断前已完成的采样" |
| `PEER_IDENTICAL_OUTPUT` | warn | medium | f"与 `{best['name']}` 的输出几乎逐字相同（相似度 {best['sim']}）；" f"两个独立上游不该这样，可能是同一家转卖或共享缓存" |
| `PEER_OUTPUT_DIFFERS` | info | low | f"与对比站的输出不同（最高相似度 {best['sim'] if best else '-'}），" f"不像是同一份缓存" |
| `PEER_UNAVAILABLE` | info | low | "所有对比站点都不可用" |
| `PREFIX_INJECTED` | warn | medium | f"每次请求被强制附带约 {med} token 前缀（波动 {spread}）；" f"100 token 的短请求实际按 {(100 + med) / 10 |
| `PRICING_LISTED` | info | low | f"该站公开了 {len(table)} 个模型的价格，已按实测计费倍数折算成" f"「每一百万真实 token 的实际成本」" |
| `PROBE_REJECTED` | info | low | "随机占位文本被安全策略拒绝（已尝试无害改写），" "该模型的计量本次无法测量；这不代表掺水" |
| `PROTOCOL_ASYMMETRY` | warn | medium | f"同一 prompt 真实 {real} token：{low_name}={lo}，" f"{high_name}={hi}，相差 {hi / lo:.1f |
| `RATE_LIMITED` | info | low | f"连续 {rl} 次 429 限流，采样量从 {want} 收缩到 {got}；" f"该站的限流阈值较低" |
| `RELAY_DOWN` | fail | low | e.reason + "：" + "；".join(e.errors[:3]) |
| `RELAY_ERROR_200` | warn | medium | f"HTTP 200 但响应体是错误：{str(msg)[:140]}" |
| `RESPONSES_STREAM_FAILED` | info | low | f"/v1/responses 流式不可用（{str(rr['error'])[:60]}）" |
| `RESPONSES_STREAM_NO_DELTA` | warn | medium | f"/v1/responses 支持流式但没吐任何增量事件" f"（收到 {rr['events'][:4]}），前端会一直转圈" |
| `RETURNED_MODEL_MISMATCH` | warn | medium | $.model 与请求不一致，未解释的别名或不同型号 |
| `SHAPE_SPLIT` | warn | low | f"{repeats} 次同样请求出现 {len(shapes)} 种响应结构，可能有多个上游" \| f"{len(reused)} 次采样出现 {len(s |
| `SIGNATURE_ABSENT` | info | low | "Claude 模型都没有返回 thinking 块，签名校验无法进行；" "正常的 Anthropic 兼容实现会返回 thinking" |
| `SIGNATURE_FOREIGN_VENDOR` | bad | high | f"声称是 {expect_vendor}，但 thinking 签名里的明文字段是 {foreign}" |
| `SIGNATURE_UNRECOGNIZED` | info | low | f"签名格式无法识别（{sv}），既不能证实也不能证伪" |
| `SIGNATURE_VENDOR_OK` | info | low | f"thinking 签名来源与声称一致（{known}）" |
| `SIG_NOT_VALIDATED` | bad | low | "原始/篡改/随机签名全部 200。官方文档明确签名用于校验回传的 " "thinking 块，且 Anthropic/Bedrock/Vertex 三家拒收彼 |
| `SIG_WEAK` | warn | low | "篡改签名仍被接受" |
| `SITE_INCONSISTENT` | warn | medium | f"同站模型开销差 {x['factor']}×：`{x['costly']}` " f"{x['costly_tokens']} token vs `{x[' |
| `SSE_SHAPE` | warn | medium | f"Anthropic 事件序列缺失：{sorted(set(events))}" |
| `STREAM_BURST` | info | low | f"首字后 {span:.2f}s 内回放完 {len(arrivals)} 帧" f"（总耗时 {dur:.2f}s），是先聚合再回放，不是真流式" \| f |
| `STREAM_EMPTY` | warn | low | f"整条流只有 {chunks} 帧，基本没有实际内容" |
| `STREAM_FAILED` | warn | low | f"流式请求失败：{hint}" |
| `STREAM_LEAK` | bad | low | "流式帧里出现 extra_content/thought_signature" |
| `STRUCT_LEAK` | bad | high | f"声称是 {expect}，响应里却出现不该有的字段 " f"{', '.join(struct)}" |
| `THINKING_EMPTY` | warn | low | "返回了 thinking 块但正文为空（签名来源无法识别）" |
| `THINKING_REJECTED` | warn | medium | "原始/篡改/随机签名全部返回 400，该站拒绝接收 thinking 块；" "多轮推理与工具调用会因此降级" |
| `THINKING_RELAY_MADE` | bad | high | detail |
| `TIME_BUDGET_TRUNCATED` | info | low | f"时间预算紧张，单模型采样次数从 {want} 收缩到 {got}" \| f"时间预算即将用尽，深度检查从 {len(ms)} 个模型收缩到 {keep}  |
| `TOKENIZER_BILLING_ANOMALY` | warn | medium | f"英文分词 {slope_char} 与标定 {ref[0]} 相符，" f"但中文 {slope_zh} 与标定 {ref[1]} 差 {dev_zh:.0 |
| `TOKENIZER_FAMILY_MATCH` | info | low | f"分词器斜率 en={s_en}/zh={s_zh}，与 OpenAI 的 o200k 同族" \| f"分词器斜率 en={s_en}/zh={s_zh}， |
| `TOKENIZER_FAMILY_MISMATCH` | warn | high | f"声称 Claude，但分词器斜率 en={s_en}/zh={s_zh} 与 OpenAI o200k 一致；" f"Claude 的分词器在中文上要多花  |
| `TOKENIZER_MINOR_DEVIATION` | info | low | f"分词 {slope_char} tokens/字符，比该型号标定 " f"{ref[0]} 高 {dev:.0%}；在容差内，但值得留意" |
| `TOKENIZER_PROFILE_UNKNOWN` | info | low | f"分词器斜率 en={s_en}/zh={s_zh}，无法归入已知家族" |
| `TOKENIZER_UNAVAILABLE` | info | low | "未安装 tiktoken，无法把上报 token 与真实分词对账" |
| `TOKENIZER_UNKNOWN_GENERATION` | info | low | f"斜率 en={s_en}/zh={s_zh} 与新一代 Claude 特征一致，" f"但该型号还没标定；不能据此判定计费异常{note}" |
| `TOKEN_ACCOUNTING_OK` | info | low | f"上报 token 与真实分词的预期比例一致（{min(ratios)}×~{max(ratios)}×，" f"{'Claude' if fam == 'a |
| `TOKEN_OVERHEAD` | info | medium | f"每请求被强制附带约 {oh} token（一句 'hi' 也要收这么多），" f"短请求的实际单价是名义价的多倍" \| f"每请求附带约 {oh} tok |
| `TOOL_ABSENT` | info | low | "强制 tool_choice 后仍没有返回 tool_call（兼容层可能丢弃了 tools）" |
| `TOOL_SCHEMA_DRIFT` | warn | medium | f"工具参数不符合严格 schema：{why}；原始参数 {raw}" |
| `TOOL_UNVERIFIABLE` | info | low | f"工具调用探测请求本身失败（HTTP {r.get('status')}），" f"不能据此认定兼容层丢弃了 tools" |
| `UPSTREAM_BROKEN` | bad | low | "HTTP 200 之后流内报 upstream_error，模型实际没有产出" |
| `USAGE_ARITHMETIC_BROKEN` | warn | low | f"usage 内部对不上：{bad_math[0]['math_why']}。" f"total_tokens 与分项不一致，说明计数是拼出来的" |
| `USAGE_FIELD_EXTRA` | info | low | f"usage 里有非常规子字段 {extras}；聚合站做字段归一化也会这样，" f"不作为掺水证据" |
| `USAGE_SHAPE_SPLIT` | bad | low | f"{repeats} 次同样请求出现 {len(usage_keysets)} 套不同的 usage 结构，" f"说明请求被分发到了不同的上游：{desc} |
| `VENDOR_LEAK` | bad | low | f"声称是 {expect}，但 {rec['used']} 次有效采样中出现 " f"{foreign} 的字段特征" |

<!-- END GENERATED: codes -->
