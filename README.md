# relay-water-check · LLM 中转站检测器

一个用 Python 写的检测工具，用来判断**第三方大模型 API 中转站**有没有在背后“偷工减料”：
偷偷换掉后端模型、篡改返回的协议字段、或者把 token 计量做手脚。

> 仅用于自己拥有或已获授权的站点，通过合法的 API 调用做黑盒验证；不抓包、不绕过鉴权、不验证真实账单。

## 它解决什么问题

接第三方中转站时，你看到的是 `gpt-xxx` 这个名字，但**返回的究竟是哪个模型，光看名字看不出来**。
常见套路有三种：

| 现象 | 说明 |
|---|---|
| 换模 | 声称是某型号，实际用更便宜的同族/跨族模型 |
| 协议改写 | 返回体里混入别家的字段结构（网关转换或二次包装） |
| 计量异常 | 输入/输出 token 数字与响应内容对不上，多算钱 |

本项目把这些拆成可复现的探针阶段，输出**带分母的证据**，而不是拍脑袋给一个“风险分”。

## 技术栈

- Python 3.13（标准库为主，无运行时第三方依赖）
- MCP（Model Context Protocol）stdio 服务端，可被 AI 客户端直接调用
- unittest（单元测试 + 冷路径测试）、自建 bench 假中转站做端到端验证

## 核心实现

- **16 个探针阶段**，按 7 个 mixin 拆分（身份 / 计量 / 协议 / 别名 / Claude 缓存 / 官方对照 / 判分）
- **证据链分层**：每个阶段记录 `attempted / valid / invalid / skipped`，没有有效样本时输出 `unavailable`，
  不会因为“没测到”就误判为“没问题”
- **请求预算调度**：`--max-requests` 约束整个流程的请求数，预算不足时明确失败而不是假装成功
- **双入口**：CLI（`scripts/relay_probe.py`）和 MCP（`scripts/mcp_server.py`），两者共用同一套阶段计划
- **报告**：Markdown + JSON 双输出，含逐样本观测记录

## 目录结构

```
scripts/relay_probe.py    CLI 入口（门面）
scripts/rp_core.py        HTTP、适配器、指纹等基础能力
scripts/rp_plan.py        阶段计划：跑什么、跑几次、预算多少
scripts/rp_probe_*.py     7 个探针 mixin
scripts/mcp_server.py     MCP stdio 服务端
bench/mock_relay.py       可控的假中转站（用于基准测试）
tests/                    单元测试、冷路径测试、MCP 端到端测试
references/scoring.md     每类结论怎么读
```

## 怎么验证

```bash
python -m unittest discover -s tests -v     # 单元 + 冷路径测试
python bench/run_bench.py -v                # 基准场景
python scripts/mcp_server.py --selftest     # MCP 自检
```

## 我的角色

个人项目。需求拆解、方案取舍、黑盒用例设计和结果判定由我负责；编码过程使用
Codex 和 DeepSeek Harness 做 AI 辅助，白盒测试和缺陷修复部分也由 AI 完成，我负责复跑和验收。

## 已知边界

- 只做黑盒观测，不做真实账单核对，`invoice_verified` 恒为 false
- 单次运行不构成跨时段随机采样保证
- 检测结果用于提供复核线索，不作为“某站一定换模”的定论
