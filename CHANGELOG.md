# Changelog

All notable changes to this project are documented here.
This project follows [Semantic Versioning](https://semver.org/).

## [1.54.1] — 2026-11-23

- 身份结论改为逐型号有效样本的可见差异，不再累加告警分。增加每次观测、自报型号分布、固定样本预算和结构标记去重。
- 缓存、算术、生成约束、分词估算和站方计数独立判读。未知值不是零，计量异常不构成换模证据。
- CLI 与 MCP 共用检查编排；修复请求预算、比较流式、目录与价格字段；本机 MCP 密钥绑定 HTTPS origin。
- 接口迁移：依赖旧 `watered` / `badly_watered` 或风险分阈值的调用方应改读 `assessment.identity` 与 `assessment.metering`，不要把 `clean` 或标记样本数用于身份认证。

## [1.54.0] — 2026-11-22

收尾一致性修复。修完这一版，no-key 能力正式冻结。

### Fixed
- **`s19_tier_profile` 与 `limitations.md` 自相矛盾**：文档刚写完"速度/长度/相似度
  已被证伪"，s19 却还在用相似度发 `warn`，还会把干净站从 🟢 拉到 🟡。
  现在 `MODEL_TIER_COLLAPSE` **降为 info**，detail 里直接写
  「这只是相似度提示，不能判定降级」，不进风险分。
- **中文采样失败时新代仍被误报计费异常**：`TOKENIZER_UNKNOWN_GENERATION`
  原来要求 `s_zh >= 1.40`，中文档失败（`None`）就漏到 `BILLING_ANOMALY`。
  现在 `s_zh is None` 也算，并按英文特征归类。
- **中文缺失时给了完整 MATCH**：ref 路径里英文对上就直接说"符合 Anthropic"，
  没提中文没采。现在 detail 注明「中文未采样，未做中文比对」。
- **5%–12% 的加价被静默放过**：新增 `TOKENIZER_MINOR_DEVIATION`（info），
  偏离标定 5%~12% 时提示"在容差内但值得留意"，>12% 仍是 `BILLING_ANOMALY`。

### Changed
- `rp_ref` 的标定值在结果里带 `source: "relay-calibrated"`，
  不再暗示它是官方真值。

### 冻结说明
无官方 key 时，检测能力到此为止：同代降级与"两站同一上游"原理上做不到，
已写进 `limitations.md`。后续只做 bug 修复，不再加 no-key 判据。

### Tests
- 343 → 345：`MODEL_TIER_COLLAPSE` 必须为 info、中文缺失归入未标定新代、
  `TOKENIZER_MINOR_DEVIATION` 不被误升级。

## [1.53.0] — 2026-11-22

用真实数据证伪"同代降级检测"，把它写进能力边界文档。

### Added
- **`references/limitations.md`**：记录做过的实验与否定结论，避免重复投入。

### 实验结论（三站真实数据）

**1. 速度 / 思考量 / 输出长度 不能区分同代档次**

| 站点 | opus tok/s | sonnet | haiku |
|---|---|---|---|
| 站点A | 24.7 | 42.9 | 不可用 |
| 站点B | 53.3 | 46.7 | 64.0 |
| 站点C | 72.0 | 82.5 | 77.4 |

同一档次跨站差 **3 倍**（24.7~72.0），同站跨档次只差 ~20%，且顺序不稳。
思考 token 在 27 次采样里只有 1 次非零。

**2. 能力题不能区分**

5 道有唯一答案的题：三档答对率 4.3 / 4.7 / 3.3（haiku 的 0/5 是 站点A
模型不可用导致，剔除后三档都是 5/5）。

### 结论
同代降级**没有可用判据**。工具不提供该判定，报告里也不会假装测过。
如果将来要做，只剩"官方 key 对照"或"难题基准"两条路。

## [1.52.0] — 2026-11-22

把 `rp_codes` 变成真正的单一事实来源，并修掉三个判定偏差。

### Changed
- **置信度只有一个来源**：`add()` 现在从 `rp_codes.CODES[code]["confidence"]`
  取值，`rp_core.CONFIDENCE` 只作回落。之前两张表并存，测试查一张、
  报告用另一张，随时可能漂移。
- **`scoring.md` 的判据表改为生成**：新增 `tools/gen_codes_doc.py`，
  从 `rp_codes` 渲染出 98 行速查表（带 `BEGIN/END GENERATED` 标记）；
  `test_docs_table_matches_registry` 校验文档与表**逐字一致**，过期就红。

### Fixed
- **未标定的新一代 Claude 会被误报计费异常**：新代斜率约 1.356，
  旧逻辑落到 `s_en >= 1.10` 就报 `TOKENIZER_BILLING_ANOMALY`。
  现在先判「像没进表的新代」（`1.20 ≤ en ≤ 1.50` 且 `zh ≥ 1.40`）→
  `TOKENIZER_UNKNOWN_GENERATION`（info），不再冤枉。
- **有参考值时只看英文**：中文被放大 2 倍的站会直接判 MATCH。
  现在中文也拟合、也和 `ref[1]` 比，中英都过才算匹配。
- **`FINDING_CONFLICT` 会重复**：`score()` 被多次调用时每次都会加。
  现在有守卫，同一份报告只出现一条。

### Tests
- 338 → 343：文档表一致性、置信度单一来源、冲突不重复、
  未标定新代、中文注水。

## [1.51.0] — 2026-11-22

把分词参考表扩展到 14 个型号，发现 Claude 只有**两代分词器**。

### Added
- `rp_ref.TOKENIZER_REF` 从 4 个型号扩到 14 个；新增 `generation_of(model)`。
- 两轮跨三站标定（每型号 4 档 × 3 站），同一型号**跨站极差 0.000**。

### 关键发现

| 代次 | 英文 tokens/字符 | 覆盖型号 |
|---|---|---|
| **旧代** | **0.1658** | opus-4-6、sonnet-4-6、haiku-4-5 |
| **新代** | **0.2125** | opus-4-7/4-8/5/5-5、sonnet-5/5-5、haiku-5-5、fable-5/5-1/5-2 |

中文斜率在**所有型号、所有站点**都是 `1.2357`——中文成本由逐字决定，
不同型号没有差异。

### 意义
- 之前"一个 1.059 套所有型号"必然误报新一代模型；
- 现在只要知道型号，就能判断"这个计量对不对得上这个型号"；
- 但**同代内仍然分不出来**：`sonnet-4-6` 和 `haiku-4-5` 斜率完全相同（0.1658），
  所以"Haiku 冒充 Sonnet"这个盲区，分词器法原理上解决不了。

### Tests
- 336 → 338：两代判定、最长关键字优先（`sonnet-5-5` 不会匹配成 `sonnet-5`）。

## [1.50.0] — 2026-11-21

按型号标定分词参考值，修掉"新一代 Claude 被误判计费异常"。

### Added
- **`rp_ref.py`（第 21 个模块）**：`TOKENIZER_REF` 按型号存
  （tokens/字符），`ref_for(model)` 按名称匹配，`deviation()` 算相对偏差。
- **跨三站标定数据**（站点A / 站点B / 站点C，2026-11）：

  | 型号 | 英文 tokens/字符 | 中文 | 有效站点 | 跨站极差 |
  |---|---|---|---|---|
  | claude-opus-4-7 | 0.2125 | 1.2357 | 2 | **0.000** |
  | claude-opus-4-8 | 0.2125 | 1.2357 | 3 | **0.000** |
  | claude-sonnet-4-6 | 0.1658 | 1.2357 | 2 | **0.000** |
  | claude-haiku-4-5 | 0.1658 | 1.2357 | 1 | — |

  同一型号在互相独立的站上斜率一致到小数点后四位 —— 这是"分词由模型决定、
  与中转站无关"的直接证据。

### Fixed
- **`TOKENIZER_BILLING_ANOMALY` 误报 `claude-opus-4-7`**：早期用一个
  "Anthropic 参考值（相对 o200k 的 1.059）"套所有型号，而 opus-4-7 的
  真实分词是 0.2125 tokens/字符（比 4-6 费 token 得多），于是被误判成计费异常。
  现在：**有标定值的型号直接比 tokens/字符**（容差 12%），没有的才回落到通用家族判定。

### Tests
- 332 → 336：`ref_for` 查找、`deviation`、与标定一致 → MATCH、
  偏离标定 → BILLING_ANOMALY。

## [1.49.0] — 2026-11-21

真实三站流程测试驱动的两处改进。

### Fixed
- **关键检查排在最后，预算先被通用检查吃光**：`--full` 跑 站点A 时，
  泄漏扫描（12 次采样）把 40 次预算耗完，官���基线/分词器家族/官方计数
  全部没跑。现在把决定性检查前置：
  `计量 → 分词器家族 → 官方计数 → 官方基线 → 泄漏/特性/流式/形态 …`
- **thinking 回传被拒（三种签名全 400）只打 `?` 未知**：站点A 出现过
  原始/篡改/随机签名全部 400 的情况，之前 verdict 是 `? 原始=400 …`，
  没有任何 finding。新增 `THINKING_REJECTED`（warn）：
  该站拒收 thinking 块，多轮推理与工具调用会降级。

### Known issue（本轮首次发现，待修）
- **`TOKENIZER_BILLING_ANOMALY` 对新一代 Claude 可能误报**：
  `claude-opus-4-7` 在两个互相独立的站（站点B 与 站点C）上
  斜率都是 **en=1.356 / zh=1.573**，而我们的"Anthropic 参考值"是用
  4-6 / 4-5 标定的 1.059。两家一致说明 1.356 可能就是 opus-4-7 的真实分词,
  即**模型的参考值需要按型号分别标定**，不能一个 1.059 通吃。

## [1.48.0] — 2026-11-21

修掉"降级一刀切"：家族不符时允许升 bad。

### Changed
- **s17 的分级改成三档**：
  - s18 给了 `TOKENIZER_FAMILY_MISMATCH`（家族不符）→ **bad**。
    "家族不符"比"计费口径不同"强得多，两者叠加是双重证据，
    再降级会放过"既换模型又自研计费"的站；
  - 只有 `TOKENIZER_BILLING_ANOMALY`（自研分词器/计费放大）→ warn
    `OFFICIAL_TOKENIZER_ANOMALY`，与 s18 口径一致；
  - 两者都没有 → bad `OFFICIAL_TOKENIZER_MISMATCH`。
- **判据表支持"例外"**：`SUPPRESSES` 从三元组扩成四元组
  `(压制方, 被压制方, 理由, 例外)`。`TOKENIZER_BILLING_ANOMALY` 压制
  `OFFICIAL_TOKENIZER_MISMATCH` 的规则加了例外 `TOKENIZER_FAMILY_MISMATCH`——
  例外成立时允许两条同时出现，CI 不判为冲突。

### Added
- 测试 328 → 331：`test_suppression_exception`（例外生效）、
  `test_suppression_rules_are_tuples`（规则格式）、
  `test_family_mismatch_escalates_to_bad`（业务路径）。

## [1.47.0] — 2026-11-21

把"每条判据的评级依据 + 相互抑制关系"做成**单一事实来源**，并接 CI。

### Added
- **`rp_codes.py`（第 20 个模块）**：96 条 finding 代码的登记表，
  每条记录 `level` / `confidence` / `trigger`（触发条件原文）。
  另含两张关系表：
  - `EXCLUSIVE`：不该同时出现的判据对（如 `OFFICIAL_OVERHEAD` 与
    `OFFICIAL_TOKENIZER_MISMATCH`、`PEER_IDENTICAL_OUTPUT` 与 `PEER_OUTPUT_DIFFERS`）；
  - `SUPPRESSES`：前者出现时后者必须被压制
    （如 `TOKENIZER_BILLING_ANOMALY` 压制 `OFFICIAL_TOKENIZER_MISMATCH`）。
- **`tests/test_codes.py`（10 个测试）**：源码里出现的代码必须登记、
  level 必须与代码一致、置信度合法、互斥/抑制对都登记过理由、
  `violations()` 能识别冲突、每行都要有触发条件。
- **运行时兜底**：`score()` 会调 `rp_codes.violations()`，
  一旦真出现互斥判据，报告里加一条 `FINDING_CONFLICT`（info）。

### Fixed
- `scoring.md` 里两处自相矛盾：`OFFICIAL_MATCH` 还写"差 ≤8%"（实际是斜率 ±10%
  且截距 ≤20 token）；`TOKENIZER_FAMILY_MISMATCH` 一处写 bad 一处写 warn。
- `--compare` 的 `count_tokens` 对 GPT 站显示 `✗`（应显示 `—`，
  因为它是 N/A 而非缺失）。
- `--compare` 的流式判定过宽：`message_start` 里的 `"content":[]` 也算内容。
  现在只认 `content_block_delta` 且 delta 文本非空。
- SKILL 的 `focus` 说明漏了 `tier`；env 示例没列 OpenAI/Anthropic。

## [1.46.1] — 2026-11-21

统一"分词器不符"的口径，修掉自相矛盾。

### Fixed
- **P1 s17 的 bad 与 s18 的"不是换模型"打架**：风控较严的聚合站 这种自研分词器
  （斜率 1.417），一旦配上官方 key，s17 会判 `OFFICIAL_TOKENIZER_MISMATCH`（bad），
  而 s18 说"计费口径不同，不等于换模型"——同一份报告出现硬证据却自相矛盾。
  现在：
  - **s18 先跑**（顺序改了，s17 要读它的结论）；
  - s18 已判 `TOKENIZER_BILLING_ANOMALY` 时，s17 的斜率差降为
    `OFFICIAL_TOKENIZER_ANOMALY`（warn），并写明"不必然等于换模型"。
- **P2 `--compare` 的 Claude 流式仍打错端点**：流式块写了 `/v1/chat/completions`，
  绕过了 `_call()` 的家族判断。现在按家族选，并同时识别
  `text_delta` / `thinking_delta` / `content`；`data: [DONE]` 不算成功。
- **P2 `count_tokens` 仍扣综合分**：GPT 站天然没有这个能力，之前固定少 5 分。
  现在非 Claude 标 N/A，能力分按"适用项"归一化。
- **P2 MCP 的 `peer` 是死模式**：枚举里允许但 schema 没有 peer 参数，
  调用只会空跑。已从 MCP 枚举移除，明确 `peer` 仅 CLI 支持。

### Docs
- `scoring.md`：`TOKENIZER_FAMILY_MISMATCH` 改为 warn（与代码一致），
  补 `OFFICIAL_TOKENIZER_ANOMALY`。
- `SKILL.md`：旧的"差 >8% 记 OFFICIAL_MISMATCH"改成斜率/截距口径。
- MCP 的 `official` 说明补 `openai` / `anthropic`。

### Tests
- 318 个（新增 `OFFICIAL_TOKENIZER_ANOMALY` 用例，验证"已判计费异常时不得升 bad"）。

## [1.46.0] — 2026-11-21

修 Trae 指出的"会把结论带偏"的判定问题，核心是把**固定开销**和**分词器差异**分开。

### Fixed
- **P1 官方基线不再拿逐档比值判**。以前只要中转站加一个固定 system 前缀，
  比值就 >1.10，直接判 `OFFICIAL_MISMATCH`（bad）——这是误报。
  现在拟合 `tokens = a*chars + b` 后分别比较：
  - 斜率差 >10% → `OFFICIAL_TOKENIZER_MISMATCH`（bad，斜率只由分词器决定）；
  - 斜率一致但截距差 >20 token → `OFFICIAL_OVERHEAD`（warn，白付的前缀）；
  - 两者都一致 → `OFFICIAL_MATCH`。
- **P2 自研分词器/计费放大不再只给 info**：新增 `TOKENIZER_BILLING_ANOMALY`（warn）。
  斜率 ≥1.10 或 ≤0.95 时明确写出"比 o200k 多花 N% token，可能是自研分词器/计费放大，
  不等于换模型"。风控较严的聚合站 的 1.417 现在会告警。
- **P2 `--compare` 的三项测法**：
  - 流式改为真的解析 SSE 帧（至少 1 个 `data:`），不再"返回 200 就算流式"；
  - 工具调用按模型家族选端点，并用**强制** `tool_choice`（之前 `auto` 会假阴性）；
  - `count_tokens` 只对 Claude 测、且**不计入成功率**（GPT 站不该被扣分）。
  报告顶部加声明：「这是可用性/性能参考排名，不是掺水结论」。
- **P2 MCP/CLI 文档同步**：`focus` 枚举补 `tier` / `peer`；
  `--official` 说明补 `openai` / `anthropic`。
- **P3**：peer 回退只找同家族（不再拿 Claude 去比 GPT）；
  `模型分层画像` 只在 `--full` 或 `--focus tier` 跑（避免弱信号污染 quick）；
  `TOKENIZER_FAMILY_MISMATCH` 从 bad 降为 warn（它证明的是分词器家族不符，
  不必然等于换模型）。

### Added
- 测试 315 → 317（`OFFICIAL_OVERHEAD`、`TOKENIZER_BILLING_ANOMALY` 各一条）。

## [1.45.0] — 2026-11-21

新增**中转站横向对比模式**：谁便宜、谁稳、谁适合进项目。

### Added
- **`--compare`**：对 `--base` 与所有 `--peer` 跑同一组等价探针
  （模型目录、极短请求、中等请求、流式、工具调用、count_tokens），
  输出排名表：**综合分 / 成功率 / p50 延迟 / 固定开销 / 流式 / 工具 / count_tokens**。
  - `--label` 给本站命名（否则用 `target`，因为域名会被脱敏成 `<REDACTED>`）；
  - `--peer name=url#model` 可给每个站指定不同的模型名（各站命名常不一致）；
  - 若 `/v1/models` 带 pricing 就给出输入/输出单价，全 0 视为未提供。
  - 综合分 = 可用性 45 + 延迟 25 + 固定开销 15 + 能力 15。
- 新模块 `rp_compare.py`（19 个）：`probe_site` / `score_of` / `render` / `run_compare`。

### Verified（真实对比，两两进行——三家没有共同模型）
**站点B vs 站点A（gpt-6-sol）**

| 站点 | 综合分 | 成功率 | p50 | 固定开销 | 流式 | 工具 | count_tokens |
|---|---|---|---|---|---|---|---|
| 站点B | 83.2 | 83% | 3.26s | 7 tok | ✓ | ✗ | ✓ |
| 站点A | 83.0 | 83% | 3.41s | 7 tok | ✓ | ✓ | ✗ |

**站点B vs 站点C（claude-opus-4-7）**

| 站点 | 综合分 | 成功率 | p50 | 固定开销 | 流式 | 工具 | count_tokens |
|---|---|---|---|---|---|---|---|
| 站点C | 95.1 | 100% | 3.86s | 13 tok | ✓ | ✓ | ✓ |
| 站点B | 87.0 | 83% | 4.17s | 13 tok | ✓ | ✓ | ✓ |

## [1.44.0] — 2026-11-21

补上图里的两个盲区：**同族降级画像**与**跨站输出比对**。

### Added
- **`s19_tier_profile` / `--focus tier`（默认取 3 个型号）**：
  同一站的不同档次（如 opus/sonnet/haiku）跑同一个受控 prompt，
  比较输出字数、输出 token、延迟与文本相似度。
  三个档次表现几乎一致（相似度 ≥0.95 且长度比 ≤1.15）→
  `MODEL_TIER_COLLAPSE`（warn）；否则 `MODEL_TIER_DISTINCT`（info）。
  **只能给 warn，不能给 bad**——延迟/长度是弱信号，不能当证据。
- **`s20_peer_compare` / `--focus peer --peer NAME=URL`**：
  同一 prompt 打到多个站，比较归一化文本相似度。
  与某个站逐字相同（≥0.98）→ `PEER_IDENTICAL_OUTPUT`（warn），
  说明可能是同一家转卖或共享缓存；否则 `PEER_OUTPUT_DIFFERS`（info）。
  key 从 `PEER_<NAME>` 环境变量读，不落盘。
- 报告新增两张表，CLI JSON / MCP `structuredContent` 都带
  `tier_profile` / `peer_compare`。

### Fixed
- **跨站比对的 prompt 选错了**：第一版用"请原样输出这句话"，
  任何模型都会照抄，相似度必然 1.0 —— 这是设计缺陷，不是发现。
  改成开放式问题（"为什么冬天白天更短"），独立上游的措辞本该不同。
- **对比站模型名不一致导致 404**：现在按"同族关键字"回退，
  并在 400/503 时也尝试回退；Claude 走 `/v1/messages`。

### Note（真实站点）
本轮跨站比对**没跑成**：站点A 返回 503、站点C 返回 502，
两家当时都不稳定。功能本身有 5 个单测覆盖，等站点稳定可复跑。

## [1.43.0] — 2026-11-21

把"分词器排除法"写进文档，并明确它的边界。

### Docs
- **README 的能力边界表更新**：原来写"是不是换了模型"只能"强烈怀疑、无法证明"，
  现在改成——**能排除"换成分词器不同的模型"，不能证明具体版本**。
  表格里给出了判定方法和不可为的部分。
- **`references/scoring.md` 新增附录**：
  - 为什么 `tokens = a*chars + b` 能把"分词器"和"固定开销"分开；
  - 实测参考值（OpenAI 1.000 / Anthropic 1.059/1.573）；
  - 三站交叉验证的完整表格；
  - 判定阈值与**边界**：不能证版本、不能区分"两个站转卖同一上游"、
    站方自研分词器会落到 UNKNOWN（风控较严的聚合站 1.417 就是这种情况）。

### 自查（本轮无代码缺陷）
- 18 个阶段**全部**有 plan 闸门；
- MCP schema 覆盖全部 7 个参数，`structuredContent` 覆盖全部关键字段；
- 无死函数（`tokenizer_name` 被测试使用，属公开 API）。

## [1.42.0] — 2026-11-21

多站交叉验证跑通，并修掉一个会误判老款 GPT 的编码器问题。

### Fixed
- **分词器家族固定用 o200k**：`gpt-4` / `gpt-3.5` / `gpt-4-turbo` 用的是
  `cl100k_base`，拿 o200k 去比会凭空产生 ~10% 偏移，进而误报
  `TOKENIZER_FAMILY_MISMATCH`。新增 `encoder_for(model)` 按模型代次挑选。

### Verified（三站交叉，Claude 全部一致）
| 站点 | 模型 | 斜率 en | 斜率 zh | `count_tokens` |
|---|---|---|---|---|
| 站点A | `claude-opus-4-6` | **1.059** | **1.573** | 404 不支持 |
| 站点C | `claude-opus-4-6` | **1.059** | 中文取样失败 | 139 → 139（1.000×） |
| 站点B | `claude-haiku-4-5` | **1.059** | **1.573** | 134 → 139（1.037×） |

三个互不相关的中转站，同一个分词器特征精确到小数点后三位。
作为对照：站点A 的 `gpt-6-sol` 斜率是 **1.000/1.000**（OpenAI o200k 同族）。

**结论：三家都不存在"换成分词器不同的模型"的证据；Claude 侧的分词行为就是 Anthropic。**

### Note
风控较严的聚合站 用历史数据反推（400→96、1599→361 token）：斜率 **1.417**，
既不是 OpenAI（1.000）也不是 Anthropic（1.059）。可能是它用自家分词器计费
（会多算约 40% token），但因为 key 一直 401，无法复测确认。

## [1.41.0] — 2026-11-21

真实站点（站点C）暴露的两个判定缺陷。

### Fixed
- **拿到了证据却被判成"样本不足"**：`usable` 只在计量阶段累加，
  站点C 的计量第一档返回 200 无 usage，导致 `usable=0`，
  结论直接 ⚫ —— 而 actually 官方计数对账（139→139，1.0×）和
  分词器斜率（1.059）都已经拿到了。
  现在 `evidence_ok` 由「官方计数对账」「分词器家族」置位，
  两个 ⚫ 闸门都会让它放行。
- **分词器家族在中文档缺失时判 UNKNOWN**：站点C 的中文采样失败，
  `slope_zh=None`，于是一个很明确的 en=1.059 被判成"无法归类"。
  现在中文缺失时用英文单独判：`en > 1.02` 即视为 Anthropic 特征
  （中文缺失会加注说明）。

### Verified（站点C.cc，Claude Max 外接分组）
| 项 | 结果 |
|---|---|
| `/v1/messages/count_tokens` | **存在**，800 字符：官方 139 → 上报 139（1.0×） |
| 分词器斜率 en | **1.059**（与 站点A 的 1.059 完全一致） |
| 站点稳定性 | 差：第二轮 9 个请求里 5 个网络失败 |

两次独立中转站的 Claude 斜率都落在 1.059，**交叉验证支持"这是 Anthropic 分词器"**。

## [1.40.0] — 2026-11-21

新增**分词器家族判定**：用本地 tiktoken 做官方基线，不需要任何 API key 就能做排除法。

### Added
- **`s18_tokenizer_family`（`--quick`/`--full`/`--focus meter` 都会跑）**：
  同一段中英文本，比较中转站上报 token 与本地 `tiktoken o200k` 的读数，
  用两档拟合斜率：
  - `斜率 ≈ 1.00` → 与 OpenAI 同族；
  - `斜率先 1.05、中文 1.5+` → Anthropic 那类（中文更费 token）；
  - **声称 Claude 却呈 OpenAI 斜率 → `TOKENIZER_FAMILY_MISMATCH`（bad）**，
    这才是"换成 GPT 系"的硬证据，反之亦然。
- 报告新增"分词器家族"表（四档：官方 / 上报 / 差值），CLI JSON 与 MCP
  `structuredContent.tokenizer_family` 都带出来。

### Verified（站点A 真实站点，两个独立 key）
| 模型 | 斜率 en | 斜率 zh | 判定 |
|---|---|---|---|
| `gpt-6-sol` | **1.000** | **1.000** | 与 OpenAI o200k 同族（上报 = 官方 +6 固定 token） |
| `claude-opus-4-6` | 1.059 | **1.573** | 非 OpenAI 分词器，符合 Anthropic 特征 |

四档差值：GPT 全部 `+6`（固定对话开销，斜率不变）；
Claude 中文多花 57% token —— 排除法**支持"没有换模型"**。

## [1.39.0] — 2026-11-21

补上 Trae 指出的官方基线缺口：**加入 OpenAI / Anthropic**，并把比对从
"字符比"改成"逐档比 token 数"。

### Added
- **`openai` / `anthropic` 两个 provider**。Anthropic 不是 OpenAI 兼容协议，
  单独走 `/v1/messages` + `x-api-key` + `anthropic-version`。
  这样"声称 GPT/Claude"的站终于有了可闭环的官方基线。
- **provider 可用环境变量覆盖**：`OFFICIAL_<NAME>_BASE` / `OFFICIAL_<NAME>_MODEL`，
  模型改名或要用 Azure/Bedrock 时不用改代码。
- **中英各两档取样**（400/1600 英文，140/280 中文），并做最小二乘拟合
  `tokens = a*chars + b`，把"分词器斜率"和"固定前缀开销"分开。
- 声称厂商有 key 时改为**逐档比较 token 数**（偏差 >10% 记 `OFFICIAL_MISMATCH`，
  中英都偏升为 bad），不再用字符/token 比值近似。

### Fixed
- **`relay_ratio` 算错**：把 token 平均值当成了字符/token 比，
  实测输出 `164.0 字符/token`（真实值 5.96）。已修。
- **MCP `structuredContent` / `outputSchema` 缺 `official_baseline`**：
  文本报告有、机器字段没有，和 v1.35 的 `official_count` 同类缺口。已补。
- **SKILL 示例用了 `--focus meter`**，而 focus/low_quota 会跳过官方基线。
  示例改为 `--quick`，并写明这一点。
- **测试子进程超时 60s 太紧**（慢机器 import 就要 30s+），改成 180s。
- `scoring.md` 的 `OFFICIAL_MISMATCH` 描述与代码不一致，已按实际逻辑改写。

### Verified（真实调用，站点A gpt-6-sol）
```
DeepSeek    en=[5.88, 6.25]  zh=[1.87, 1.94]
智谱 GLM     en=[5.80, 6.23]  zh=[1.73, 1.73]
中转站       5.96 字符/token；最接近 DeepSeek（差 1%）
```
仍是 🟢 0 分：没有 OpenAI 官方 key，排名不是结论。

## [1.38.2] — 2026-11-21

自查发现的三处问题：MCP 少一个参数、一处死代码、一处删错又补回。

### Fixed
- **MCP schema 没有 `official`**：v1.38 给 CLI 加了官方基线，但 MCP 的
  `check_relay` 参数表里没有它，客户端根本传不进来。已补上，
  并加测试 `test_mcp_schema_has_official`。
- **`rp_official.fingerprint()` 是死代码**：改用 `fingerprint_pair()`
  （中英双语）后旧的单语版本没人调用，删掉。
- **删死代码时误删了 `claim_of()`**：它定义在 `fingerprint()` 之后、
  `fingerprint_pair()` 之前，切片范围把它们一起切了。
  测试立刻报 `module 'rp_official' has no attribute 'claim_of'`，已恢复。
  —— 这是第 8 次"按行切片/替换"造成的事故，好在测试每次都拦住了。
- 清掉三个确实没用的 import（`rp_probe_official.SAFE_PREFIX`、
  `rp_mcp_report.json`、`rp_mcp_tools.rp`）。

### Note
`rp_core.py` 里那些"看起来没用"的 import（argparse/concurrent/difflib/ssl…）
**故意保留**：v1.26 删过一次 `os`，导致 114 个测试同时崩，因为下游模块靠
`from rp_core import *` 拿到它们。冗余 import 无害，误删致命。

## [1.38.1] — 2026-11-21

官方基线做成中英双语，并如实标出"指纹不足以定性"。

### Changed
- 指纹取样从英文单档改为**英文 800 字符 + 中文 280 字符**两档。
- 报告表格增加中文列。
- **中英文指向不同厂商时标 `OFFICIAL_INCONCLUSIVE`（info）**，不再硬给排名。
  实测 站点A `gpt-6-sol`：英文口径最近 `bigmodel`（差 1%），
  中文口径最近 `siliconflow`（1.35 完全一致）——两边互相矛盾，
  正说明这个指纹不能用来锁定身份。

### Fixed
- 通义百炼恢复可用（用户已解除 API-Key 限制），默认模型 `qwen-plus` 实测可用。
- Gemini 默认模型改为 `gemini-flash-lite-latest`（`gemini-3.8-flash` 当时 503 过载，
  `gemini-2.5-flash` 已对新用户下线）。

### Verified（真实调用，六家全通）
| 厂商 | 英文 字符/token | 中文 字符/token |
|---|---|---|
| DeepSeek | 5.88 | 2.00 |
| 通义千问 | 5.71 | 1.50 |
| SiliconFlow | 4.97 | 1.35 |
| 智谱 GLM | 5.84 | 1.78 |
| Moonshot | 3.69 | 1.27 |
| Gemini | 6.02 | 1.84 |
| **站点A gpt-6-sol** | **5.80** | **1.35** |

## [1.38.0] — 2026-11-21

修 Trae 报的三个集成 bug，并新增**国产官方基线比对**（`--official`）。

### Fixed
- **P1 `focus=signature` 在 "GPT 排第一" 时仍找不到 Claude**：家族过滤用的是
  已经截断过的 `models[:limit]`。现在保留完整目录 `_all_ids`，先筛选再截断。
  CLI 与 MCP 都改了。
- **P1 MCP `focus=meter` 把预算耗在前缀测试上**：`build_plan(focus="meter")`
  现在强制 `prefix=False`、`overhead=False`、`meter_sizes=2`；
  同时 `interrupted` 闸门改为要求 `usable == 0 and not tokenizer_ok`——
  拿到过数据只是后面被中断时，结论照常给。
- **P2 "200 但没有 thinking 块" 会崩**：`s5_signature` 不再存 `None`，
  渲染层也跳过非 dict；新增 `SIGNATURE_ABSENT`（info）。

### Added
- **`--official <providers>` 官方基线比对**（第 16、17 个模块
  `rp_official.py` / `rp_probe_official.py`）：
  - 支持 DeepSeek、通义百炼、Moonshot、SiliconFlow、智谱 GLM、Gemini；
  - key 只从环境变量 `OFFICIAL_<NAME>` 读，不落盘；
  - 用同一段文本比较 **字符/token 指纹**；
  - 声称厂商有官方 key 时是真对账（`OFFICIAL_MATCH` / `OFFICIAL_MISMATCH`）；
    没有对应 key 时只列排名（`OFFICIAL_NEAREST` + `OFFICIAL_CLOSE_TO_OTHER`，都是 info，
    **不报疑点**——字符/token 撞车在英文随机词上很容易发生）。
  - 报告新增对照表，CLI JSON / MCP structuredContent 都带 `official_baseline`。

### Verified（真实调用）
站点A `gpt-6-sol` vs 四家国产官方：

| 厂商 | 字符/token |
|---|---|
| DeepSeek | 5.89 |
| 智谱 GLM | 5.84 |
| SiliconFlow | 4.89 |
| Moonshot | 3.66 |
| **中转站** | **5.79** |

排名第一是智谱（差 1%），但**没有 OpenAI 官方基线，这只是排名，不是结论**。
所以结论仍是 🟢 0 分 + 一条 info。

## [1.37.2] — 2026-11-21

站点A 实测暴露的两个编排 bug。

### Fixed
- **`--focus signature` 误报"目录里没有 Claude 模型"**：家族过滤被放在了
  `p.models` 还没解析之前，空列表当然匹配不到。移到模型确定之后。
  实测 站点A 目录里有 13 个 Claude 模型，却报了"没有"。
- **`--focus signature` 仍在跑输出侧约束**：`s15_output` 漏了 `_gated()`，
  一个阶段白花 3-4 个请求。已补上（全部 17 个阶段现在都有闸门）。

### Verified（站点A.ai，两个独立 key）
| 目标 | 检查 | 结果 |
|---|---|---|
| `claude-opus-4-6` | 计量 | 400→75、1599→272、6400→1064（放大 14.2×）✓ |
| `claude-opus-4-6` | thinking 签名 | 444B，原始/篡改/随机**全部 200** → `SIG_NOT_VALIDATED` |
| `claude-opus-4-6` | 提示缓存 | `created=0 read=0`，两次输入都是 1030 → 未启用缓存 |
| `claude-opus-4-6` | 官方计数 | `/v1/messages/count_tokens` 返回 **404** → `COUNT_TOKENS_UNSUPPORTED` |
| `claude-opus-4-6` | 输出约束 | cap 2/8/32 全部守约 ✓ |
| `gpt-6-sol` | 计量 | 400→72、1599→259、6400→1021（放大 14.2×）✓ |

「官方计数对账」这条新功能**第一次在真实站点跑通**——虽然结果是"该站没实现"，
但路径本身验证了：能正确发请求、识别 404、记 info 而不是静默跳过。

## [1.37.1] — 2026-11-21

补一条诊断：200 但没有 usage 时，把响应体开头带进报告。

### Fixed
- `s3_meter` 遇到 "HTTP 200 但解析不到 usage" 时只写 `计量不可读（HTTP 200）`，
  完全看不出站点到底回了什么。现在会把响应体前 120 个字符塞进 hint，
  例如 `HTTP 200 但无 usage：{"type":"error",...}`。
  实测 风控较严的聚合站 就是这个形态：**第一个推理请求 200 却没有 usage，紧接着 401**。

### Note（两个 风控较严的聚合站 key 的一致表现）
| 步骤 | 结果 |
|---|---|
| `/v1/models` | 200，671 个模型 |
| 第 1 个推理请求 | 200，但无 usage |
| 第 3-10 个请求 | 401 `this key is not enabled` |
| 后续 | 熔断，报告 ⚫ |

两个 key 都是"目录可读、推理不可读"，且都在约 7-10 个请求后彻底失效。
这不是频率限流（5 rpm / 2.5 秒 / 单线程同样如此），更像**账户级配额或模型分组未开通**。

## [1.37.0] — 2026-11-21

真实站点暴露的两处"信息被吞"和一处闸门漏洞。

### Fixed
- **HTTP 200 里包着 error 时，报告只说"计量不可读（HTTP 200）"**。
  实测 风控较严的聚合站 两个 key：模型列表 200，但第一个推理请求返回 200 却没有 usage。
  上层只能记一条含糊的 `METER_UNREADABLE`，用户看不出"是不是模型没开通"。
  现在会解析响应体里的 `error`，报 `RELAY_ERROR_200`（warn，置信度中）并带出原文，
  同一模型只报一次。
- **鉴权已失败时仍在消耗请求预算**：`_open` 先自增再判断 `auth_failed`，
  熔断后的 401 短路照样扣预算，导致 `--max-requests 10` 在 5 秒内就被"用完"，
  后面的阶段根本没机会跑。现在短路不计数。
- **文档闸门的正则不支持数字**：`[A-Z_]+` 匹配不到 `RELAY_ERROR_200`，
  于是新代码被判成"文档里有、源码里没有"。已改为 `[A-Z0-9_]+`。

### Note
风控较严的聚合站 换用新 key 后行为与旧 key 完全一致：目录 200（671 个模型），
第一个 `/v1/messages` 请求返回 200 但无 usage，随后 401。
两次都是约 10 个请求后失效——**这是账户级配额，不是频率问题**。

## [1.36.1] — 2026-11-21

按真实额度再压缩聚焦模式的请求数。

### Changed
- **`--focus meter` 不再探协议端点**（省 1 次）：计量失败本身就会暴露站点问题，
  省下的请求留给「官方计数对账」——那才是这个模式的价值。
- **`--focus meter` 的官方计数只跑 1 档**（省 2 次）。
- **`--focus meter` 跳过固定开销探测**（`plan["overhead"]=False`）。
- 实测（mock，含 thinking 模型的 max_tokens 自适应重试）：
  `focus=meter` 约 12 次、`focus=signature` 约 10 次、`low_quota` 8 次。

### Note（真实站点实测）
风控较严的聚合站 的 key 每次启用约 **7-10 个请求**：
- 这一轮我先用 2 个请求做"存活检查"，结果正式检测只跑到第 5 个就 401 了。
  **教训：额度紧张时不要先探活，直接跑目标检测。**
- 拿到计量读数 `[400→96, 1599→361]`（放大 3.76×），与前两次运行一致；
- `official_count` 因 401 未执行。

## [1.36.0] — 2026-11-20

根治 CLI/MCP 编排分叉：抽出共用的**阶段计划**（`rp_plan.py`）。

### Fixed
- **MCP 的 `low_quota` 名不副实**：CLI 是 9 个请求，MCP 是 **33 个**——
  它只设了 `limit=1`，既没设预算也没裁剪阶段。
  现在两边消费同一份 `build_plan()`，`low_quota` 实测 **8 个请求**。
- **`focus=signature` 会"什么都没测"却给 🟢**：默认模型列表第一个是 GPT 时，
  `s5_signature` 找不到 Claude 就静默 `return {}`，于是零检查 → 🟢。
  现在计划里带 `family="anthropic"`，编排层自动挑 Claude 模型；
  挑不到就 `focus_unmet=True`，结论强制 `⚫ 聚焦检查无法执行`。
- **`official_count` 在 focus/low_quota 里不执行**：`focus=meter` 现在保留
  「官方计数对账」（正是最精确的那半个），低配额下只跑 1 档省 2 个请求。
- **`official_count` 算出来了却不渲染**：CLI Markdown / MCP 文本 / CLI JSON
  三处都补上了，`structuredContent` 也早有。

### Changed
- 跳过逻辑从"编排层各写一套"改为**阶段自己 `_gated()`**：
  `s2/s3/s4/s5/s6/s7/s8/s9/s10/s11/s12/s16/pricing` 入口统一检查计划。
  以后加新入口不需要再抄一遍跳过表。
- 前缀测试、计量档数、官方计数档数都从 plan 读，不再看 `low_quota` 属性。
- `count_tokens` 的可信度写清楚了：读数由**站方端点**返回，
  只有纯透传才等于厂商原值（README 与 finding 都改了）。
- `SAFE_PREFIX` 重试时用「前缀后的完整文本」重新计数，避免比值虚高。
- 官方计数对账补 `_net_guard`，部分模型不支持时也会报 `COUNT_TOKENS_UNSUPPORTED`。

### Added
- `rp_plan.py`（15 个模块）：`build_plan(mode, focus, low_quota)` + `describe()`。
- 测试 271 → 280：计划 6 条、MCP 接线 3 条。

## [1.35.0] — 2026-11-20

补齐 MCP 侧缺口，并把 Claude 的计量对账从"标定带"升级为"官方读数"。

### Fixed
- **MCP 读不到 `focus` / `low_quota`**：schema 和 `run_check` 都没接，等于
  最省预算的两个模式在 MCP 里完全用不了（而日常用的正是 MCP）。
  现在 schema 补上两个参数，`run_check` 也按同一套语义收紧 `limit` 和预算，
  `stage()` 会按 focus 只放行对应阶段。
- **MCP 的 `--max-rpm` 仍可能两路并发**：CLI 早已强制 `jobs=1`，MCP 没有。
  现在 `max_rpm > 0` 时同样把 jobs 降到 1。
- **跳过逻辑只在编排层**：各阶段自己不拒绝，直接调用 `s3_meter()` 仍会跑。
  现在 `s3_meter` / `s4_leaks` / `s5_signature` 都自带 focus 守卫（防御第二层）。

### Added
- **Claude 官方计数对账 `s12_official`**：调用 `/v1/messages/count_tokens`
  拿厂商自己算的输入 token，与中转站上报值比较。
  连续两档 > 1.10× → `METER_OFFICIAL_MISMATCH`（bad，这是官方读数不是标定带）；
  端点不存在 → `COUNT_TOKENS_UNSUPPORTED`（info，不静默跳过）。
  这是 tiktoken 覆盖不到的那半边，CLI 与 MCP 都已接上，
  `structuredContent.official_count` 也带出来了。
- **README 新增「What it can and cannot prove」**：把三条能力边界写清楚——
  哪些能精确对账、哪些只能给标定带、哪些永远只是"强烈怀疑"，
  以及"要闭合它需要官方 key / 账单 / logprobs"。
- SKILL 补 `--focus` / `--low-quota` 的用法（含 MCP 同名参数）。
- 测试 262 → 271（focus 5 条、官方计数 4 条）。

## [1.34.0] — 2026-11-20

用官方文档坐实签名判据，把措辞从"推测"改成"可引用"。

### Changed
- **`SIG_NOT_VALIDATED` 的判定依据现在有出处**：
  - AWS Bedrock 文档：signature 字段就是"用来验证 thinking 块确实由 Claude 生成"
    （<https://docs.aws.amazon.com/bedrock/latest/userguide/claude-messages-thinking-encryption.html>）；
  - Claude 状态页事故：签名无效会直接报错，且 Anthropic 直连 / Bedrock / Vertex
    三家签名**不能混用**（<https://status.claude.com/incidents/5dvcj03m4d57>）。

  所以"篡改后仍是 200"可以确定地解读为：**thinking 块没有交给任何会校验的上游**，
  即中转站在转发前把它丢了。这解释了为什么 风控较严的聚合站（Bedrock 路由）和
  站点A 都出现同样的三种 200 —— 它们是丢了 thinking，不是"签名恰好不校验"。
- 结论文案随之改精确：
  - `✓ 真校验` → `✓ 真校验（thinking 被透传）`
  - `🔴 完全不校验（签名为装饰）` → `🔴 thinking 未透传（签名不校验）`
  - caveat 补一句「thinking 签名未被校验 = 你的 thinking 块根本没到上游」。
- `references/scoring.md` 新增附录，完整记录这条判据的依据与边界。

### Note
之前担心的"合法 Bedrock 转发会被冤枉"这个假阳性**基本排除**：
正规转发（不论哪家平台）都会校验签名，篡改必然 400。
只有丢弃 thinking 块的站才会三种全 200。

## [1.33.0] — 2026-11-20

真实站点（站点A）跑出来的两个问题：**假阴性结论**与**预算分配**。

### Fixed
- **"什么都没测出来"被判成 🟢**。实测 站点A GPT：预算在计量阶段耗尽，
  整阶段结果被丢弃，报告给出「🟢 未发现掺水迹象 风险分 0」——
  这是最危险的方向（假阴性），比误报更伤。
  现在 `Probe.interrupted` 会在 `run()`/`stage()` 捕获 `RelayDown` 时置位，
  `score()` 对"被打断 + 零发现"返回 `⚫ 检测被中断，未取得有效样本`。
  有硬证据时照常给 🔴。
- **`--focus meter` 会把 `full` 打开**，签名与缓存白跑掉 6 个请求；
  现在只有 `--focus signature` 才置 `full`。
- **`--focus meter` 没跳过特性矩阵**（又要 4-5 个请求）。focus 现在复用
  低配额的跳过列表，并把 s2 收敛到单端点。
- **`--focus meter` 的前缀测试要 6 个请求**，预算不够时跳过，
  返回结构与正常分支同构（避免 `KeyError: 'again'`）。

### Result（站点A.ai，两个独立 key）
| 目标 | 检查 | 结果 |
|---|---|---|
| `claude-opus-4-6` | thinking 签名 | 原始/篡改/随机**全部 200**（444B 签名）→ `SIG_NOT_VALIDATED` |
| `claude-opus-4-6` | 提示缓存 | `created=0 read=0`，两次都是 `input=1030` → 未启用缓存 → `CACHE_MISS` |
| `gpt-6-sol` | 计量放大 | 400 字符=72 token，1599 字符=259 token（放大 3.6×）→ 正常 |
| `gpt-6-sol` | `/v1/responses` 流 | 31 帧，id 前缀 `resp_061`，TTFT 45s → 可用 |

GPT 侧没有发现异常；Claude 侧的签名问题与 风控较严的聚合站 一致——
但两家都不是 Anthropic 直连（风控较严的聚合站 是 `msg_bdrk_` 走 Bedrock），
所以这条证据仍然只说明"转发不老实"，不直接证明换模型，报告会带 caveat。

## [1.32.0] — 2026-11-20

真实站点验证驱动：修掉一个**从 v1.22 起就存在的误报**，并给证据分级。

### Fixed
- **`CACHE_AND_METER_BROKEN` 误报正常响应**。Anthropic 的 `input_tokens`
  **不包含**缓存部分：把 system 写进提示缓存时，它只出现在
  `cache_creation_input_tokens` 里。
  实测 风控较严的聚合站：`input_tokens=10`、`cache_creation=1371` —— 6019 字符的 system
  **已经正确记账**，我们却因为只看 `input_tokens` 判成"计量造假"，直接给了 🔴。
  现在按 `input + cache_creation` 判断"有没有记账"，只有当两者都接近 0 才报坏。
  第二轮缓存没命中改报 `CACHE_MISS`（warn），并注明"可能是兼容层丢弃
  cache_control，不等于掺水"。

### Added
- **`--focus {signature,meter,leak}`**：只跑一组检查，把全部预算花在最值钱的那项上。
  `--focus signature` 约 6-8 个请求就能拿到 Claude 签名校验 + 提示缓存结果，
  适合每次启用只有十来个请求的试用 key。
- **证据分级说明（caveat）**：当硬证据全部属于"转发不老实"类
  （`SIG_NOT_VALIDATED` / `CACHE_AND_METER_BROKEN` / `CACHE_INCONSISTENT` /
  `CACHE_MISS`）时，报告会在硬证据表下方加一句：
  > 这些证据证明该站没有原样透传上游行为，**不直接证明**换成了更便宜的模型。

  有 `METER_FAKE` / `ALIASED_MODELS` 这类"指向换模型"的证据时不会加这句。

### Verified（风控较严的聚合站 / claude-sonnet-5，两次独立运行）
- 签名 466B，原始 / 篡改 / 随机签名**全部返回 200** —— 两次运行结果一致，
  说明这不是偶发，而是该站稳定的行为；
- `/v1/messages` 的 `id` 是 `msg_bdrk_...`，**上游走 AWS Bedrock**，
  兼容层很可能丢弃 thinking 块，所以"不校验签名"未必等于换模型——
  这正是要加 caveat 的原因；
- 每次启用约 10 个请求后 key 被停用，与频率无关（5 rpm / 2.5s / jobs=1 同样）。

## [1.31.0] — 2026-11-20

修 v1.30 预算控制引入的 6 个问题，其中一个是**会误判干净站点**的 P1。

### Fixed
- **P1 预算耗尽被当成"模型有问题"**。`_pmap` 的 `except Exception` 把
  `RelayDown`（预算刹车）降级成 `{"_error": ...}`，各阶段据此记
  `METER_UNREADABLE` / `LEAK_UNSAMPLED`（warn）——三条 warn 就够把
  干净站点判成 🟠 大概率掺水。
  这直接违背 v1.15 以来的原则：**失败不参与掺水判定**。
  现在 `_pmap` 对 `RelayDown` / `Cancelled` 直接上抛，由 `run()` 记进 skipped。
- **P3 预算差一**：`_open` 先自增再判断，`--max-requests 12` 实际只发 11 次。
  判断已移到自增之前，N 次预算真发 N 次。
- **P3 `ALIAS_UNAVAILABLE` 文案自相矛盾**：预算耗尽时输出
  "需要 ≥2 个模型，本次 3 个"。改成数"真正拿到样本的模型"：
  `本次 0/3 个`。
- **P3 低配额下 s2 单端点失败会误判整站不可用**：现在 chat 不通时会继续
  探 `/v1/messages`，只有全部不可用才 `RelayDown`。

### Changed
- **P2 `--max-rpm` 不再伪串行**：它只约束"开始时间"，管不住"同时在途"，
  实测 `--max-rpm 60 --jobs 2` 最大并发仍是 2。现在设了 `--max-rpm` 就
  强制 `jobs=1`，并在控制台提示。
- **P2 `--low-quota` 真正瘦身**：泄漏扫描 8→2、形态 4→2、同源检测直接跳过。
  实测（mock）低配额总请求 **7 次**（1 次模型目录 + 6 次探测），
  与帮助文案的"约 8 个请求"一致。
- 低配额模式下结论会带后缀「（低配额模式，样本有限）」，避免把
  "样本不足的 🟢" 当成"确认干净"。
- `--low-quota` 的帮助写明它会强制 `--limit 1 --deep-limit 1`。

### Added
- 5 个回归测试：`_pmap` 必须上抛 `RelayDown`、预算耗尽不产生
  `METER_UNREADABLE`/`LEAK_UNSAMPLED`、干净站点 + 小预算不能判掺水、
  N 次预算真发 N 次、`--max-rpm` 强制单线程。测试数 251 → 256。

## [1.30.0] — 2026-11-20

按真实站点限制重做预算控制：**请求预算 + 低配额模式**。

### Added
- **`--max-requests N`**：本次最多发多少请求，到点主动刹车并照常出报告
  （抛 `RelayDown`，走既有的"中断但保留结果"路径）。
  实测 风控较严的聚合站 这个 key 每次启用只能扛约 10 个请求，没有预算就会把额度打光、
  连一份部分报告都拿不到。
- **`--low-quota`**：把整场压进约 8 个请求，只跑信噪比最高的几项：
  - 协议探测只测原生端点（省 2 次）；
  - 计量只跑两档放大（省 1 次）；
  - 前缀测试跳过（省 3 次）；
  - 跳过特性矩阵/跨协议/工具/输出约束/绝对对账/缓存行为/知识边界。
  MCP 同名参数 `max_requests`。

### Fixed
- **低配额跳过时返回结构不完整**：`_prefix_one` 只返回 `chars/tokens`，
  调用方读 `pr["again"]` 直接 `KeyError`，被包装成"未预期异常"。
  现在跳过分支返回与正常分支同构的字典。
- 控制台在 unavailable 时仍打印具体风险分（报告里已经是 `—`）。

### Note
实测结论（风控较严的聚合站，v1.29/1.30 共 4 轮）：
- `/v1/models` 200，671 个模型；三个协议端点都可通；
- `gpt-6-sol` 计量 `[72, 259, 1021]`（400→1600→6400 字符），放大 14.2×，正常；
- `claude-sonnet-5` 计量 `[96, 361]`，放大 3.76×，正常；
- `claude-sonnet-5` 的 `/v1/messages` 返回 `id: msg_bdrk_...`，
  **上游走 AWS Bedrock**（不是 Anthropic 直连），这本身不是掺水，但说明路由是二手；
- 每次启用约 10 个请求后 key 被停用（`401 this key is not enabled`），
  与请求频率无关（5 rpm、2.5s 间隔、jobs=1 同样如此）。
  **这是 key 的配额，不是限流问题**，需要更多额度或多次启用。

## [1.29.0] — 2026-11-20

**频率风控保护**：新增 `--max-rpm` 严格节流，被限流时自动降速。

### Added
- **`--max-rpm N`（默认 0=不限）**：设了它就进入**严格节流模式**——
  所有请求串行排队，先满足全局间隔，再满足"最近 60 秒内不超过 N 次"。
  对频率风控严格的站（风控较严的聚合站 这类），并发是封号的主因，宁慢勿封。
  MCP 的 `check_relay` 也加了同名参数。
- **429 自动降速**：以前只记一次 `rate_limited`，现在会把全局间隔翻倍
  （上限 5 秒），后续请求自动变慢，不再"撞一次算一次"。
- **线程安全**：`_throttle` 在严格模式下加锁。原来多线程并发时
  `_last_call` 存在竞态，`jobs>1` 会真的突发；现在不会。
- `tests/test_probe.py::TestRateGovernor`（5 个测试）：配额窗口、不限速时不等待、
  429 降速数学、多线程下不突发、CLI 参数存在。

### Fixed
- **CLI `--json` 的 score 语义与 MCP 不一致**：unavailable 时 CLI 仍输出
  `score: 4`（一个没有任何意义的数字），MCP 已经是 `null`。
  现在两条路径共用 `_json_body()`：`score: null` + `score_valid: false`，
  同时保留各阶段明细（assessment/pricing/signature/features/... 不退化）。
- 顺带修复：`--json` 成功分支与失败分支原本输出**两种不同结构**
  （一个全量 result、一个精简 body），现在统一。

### Note
实测 风控较严的聚合站：`/v1/models` 返回 200（671 个模型），但
`/v1/chat/completions` 与 `/v1/messages` 一律
`401 this key is not enabled` —— 是**账户权限被关**，不是限流。
工具行为正确：2 个请求后熔断、写报告、`⚫ 鉴权失败`、exit 0。

## [1.28.1] — 2026-11-19

修文档数字过期，并把三类"闸门本身的漏洞"补上。

### Fixed
- **文档里的模块数过期**：拆分后实际 14 个，INSTALL 四处仍写「12 个模块」、
  README 写「11 sibling modules」、Layout 清单缺两个 MCP 模块和两个测试文件。
  全部对齐（README 也改成「14 `.py` files」，避免"13 个兄弟模块"与总数混淆）。

### Added
- **`test_module_count_claims_match_reality`**：文档里任何「N 个模块 / N .py files」
  的说法都必须等于 `scripts/` 的实际数量。这条立刻抓到我自己写的「13 sibling」。
- **`test_every_script_is_listed_in_docs`**：`scripts/*.py` 里每个文件名都必须
  出现在 README/SKILL/INSTALL 的清单里——防"新增模块但清单没跟上"。
- **`tests/test_mcp_report.py`（10 个测试）**：直接调 `summarize()`，逐段断言
  签名 / 缓存 / 上游字段 / 特性 / 形态 / 同源 / 知识边界七个标题都出现，
  外加英文模式、空结果、unavailable 显示 `—`。
  v1.23 出过"算出来了但报告没渲染"，之前只有 MCP e2e 间接覆盖。

### Changed
- **`TestFindingCoverage` 改用 AST 提取**，不再用正则。`self.add(` 的参数一旦换行
  书写，正则就抓不到，代码会悄悄逃过覆盖检查。AST 版本对写法不敏感。

## [1.28.0] — 2026-11-19

补上最后一个没有闸门的区域（Markdown 结构），并把 `mcp_server.py` 也拆了。

### Added
- **`tests/test_docs_format.py`（5 个测试）**—— Markdown 结构闸门：
  - 代码围栏必须成对（防未闭合）；
  - **代码块里不能出现 `>` 引用行**（v1.27.0 的事故：部署警告被插进代码块）；
  - shell 块里不能出现 `python > **...` 这类被截断的命令；
  - 文件清单里一行不能有两个 `#`（两条注释被挤成一行）；
  - 「整目录部署」的警告必须存在且在代码块**外面**。
  实测有效：把警告塞回 SKILL 代码块，测试立刻报 `SKILL.md:137（块起始 135）`。
- **`tests/.../test_script_points_to_server_entry`** —— 守住"生成的客户端配置
  必须指向 `mcp_server.py`"。

### Changed
- **`mcp_server.py` 956 行 → 561 行**，拆出两个模块：
  - `rp_mcp_tools.py`（214 行）—— `TOOLS` / `INSTRUCTIONS` / `print_config` / `_cmd` / `_script`；
  - `rp_mcp_report.py`（209 行）—— `summarize`（MCP 返回的文本报告）。

### Fixed
- **拆模块后 `_script()` 指向了错误文件**：`__file__` 变成 `rp_mcp_tools.py`，
  `--print-config` 会把用户的客户端配到"工具定义模块"上，启动必然失败。
  实测 `--selftest` 与 `--print-config` 当场暴露，已改为
  `Path(__file__).with_name("mcp_server.py")`，并加了测试。
- `rp_mcp_tools.py` 缺 `from pathlib import Path`。

## [1.27.1] — 2026-11-19

修 v1.27.0 里"文档改坏"和"schema 不一致"两类问题。

### Fixed
- **部署警告被插进了代码块内部**，把 README 的 Quick start 和 SKILL 的文件清单
  改坏了：`python > **Deploy the whole ...` 这种行直接不可执行，
  照抄的用户会失败。现在警告一律放在代码块**外面**。
- **`outputSchema` 与实际返回不一致**：
  - `score` 声明为 `integer`，但 unavailable 时会返回 `null` → 改成
    `["integer", "null"]`；
  - 新增 `score_valid`，让消费方能判断分数是否有效；
  - 声明字段从 5 个补到 25 个（`skipped`/`signature`/`claude_cache`/`leaks`/
    `features`/`shape`/`alias`/`cutoff`/`assessment`/`pricing` 等）。
    严格校验 outputSchema 的客户端之前可能把这次调用判成结构错误。
- **INSTALL.md 三处自相矛盾**：「整个技能就是三个文件」/「拷这一个文件过去就够了」/
  「只传 relay_probe.py 一个文件也能完整工作」——拆分后全错。
  统一成「必须整目录复制 12 个模块」，目录树同步更新。

### Added
- **`TestFindingCoverage`**：把 74/74 的 finding 代码覆盖率固化成 CI 检查——
  扫描 `scripts/*.py` 里所有 `self.add` 的代码，断言它们在 `tests/*.py` 里都出现过。
  以后新增判据忘了写测试，构建会红。
- `test_shape_result_always_has_reused` 从"数源码里 `"reused"` 出现几次"改成
  **行为断言**：分别构造复用分支与现场采样分支，直接断言返回值里有 `reused`；
  另加一条渲染断言，报告里不能出现 `| None |`。

## [1.27.0] — 2026-11-19

**把冷路径填满**：新增 `tests/test_cold_paths.py`，finding 代码覆盖率 42/74 → **74/74**。

### Added
- `tests/_fakes.py` —— 共享的测试替身（FakeHttp / FakeAdapter / 响应构造器），
  不依赖 `test_probe.py`，避免两个测试文件互相 import。
- `tests/test_cold_paths.py`（33 个测试），专门触发那些"真实站点很少出现、
  所以从来没被跑到过"的判据：

  | 分组 | 覆盖的代码 |
  |---|---|
  | 计量 | `METER_SLOW_GROWTH`、`METER_SIZE_ANOMALY`、`METER_UNSTABLE`、`METER_NONMONOTONIC`、`METER_NONMONOTONIC_FLAKY`、`METER_PREFIX_INCONCLUSIVE`、`METER_LOCAL_RECOUNT`、`TOKEN_OVERHEAD`、`METER_NOISY` |
  | 泄漏/形态 | `MULTI_VENDOR`、`SHAPE_SPLIT`、`USAGE_SHAPE_SPLIT`、`NO_N` |
  | 流式 | `ID_SWITCH`、`STREAM_LEAK`、`STREAM_FAILED`、`SSE_SHAPE`、`RESPONSES_STREAM_NO_DELTA`、`RESPONSES_STREAM_FAILED` |
  | 签名 | `SIGNATURE_VENDOR_OK`、`SIGNATURE_UNRECOGNIZED`、`THINKING_EMPTY` |
  | 输出/缓存 | `OUTPUT_HONEST`、`OUTPUT_INFLATED`、`OUTPUT_UNVERIFIABLE`、`CACHE_INCONSISTENT`、`CACHE_BILLING` |
  | 评分/其他 | `SITE_INCONSISTENT`、`PRICING_LISTED`、`CUTOFF_SPREAD`、`ALIAS_UNAVAILABLE`、`TOKENIZER_UNAVAILABLE`、`TOOL_SCHEMA_DRIFT` |

- 测试数 187 → **220**。

### Fixed
- 写测试时又发现两处"我以为在 A 阶段、其实在 B 阶段"：
  `CACHE_INCONSISTENT` 在 `s16_cache` 而不是 `s6_cache`；
  `s3_meter` 的返回值是 `{model: [rows]}` 而不是 `{model: {prefix: ...}}`。
  都按实际实现改正了测试。

## [1.26.2] — 2026-11-19

修掉拆分后残留的 4 个细节问题，并把「模块卫生」固化成测试。

### Fixed
- **CLI 形态稳定性表的 `reused` 显示 None**（上一轮只修了 MCP 和复用分支）。
  `s9_shape` 的现场采样分支根本没有 `reused` 键，渲染层也没给默认值。
  现在两条分支都写 `reused`，渲染用 `v.get('reused', 0)`。
- **`rp_probe_leak.py` 字典重复键**：`{"...": ..., "reused": 0, ..., "reused": len(reused)}`。
  后者静默覆盖前者，功能没坏但属于隐患。
- **`structuredContent.score` 在 unavailable 时仍是数字**：文本已显示 `—`，
  机器侧仍可能被误读成"有 N 分问题"。现在 unavailable 且无硬证据时 `score = null`，
  并新增 `score_valid: false`。

### Added
- **`TestModuleHygiene`（3 个测试）**，把上一轮的人工验证固化：
  - 全项目 AST 扫描，禁止字典重复键；
  - 12 个模块逐个 `subprocess` 单独 import（检查是否又依赖 `import *` 的副作用）；
  - `s9_shape` 两条分支都写 `reused` + 渲染有默认值。
  测试数 184 → 187。

### Docs
- **部署必须整目录复制**写进 SKILL.md / README / INSTALL：
  `relay_probe.py` 已是门面，只拷它会 `ModuleNotFoundError: rp_core`。
- SKILL.md 补上 `interval` / `jobs` 参数说明与 `tests/test_mcp_e2e.py`。

## [1.26.1] — 2026-11-19

拆分后的收尾：把隐式依赖显式化。

### Fixed
- **mixins 依赖 `from rp_core import *` 泄漏 stdlib 模块**。例如
  `rp_probe_base.py` 用了 `os.environ` 却没有 `import os` —— 它能跑，
  只是因为 `rp_core` 里的 `import os` 被 `*` 一起导出了。
  这类隐式依赖极其脆弱：清理 `rp_core` 的导入时整个包就崩了
  （实测 114 个测试报 `NameError: name 'os' is not defined`）。
  现在用 AST 分析"实际用到但没显式导入"的 stdlib，只补不删：
  `relay_probe`（re/time）、`rp_probe_base`（os/threading）、
  `rp_probe_alias`（difflib）、`rp_probe_leak`（hashlib/struct）。
- 验证方式：12 个模块逐个单独 `import`，全部通过。

### Note
- 本轮试过"自动清理未使用的 import"，但启发式判断把 `os` 误删导致全局崩溃，
  已从 v1.26.0 包完整还原脚本并改为**只增不删**的策略。
  冗余 import 无害，误删会致命。

## [1.26.0] — 2026-11-19

**第二轮拆分**：把 2122 行的 `Probe` 按职责拆成 7 个 mixin。

### Changed
- `rp_probe.py` 由 2122 行降为 **23 行**，只做继承拼装：
  `class Probe(ProbeBase, MeterMixin, LeakMixin, ClaudeMixin, ProtocolMixin,
  AliasMixin, JudgeMixin)`。
- 新增 7 个模块（按职责）：

  | 模块 | 行数 | 内容 |
  |---|---|---|
  | `rp_probe_base.py` | 220 | 状态、并发、预算、熔断、`_small_call` |
  | `rp_probe_meter.py` | 468 | 计量、前缀、绝对对账、输出约束、缓存 |
  | `rp_probe_leak.py` | 244 | 字段扫描、特性矩阵、形态稳定性 |
  | `rp_probe_claude.py` | 117 | 签名校验、提示缓存 |
  | `rp_probe_protocol.py` | 456 | 模型目录、端点、流式、跨协议、工具 |
  | `rp_probe_alias.py` | 199 | 同源检测、知识边界 |
  | `rp_probe_judge.py` | 330 | 评分、闸门、建议、价格 |

- `import relay_probe` 的用法不变；`Probe` 仍是同一个类，184 个测试一行没改。

### Fixed
- **`@staticmethod` / `@classmethod` 在拆分时丢失**。`ast` 的 `FunctionDef.lineno`
  指向 `def` 行，不含装饰器行，导致 `_usage_fields`、`_parse_pricing`、
  `_words`、`_similarity` 全变成实例方法，14 个测试报
  `takes 1 positional argument but 2 were given`。
  已改为从 `decorator_list` 取最小行号作为起点，并从未拆分的 v1.24 包还原源码重切。

## [1.25.0] — 2026-11-19

**拆模块**。3500 行单文件拆成 4 个，降低后续改动的爆炸半径。

### Changed
- `scripts/relay_probe.py` 由 3589 行降为 **289 行**，只保留命令行入口与门面导出：
  - `rp_core.py`（834 行）—— 异常、常量、脱敏、HTTP、适配层、结构指纹；
  - `rp_probe.py`（2122 行）—— `Probe` 类：16 个检测阶段与评分；
  - `rp_report.py`（384 行）—— 报告渲染与跨次基线。
- `import relay_probe as rp` 的用法完全不变：门面重新导出了全部公开符号
  （包括 `_TOKEN_ENC` / `_is_timeout` / `_safety` 等下划线名字），
  `mcp_server.py`、bench、测试都无需修改。
- `_ASCII_MODE` 原本是模块级全局，拆开后 `main()` 改不到；新增
  `set_ascii_mode()`，由 `main()` 调用。
- `pyproject.toml` 的 `py-modules` 补上三个新模块；顺带把版本号从过期的
  1.3.1 对齐到当前版本。
- 文档闸门改为扫描 `scripts/*.py` 全部文件——否则拆分后它只看门面，
  83 处 `self.add` 会全部漏检（第一次跑就是这么红的）。

### Verified
- 184 个单测全绿；12 个 bench 场景 + 3 个 CLI 编排 e2e 全绿；
  MCP e2e（真实 stdio 子进程）3 项全绿；`--help` 与 `--selftest` 正常。

## [1.24.0] — 2026-11-19

外部复测（Trae）指出的 9 项，全部修复。核心是**「硬证据优先」推广到所有闸门**。

### Fixed
- **P2 网络超时被误判成"安全策略拒绝"**。`all(v.get("rejected") for v in vals
  if v.get("status") is not None)` 在全部样本都是网络失败时得到空生成器，
  `all([]) == True`。结果一个完全不可用的模型被记成 `PROBE_REJECTED`（info），
  风险分少 1 分，skipped 原因也误导排查。现在先取非空列表再判断。
- **P2 硬证据只对 401 生效**。余额耗尽、网络失败占比过高这两个闸门仍会吞掉已抓到的
  `bad`。现在**三个闸门统一**：有 `bad` 就保留结论 + 标 `PARTIAL_RESULTS`，
  只有"没有 bad"时才返回 ⚫。
- **P2 MCP 报告与 CLI 不同步**：补上特性矩阵、形态稳定性两节；
  `structuredContent` 补 `signature` / `claude_cache` / `leaks` / `features` /
  `shape` / `alias` / `cutoff` 七个键。
- **P3 MCP 在 unavailable 时仍显示数字风险分**，改成 `—`。
- **P3 `RATE_LIMITED` 是累计而非连续**：成功请求现在会把 `rate_limited` 清零；
  采样减半只做一次（`_rate_halved`），finding 也去重，不再 8→4→2 一路缩。
- **P3 `s9_shape` 现场采样分支缺 `reused`**，渲染显示 None，现在默认 0。
- **P3 安全重试扭曲字符/token 口径**：`_small_call` 记录实际发送的字符数
  （含 `SAFE_PREFIX`），计量按它算，比值不再被压低。
- **P3 MCP findings 截断 40 行可能漏掉 bad**：改成"bad/fail 必出（最多 60），
  其余补到总数 60"。

### Added
- 184 个单测（新增 7 个：三个闸门各一条、PARTIAL 去重、空集误判、限流只减半一次）。

## [1.23.0] — 2026-11-19

补齐「算出来了却没交付」的七块，并把全部 16 个阶段纳入测试。

### Added
- **报告渲染补全**（CLI + MCP 同步）：
  - **Claude thinking 签名校验表**（原始 / 篡改 / 随机 / 判定）——
    这是"唯一能正向证明真 Claude"的证据，之前只在控制台闪一下；
  - Claude 提示缓存校验（写入 / 命中 / 两次输入 token）；
  - 上游字段扫描、特性矩阵、响应形态稳定性、跨模型同源检测、知识边界。
  此前这 7 个阶段的结果键在渲染代码里**一次都没被引用**。
- 阶段测试覆盖 **9 → 16 / 16**：新增 s1_models、s2_protocol、s5_signature、
  s6_cache、s7_features、s8_stream、s9_shape。测试数 162 → 177。

### Fixed
- **有硬证据却因 401 判 ⚫**。实测 风控较严的聚合站 `claude-sonnet-5`：
  抓到 `SIG_NOT_VALIDATED` + `CACHE_AND_METER_BROKEN` 两条高置信度 bad，
  但随后一个 401 让 `score()` 返回"无法评估"，把证据全吞了。
  判定改为：**只要存在 bad 就保留结论**；只在"没有 bad 且可用数据不足"时才标 ⚫。

## [1.22.0] — 2026-11-19

真实站点复测（风控较严的聚合站 / OpenRouter）暴露了两个问题，一并修掉。

### Fixed
- **Claude 的安全策略拒绝被当成"计量不可读"**。实测 风控较严的聚合站 的 `claude-sonnet-5`
  对随机英文占位文本返回 `400 ... may violate the safety policy`，
  被记成 `METER_UNREADABLE`（warn），把干净站点推到 🟡。
  现在：先加一句「这是测试用占位文本，请只回复 OK」重试一次；
  仍被拒则报 `PROBE_REJECTED`（info）并记入 skipped，**不再拉高风险分**。
- **熔断阈值 3 太敏感**。实测 OpenRouter 单个免费模型抖动就连续失败 3 次，
  整场检测被掐断，只测了 2 个模型就结束。
  次数阈值改为 5；「慢死」仍由 `≥2 次失败且累计 ≥120s` 兜住。

### Added
- **429 限流收缩采样**：连续 ≥3 次 429 时，`scale_samples()` 自动把采样量减半，
  并记 `RATE_LIMITED`（info）。实测 OpenRouter 免费模型一轮跑了 26 分钟，
  主因就是限流重试叠加 8 次采样。


## [1.21.0] — 2026-11-19

修掉「中止即出报告」带出来的**假阳性**：整站不可用时报告竟然写 🔴。

### Fixed
- **P1 整站不可用被判成 🔴 存在硬证据级问题**。`RELAY_DOWN` 是 `fail` 级别，
  而 `score()` 把 `fail` 当成 bad 参与 🔴 判定，于是报告标题写"硬证据"、
  `hard_evidence` 却是空的，自相矛盾。
  现在 **`fail` 不参与硬证据判定**；只有 `fail` 没有 `bad` 时返回
  `⚫ 检测未能完成，无法评估` 并带上具体原因。
- **P2 `_pmap` 执行到一半才熔断时不留痕**。`setdefault("部分模型", ...)`
  原来只写在入口，中途熔断的剩余模型被静默吞掉。现在 worker 里也记。
- **P2 `s2` 失败分支不写 `--json`**。自动化场景拿不到失败原因，现在补上
  （含 verdict / label / reason / findings / skipped）。
- **P3 `unavailable` 时报告仍显示风险分数字**，容易被误读成"有 N 分问题"。
  现在显示 `—`。
- **P3 `ENDPOINT_FORBIDDEN` 从 `assessment()` 挪到 `score()`**，
  任何入口都能拿到，且不会重复。
- **P3 `_guard()` 文案**：403 已不再触发，改成「API Key 已失效（401）」。
- **P3 清理死字段** `consecutive_auth`、`last_fail`。

### Added
- **bench 编排层端到端断言**：`mid_401` / `forbidden_endpoint` / `net_dead`
  三个场景现在会检查 CLI 退出码、报告是否写出、JSON 里的 verdict 是否正确。
  这次 P1 假阳性就是因为没有这层测试才漏出去的。
- 154 个单测（新增 5 个：fail 不算证据、🔴 优先、分数显示、403 去重、中途熔断留痕）。

## [1.20.0] — 2026-11-19

外部复测（Trae）指出的 6 个残留问题，全部修复。「中止即止」改成「中止即出报告」。

### Fixed
- **P1 中途 401 导致 CLI traceback / MCP isError，拿不到任何部分报告**。
  - CLI：`main()` 的全部阶段统一用 `run()` 兜底，`RelayDown` 只表示"别再发请求"，
    记进 `skipped` 后继续渲染报告；
  - MCP：`s12_tokenizer` 与 `pricing_report` 也纳入 `stage()`；
  - 整站不可用时（s2 就挂）也会写出报告，说明为什么没测成。
- **P1 `PARTIAL_RESULTS` 重复 3 次**。`score()` 被多个入口调用，每次都会 `add`。
  加去重守卫，现在只出现一次。
- **P2 `_pmap` 中途跳过的模型不留痕**。现在会记 `部分模型：网络已熔断，剩余模型未测`。
- **P2 403 计数了却从不展示**。新增 `ENDPOINT_FORBIDDEN`（info），
  让用户能区分"站点没这模型"和"有但被地区锁"。
- **P2 403 不清零 `net_fail_seconds`**。一次超时后再遇 403 会一直保持"已熔断"状态。
- **P2 熔断对单次慢响应过于激进**。改成「连续 3 次」**或**「≥2 次失败且累计 ≥120s」，
  单次慢响应不再截断整场检测。
- **P2 MCP `structuredContent` 缺 `skipped`**。补上，同时补 `confidence`、
  `pricing`、`output_cap`、`cache`。
- **意外异常也会毁掉整份报告**。`stage()` / `run()` 现在同时兜 `Exception`。

### Added
- **bench 新增 `mid_401` 场景**：跑几轮后 key 被停用。
  现在 12 个场景，全部通过。
- 149 个单测（新增 5 个：部分报告、去重、403 展示、跳过留痕）。

### Docs
- `scoring.md`：新增 `ENDPOINT_FORBIDDEN`、熔断判据说明。

## [1.19.0] — 2026-11-19

补完 v1.18.0 剩下的两条 P2。

### Added
- **熔断加"累计耗时"判据**：只看次数时，单请求超时 150s × 重试 × 3 次要
  **20 分钟**才触发。新增 `NET_BREAKER_SECONDS = 120`，连续失败的累计耗时
  超过 120 秒即熔断，一次慢死就能收手。跳过原因会写明是次数还是耗时触发。
- **超时不重试**：`_is_timeout()` 区分"等超时了"和"立刻失败"。超时命中后
  `_retryable=False` —— 再等一遍 timeout 纯属浪费；连接重置/拒绝仍然重试。
- **文档闸门加 AST 检查**：`self.add` 的 code 参数必须是字符串字面量，
  动态拼接（`f"{x}_FAIL"`）会被拦下，正则闸门不能再被绕过。
  当前 83 处调用全部合规。

### Changed
- 144 个单测（新增 7 个：耗时熔断 2、超时策略 3、AST 闸门 1、连接重置重试 1）。

## [1.18.0] — 2026-11-19

外部复测（Trae）抓到两个**由 v1.15/1.16 熔断机制引入的 P0 回归**，已全部修复。

### Fixed
- **P0 熔断哨兵无人处理 → 整场崩溃**。`_pmap` 返回 `{"_skipped": ...}`，
  但 9 个消费点没有一个认识它，`s3_meter` 直接
  `TypeError: string indices must be integers`，前缀循环 `KeyError: 'tokens'`。
  现在统一返回 `None`，`s3_meter` / `s4_leaks` / `s10_alias` 三处补了守卫，
  其余阶段本来就用 `isinstance` 判断，天然兼容。
- **P0 单次 403 被当成 key 失效 → 整场中止且不留报告**。403 在真实站点极常见
  （单模型地区锁、分组没权限、WAF 挑战）。现在分级：
  - **401** → 全局中止（凭证真失效，继续打会加速被封）
  - **403** → 只累计 `Http.forbidden`，标记该模型/端点不可用，**继续测其它模型**
- **`cache` 键冲突**：s6（Claude 缓存）与 s16（缓存行为）都写 `result["cache"]`，
  后者覆盖前者。s6 改名 `claude_cache`。
- **s2 硬编码 `max_tokens=8`**：推理模型会被 400 打死，误判成端点不可用。
  改走 `_small_call`；`/v1/responses` 补 `max_output_tokens`。
- **401 后仍丢弃已得证据**：现在若已有 ≥3 个可用模型且存在 bad/fail，
  保留结论并标注 `PARTIAL_RESULTS`，而不是一律 ⚫。
- `credit_failed` 是死字段（只声明无写入），删除。

### Added
- **MCP 部分结果**：每个阶段用 `stage()` 包装，遇到 `RelayDown` 记录跳过并继续，
  不再整轮返回 `isError`。
- **MCP 未执行项**：`summarize()` 新增「未执行的项目」一节（即使没有任何 findings 也会显示）。
- **MCP 参数**：`check_relay` schema 新增 `interval`（默认 0.3s）与 `jobs`（默认 2），
  可直接从对话控制并发与间隔，不必再靠环境变量。
- **bench 失败场景**：新增 `forbidden_endpoint`（单端点 403）与 `net_dead`
  （连接被掐断）。之前 bench 只覆盖掺水场景，**这两个 P0 正是因此漏掉的**。
- 137 个单测（新增 5 个：403/401 分级、熔断中途不崩、跳过不产生 finding）。

### Changed
- `SITE_INCONSISTENT` 只在**同家族 + 同端点集合**之间比较，避免多家族聚合站误报。

## [1.17.0] — 2026-11-19

把「代码 ↔ 文档一致性」变成 CI 闸门，并修掉闸门第一次运行就抓到的问题。

### Added
- **`TestDocsCoverage`**（4 个测试）：
  - 源码里每个 `self.add(..., "CODE")` 必须在 `references/scoring.md` 里出现，
    否则**测试失败**（CI 里就是构建失败）。
  - 反向检查：手册里提到的代码必须真实存在，防止文档比代码超前。
  - 失败处理章节的关键词守卫，防止整节被误删。
  - **元测试**：喂一个不存在的代码，断言闸门确实会失败 —— 否则闸门只是摆设。

  实测验证：故意把 `MAX_TOKENS_IGNORED` 从手册里删掉，两个方向的检查同时报错并
  打出具体代码名；恢复后 132 个测试全绿。

### Fixed
- **`SITE_INCONSISTENT` 文档写了但代码从没产生过**。`relative_judgement()` 只把
  站内相对异常渲染进报告，没有生成 finding，导致结构化输出里看不到、
  也不参与评分。现在会真正产生 `warn`（同站模型开销差 ≥3× 且差 ≥1000 token）。
  顺带把结果缓存，重复调用不会重复产生 finding。
- 主流程里 `relative_judgement()` 提前到取 `findings` 之前调用，
  否则新产生的 finding 会被漏掉。

### Docs
- 手册「典型组合案例」里两处 `SIG` / `CACHE` 改成纯文字，避免被当成真实代码。

## [1.16.1] — 2026-11-19

### Docs
- `references/scoring.md` 大幅修订（207 → 468 行）：
  - **新增第二节「失败处理与结论隔离」**：五类失败、三道评分闸门、两种熔断、
    `⚫` 结论的准确含义、未执行项如何呈现。
  - 修正过时内容：`STRUCT_LEAK` 判定表里还写着 `cache_write_tokens`
    （v1.11 已改为只报 `USAGE_FIELD_EXTRA`），会把读者引向误判。
  - 补齐 v1.7–v1.16 新增的全部判据：`THINKING_RELAY_MADE`、`MAX_TOKENS_IGNORED`、
    `PROTOCOL_ASYMMETRY`、`ALIASED_BY_METER`、`OUTPUT_INFLATED`、
    `USAGE_ARITHMETIC_BROKEN`、站内相对异常、pricing 等。
  - 新增第九节「代码速查表」：69 个代码按级别索引，附一句话含义。
  - 明确标注了两处**能力边界**（输出侧无 logprobs、同源无语义向量），
    避免读者把"没测出来"当成"没问题"。

## [1.16.0] — 2026-11-19

补上 1.15.0 没做完的那一半：**每阶段网络熔断**。

### Added
- **连续网络失败熔断**：`Http.net_streak` 跟踪连续失败次数，成功一次即清零；
  达到 3 次判定"这条线路废了"（`Probe.net_broken()`）。
  - 阶段入口 `_net_guard()` 直接跳过并记录原因，不再继续逐项拖时间；
  - `_pmap` 的每个 worker 也会短路，返回 `_skipped`，剩下的模型一个请求都不发。

### Changed
- 11 个阶段（计量、泄漏、特性、流式、形态、同源、对账、跨协议、输出、缓存、工具）
  全部接入熔断检查。

### Fixed
- `_pmap` 包装器递归调用自身的 bug（重绑定 `fn` 造成无限递归）。

## [1.15.0] — 2026-11-19

这一版是**架构性修复**：把「失败」和「结论」彻底分开。之前网络抖动会变成
"模型行为异常"，这是最影响可信度的问题。

### Added
- **失败分类**：`Http` 现在区分三类失败 —— 网络层（`network_failures`，可重试）、
  鉴权/风控（`auth_failed`，必须停）、额度（`credit_failed`）。
- **鉴权熔断**：首次 401/403 即置 `auth_failed`，之后所有请求直接短路返回，
  不再打 —— 继续打只会加速 key 被禁。阶段入口 `_guard()` 会抛 `RelayDown` 中止。
- **未执行项留痕**：`Probe.skipped` 记录每个跳过的阶段和原因，报告里单独一节列出来，
  并明确写"这些项目**没有测**，不等于没发现问题"。
- **`TOOL_UNVERIFIABLE`**：工具调用探测请求本身失败时，不再报 `TOOL_ABSENT`。

### Changed
- **`score()` 严格隔离失败**：`auth_failed` 或网络失败占比 ≥50% 时直接返回
  `unavailable`，网络/鉴权失败不再参与掺水评分。
- **前缀测试**：某一档读数失败会重试一次（SSL EOF 这类抖动之前直接判"不可读"）。

### Fixed
- **`FOREIGN_PTD_KEYS = {}` 死代码删除**（`struct_anomalies` 的第三个循环永不会执行）。
- **`deep_limit` 环境变量被覆盖**：初始化时 `try/except` 块位置错位，
  导致 `RELAY_DEEP_LIMIT` 永远被重置成 0。

## [1.14.0] — 2026-11-19

把最后两个没有测试的阶段补齐，顺带清掉死代码。**至此所有检测阶段都有单测**。

### Added
- **`s4_leaks` 测试**（5 个）：干净模型 / 上游字段泄漏 / 采样全失败 /
  usage 额外字段只报 info / 额度不足不误判成泄漏。
- **`s11_cutoff` 测试**（5 个）：满分 / 全不知道 / 空正文不判 0 /
  同批有满分时判降级 / 单模型不自己跟自己比。

### Fixed
- **`USAGE_FIELD_EXTRA` 检查其实从未生效**。s4 读的是 `rec.get("shape")`，
  而 `_leak_one` 返回的键叫 `shapes`（复数，且是签名列表）。
  写测试时才发现这个分支是死的。现在 `_leak_one` 单独返回 `ptd_keys`。
- **`s4` 的"额度不足"分支在早前一次大范围替换中丢失**，
  导致 402 被报成 `LEAK_UNSAMPLED`（"采样失败"）而不是 `BALANCE_EXHAUSTED`。
- `s11` 空正文会被算成"0 个事件"，等于冤枉模型；现在返回 `None` 不参与评分
  （`_cutoff_one` 本来就返回 None，但此前没有测试守着）。

### Changed
- 删除未使用的 `STYLE_TICS` 常量（定义后从未引用）。
- 4 处 `except Exception: pass` 全部标注了原因（JSON 解析回退 / 单帧损坏 /
  冻结版 stdout 不支持 reconfigure / Retry-After 不是数字）。

## [1.13.0] — 2026-11-19

外部复测（Trae）提的 5 项 + 自查出的 3 项，一并修完。

### Fixed
- **P0 reasoning 模型被 `max_tokens=1` 打死**。计量探针原来固定用 1 个 token，
  推理模型的思考就超预算，直接 400，整条检测判"样本不足"。
  现在 `_small_call()` 逐级放宽 `1 → 64 → 256`，并对 `max_tokens` /
  `output limit` 类错误自动重试（`MAX_TOKENS_ADAPTED`）。
  **同样的坑还在 s12 / s13 / s16 里埋着**（`max_tokens=4`），一并改了。
- **P0 s3 失败但 s12 成功仍判 ⚫**。绝对对账拿到数据时会置 `tokenizer_ok`，
  `score()` 不再因为 `usable == 0` 就判"服务不可用"。
- **P1 缓存字段读不到嵌套结构**。新增 `Adapter.cache_read()`，
  递归扫描任意层级，兼容 `cache_read_input_tokens` / `cached_tokens` /
  `claude_cache_tokens_details` / `prompt_tokens_details` 等写法。
  实测 风控较严的聚合站 返回的是 `usage.claude_cache_tokens_details.cache_read_input_tokens`，
  原实现会判成"无缓存"。
- **P2 输出侧约束与缓存行为没进报告**。两个阶段有结论但 Markdown 里看不到，
  现在补了对应表格。

### Added
- **P1 `--delay` 全局请求间隔**（默认 0，MCP 用 `RELAY_DELAY`）。
  对频率风控严格的站（如 风控较严的聚合站）设 `--delay 0.5` 能少踩 401。
- **P2 单模型提示**：只测 1 个模型时，同源检测不再静默跳过，
  而是明确说"这项没测"（`ALIAS_UNAVAILABLE`）。

### Changed
- **采样次数也吃时间预算**（1.12.0 的遗留）：`scale_samples()` 让泄漏扫描和
  签名采样随剩余时间收缩，保底 3 次 / 2 次，避免缩到 0 等于没测。
- 清理未使用常量（`CACHE_WRITE_KEYS`）。

## [1.12.0] — 2026-11-19

### Added
- `scale_samples()` —— 采样次数纳入时间预算（之前预算只能减模型数，
  而泄漏扫描 8 次采样 × N 模型才是真正的时间大头）。

## [1.11.0] — 2026-11-19

六项质量欠账一次清完，外加两处实测出来的误报。

### Added
- **阶段逻辑单测**（之前最大的工程风险）：s12 / s13 / s15 / s16 各有测试，
  用假适配器驱动，覆盖"该报"和"不该报"两侧。测试数 70 → 88。
  新增测试当场抓出一个真 bug（见 Fixed 第二条）。
- **`--time-budget`** —— 传 `600` 或 `10m`；时间快用完时 `deep_models()`
  自动按剩余比例收缩覆盖范围，宁可少测也要把报告出完（`TIME_BUDGET_TRUNCATED`）。
- **读取 `/v1/models` 的 pricing** —— 支持每 token 字符串与每 1M 数值两种写法，
  折算成「每一百万真实 token 的实际成本 = 标价 × 实测计费倍数」。
  没有 pricing 字段的站点自动跳过。
- **`usage` 算术自洽检查** —— `total_tokens` 必须等于 `prompt + completion`，
  对不上就说明计数是拼出来的（`USAGE_ARITHMETIC_BROKEN`）。

### Changed
- 泄漏扫描采样量 3/6 → **8/12**。原来 3 次采样对 1/20 概率的泄漏只有 14% 命中率。
- `assessment` 的"未能测出固定开销"现在也会看 `overhead_range`，
  不再出现"报告里写着开销 5112 token，结论却说没测出"的自相矛盾。

### Fixed
- **`STRUCT_LEAK` 对 `usage.prompt_tokens_details.cache_write_tokens` 误报**。
  这是聚合站归一化 usage 字段的产物，不是厂商指纹。实测 风控较严的聚合站 的
  `gpt-6.2-astra` 因此被误判成 🔴 硬证据。现在只报 `USAGE_FIELD_EXTRA`（info）。
- **`CACHE_INCONSISTENT` 判据写错**：扣除式计费下 `cached_tokens` 可以大于
  `prompt_tokens`（后者只算新增部分），原规则把正常情况判成了矛盾。

## [1.8.0] — 2026-11-19

这一版把所有"深度检查只看前几个模型"的上限去掉了，并补了三块之前完全没测的东西。

### Added
- **`s16_cache` 缓存行为** —— 同一段 1200 token 的 prompt 连发两次，判断缓存是否生效、
  以及命中后账单是怎么变的：`deducted`（prompt_tokens 直接降下来）还是
  `priced`（计数不变，折扣藏在价格里）。之前只能标一句"可能低于估算"。
- **输出诚实度 `_output_honesty`** —— 扣掉 `reasoning_tokens` / `thinking_tokens`
  后，把上报输出 token 与实际文本量对账。扣不掉时报 `OUTPUT_UNVERIFIABLE` 而不是瞎判。
- **`/v1/responses` 流式分支** —— 很多站只在 chat 上修好了流式，Responses 接口
  要么不吐增量（`RESPONSES_STREAM_NO_DELTA`），要么直接不可用。
- **跨次基线** `--baseline-save` / `--baseline-compare` —— 只存站点指纹（SHA256 前 12 位）
  与指标，不存 base_url、不存 Key。对比时专挑往坏的方向变的项说。
- **阈值可配置** `--thresholds` / `RELAY_THRESHOLDS` —— 集中到 `THRESHOLDS` 字典，
  JSON 字符串或文件都能覆盖。
- **每条发现带 `confidence`** —— high / medium / low，报告里可直接筛。

### Changed
- **深度检查不再截断**：`s12`（原 [:3]）、`s13`（原 [:2]）、`s8`（原 [:4]）、
  `s14`（原 [:4]）、`s7`（原 [:6]）统一走 `deep_models()`，默认覆盖全部模型。
  大目录变慢是预期的，可以用 `--deep-limit N` 或 `RELAY_DEEP_LIMIT` 收紧。
- `s12` / `s13` 改为并发采样（`_pmap`），覆盖全部模型后耗时反而没有线性增长。
- **同源检测改为投票制**：3 个提示里至少 2 个超阈值才判同源，
  相似度同时看字符相似和词面 Jaccard，比单一 difflib 更稳。

### Fixed
- `s15_output` 在重构中丢失后重新补回（含 `MAX_TOKENS_IGNORED`）。

## [1.5.0] — 2026-11-18

### Added
- **用法建议（usage recommendation）** —— 结尾直接回答"这个站适合普通对话、轻量项目还是大项目"。
  按三种代表性负载（800 / 3 000 / 20 000 token 真实提示）算出各自的计费倍数与是否合适，
  再结合掺水结论与稳定性给出唯一档位：
  `all`（全场景可用）/ `heavy`（只适合长上下文批处理）/ `light` / `chat` / `unknown`。
  阻断原因与省钱建议（如"走 messages 比 chat/completions 便宜 10 倍"）一并输出。
- **签名格式指纹 `signature_vendor()`** —— 解码 thinking 签名的二进制信封判断真实厂商：
  Gemini 用 `80 00 00 00 00` + 时间戳，Anthropic 的 protobuf 常含 `claude` 明文。
  字段名可以伪装，字节不行。实测在 `站点C.cc` 抓到 `gpt-6-astra` 在 `/v1/messages`
  上返回 Gemini 签名。
- MCP 的 `structuredContent` 增加 `assessment.recommendation`。

### Changed
- **`s12`（tiktoken 绝对对账）从 `full` 挪进 `quick`** —— 它是信息密度最高的检查，
  只多 3–4 次调用。`quick` 从 10 步变 11 步。
- `s12` 的固定开销改为**区间**（如 `4 120 ~ 8 498`）而不是单值，并提示波动含义。
- `s13` 的签名采样从 2 次提到 4 次（实测签名约 1/3 概率出现）。
- 端点建议直接写进结论："优先用 /v1/messages，同样的内容便宜 N 倍"。
- 成本口径统一：`assessment` 与 `recommendation` 都用 tiktoken 区间中值。

## [1.4.0] — 2026-11-18

### Added
- `s12_tokenizer` / `s13_protocols` / `s14_tools`：tiktoken 绝对对账、跨协议对照、
  工具调用保真度（Trae 侧实现，已并入本项目）。
- `STREAM_BURST` —— 检测"先聚合再回放"的假流式。

## [1.3.1] — 2026-11-17

### Added
- **中转站评估（assessment）** —— 报告末尾新增一节，把「掺水」和「贵/不稳」分开说：
  - 请求成功率（来自 HTTP 层 ok/fail 计数）
  - **每请求固定额外开销**：用一句 `hi` 探出被强制附带的 token
  - 成本倍数表：100 / 1 000 / 10 000 token 的真实提示分别被计费多少倍
  - 生产可用性判断 + 阻断原因
- `TOKEN_OVERHEAD` —— 固定开销 > 2 000 token 时告警。这类发现**不计入掺水评分**，
  它是"贵"而不是"假"。
- `METER_SIZE_ANOMALY` —— 三档不同文本之间出现「越长报得越少」时告警。
- `MCP` 的 `structuredContent` 里带上 `assessment` 对象，便于程序化消费。

### Changed
- **默认并发 3**（`--jobs`，MCP 可用 `RELAY_JOBS` 覆盖）。模型之间互相独立，串行纯属浪费。
  实测同一站点 3 模型 quick：**772 s → 400 s**。
- **S9 形态稳定性复用 S4 的采样**，不再为同一件事重发 4 次/模型的请求。
- 前缀单调性测试改为缓存感知：每档测两次取最小值，并读取 `cached_tokens`；
  一旦检测到提示缓存，单调性不作判据，降级为 `METER_PREFIX_INCONCLUSIVE`。

### Fixed
- 成本类告警不再拉高「掺水」评级（此前会把"被多收钱"误报成"大概率掺水"）。

## [1.2.3] — 2026-11-17

### Fixed
- 前缀单调性检测加**重测守卫**：首次异常必须复现才判硬证据，避免缓存抖动造成的误报。

## [1.2.2] — 2026-11-17

### Added
- **`METER_NONMONOTONIC`** — prefix-monotonicity test, the hardest meter check so far.
  Three texts are built so each is a **strict prefix** of the next; a real tokenizer must
  report non-decreasing counts. If a longer text (which literally contains the shorter
  one) reports *fewer* tokens, the counter is not tokenizing at all. This is a
  mathematical invariant, not a heuristic threshold.
  Verified against `站点C.cc`: `gpt-5.6-sol` reported 5834 → 4966 → 6977 for
  1200 / 3600 / 6000 characters.
- `METER_UNSTABLE` — same text twice yields different counts.

### Changed
- `METER_WEAK` downgraded to `info` and renamed `METER_SLOW_GROWTH`. A large fixed system
  prompt legitimately makes token growth look slow; the ratio test produced false
  positives on relays that inject thousands of tokens of hidden context. Prefix
  monotonicity replaces it as the authoritative check.
- Benchmark gains a `nonmono` flavour; 9 scenarios, still 100 % recall / 0 false positives.

### Fixed
- Stream stage crashed with `KeyError: 'resp'` when the stream request itself failed.
- A relay whose upstream is dead now aborts after the first failing endpoint instead of
  waiting out three timeouts.
- Balance exhaustion and "no usable samples" no longer produce a substitution verdict;
  they report ⚫ 无法评估.

## [1.2.1] — 2026-11-17

### Fixed
- Base URL normalization: `https://x.com/v1` no longer becomes `/v1/v1/models`.
- `BALANCE_EXHAUSTED` is reported cleanly instead of a generic "no models".

## [1.2.0] — 2026-11-16

### Added
- **`bench/`** — a benchmark harness with a controllable fake relay (`mock_relay.py`,
  8 flavours: honest OpenAI, honest Claude, fake meter, Gemini mixed route, alias pair,
  downgrade, near-identical honest pair, flaky upstream) and a runner (`run_bench.py`)
  that reports recall and false positives per scenario.
  Current result: **8/8 scenarios pass, 100 % recall, 0 false positives**.
  Similarity margin verified: an honest pair that differs by one word scores 0.9485,
  a true alias scores 1.0 — the 0.97 threshold sits between them.

### Fixed
- **`SIG_NOT_VALIDATED` never fired.** `random.Random(7).randbits` does not exist; the
  random-signature branch of the Claude signature test raised `AttributeError`, which was
  swallowed by the stage wrapper. The check therefore only ran the tamper case.
  Fixed to `getrandbits`. Found by the new benchmark on its first run.

## [1.1.1] — 2026-11-16

### Added
- **`STRUCT_LEAK`** — structural fingerprint check. One response is enough: if a body
  claiming to be OpenAI carries `message.extra_content`, `candidates`, `usageMetadata`
  or `usage.prompt_tokens_details.cache_write_tokens`, it is not an OpenAI backend.
  This is the fastest and hardest signal — it no longer depends on catching a
  probabilistic Gemini route by luck.
- **`ALIASED_MODELS`** — cross-model same-origin detection. Three short prompts are sent
  to every model; pairwise text similarity ≥ 0.97 flags two model IDs as one backend.
  This is the only check that catches *same-vendor downgrades* (claimed `gpt-6`,
  served `gpt-5.6-luna`), where meter, structure and fields all look normal.
- **`CUTOFF_LOW`** — knowledge-boundary battery over six dated 2024–2025 events.
  A model that knows far fewer than its peers is probably an older model.
- Adaptive leak sampling: once a structural anomaly is found, sampling stops early.

### Fixed
- Leak scan no longer matches the echoed `model` field, which previously could flag a
  relay as "leaking Gemini" merely because the model was *named* `gemini-…`.

## [1.1.0] — 2026-11-16

### Added
- **MCP config generator**: `--print-config <client>` for Claude Desktop, Claude Code,
  Codex CLI, Cursor, Trae, Windsurf, Cline, VS Code and DeepSeek Harness.
- **`structuredContent`** in `tools/call` responses (MCP 2025-06-18+), alongside the
  human-readable text block.
- **Cancellation**: `notifications/cancelled` aborts a running audit between stages and
  answers with JSON-RPC `-32800`.
- **`logging/setLevel`** support; tool execution moved to worker threads so the server
  keeps reading requests while a long audit runs.
- **Retry with exponential backoff** for network-level failures (connection reset,
  timeout, DNS). HTTP 4xx/5xx are never retried.
- **Bounded concurrency** via `--jobs N` on the CLI (default 1, serial and polite).
- **`lang` parameter** (`zh` / `en`) for the MCP report; English tool descriptions.
- Packaging: `pyproject.toml`, console scripts `relay-probe` and `relay-water-check-mcp`.
- `tests/` with 27 offline unit tests, plus a GitHub Actions matrix (3 OS × 5 Pythons).
- `LICENSE` (MIT), `README.md`, `.gitignore`, `--selftest`.

### Fixed
- **Protocol version negotiation** now conforms to the MCP spec: the server answers with
  a version it actually supports, instead of echoing whatever the client sent.
  Known versions: `2026-07-28`, `2025-06-18`, `2025-03-26`, `2024-11-05`.
- `logging/setLevel` and `notifications/cancelled` sent with an `id` no longer leave the
  client waiting for a response.
- MCP server no longer writes `__pycache__` into the user's skill directory.
- `service_tier` is no longer treated as an OpenAI fingerprint (Claude also returns it),
  which previously produced false `VENDOR_LEAK` reports.

## [1.0.0] — 2026-11-15

Initial release.

- Nine-stage audit: model catalogue, protocol endpoints, token-meter scaling, upstream
  leak scan, Claude thinking-signature validation, prompt-cache verification, feature
  matrix, streaming skeleton, response-shape stability.
- CLI (`relay_probe.py`) and MCP server (`mcp_server.py`).
- Privacy contract: no `--key` flag, single redaction path, nothing persisted.
