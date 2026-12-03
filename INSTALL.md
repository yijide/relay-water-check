# relay-water-check 安装 / 迁移指南

一个**零依赖**的中转站掺水检测工具。不联网上报、不写配置、不落盘任何凭据。

`scripts/` 下是 **23 个模块**（门面 + 基础设施 + 7 个阶段 mixin + 报告 + MCP 三件套），
`relay_probe.py` 只是入口门面，**不能单独拷走**。

```
relay-water-check/
├── SKILL.md                 技能说明（Agent Skills 规范：YAML frontmatter + 正文）
├── references/scoring.md    评分与判读手册
└── scripts/                 23 个模块（勿单独拷贝）
    ├── relay_probe.py       命令行入口（门面）
    ├── rp_core.py           基础设施：异常/常量/脱敏/HTTP/适配层
    ├── rp_probe*.py         Probe：16 个检测阶段（7 个 mixin）
    ├── rp_report.py         报告渲染 + 跨次基线
    ├── mcp_server.py        MCP 协议主干（stdio）
    ├── rp_plan.py           阶段计划：跑哪些、各几次、预算多少
    ├── rp_official.py       国产官方 API 指纹取样
    ├── rp_probe_official.py 官方基线比对阶段
    ├── rp_probe_tier.py     分层画像 + 跨站比对
    ├── rp_compare.py        多站横向对比（价格/稳定/适配）
    ├── rp_codes.py          判据表：等级/置信度/互斥/抑制
    ├── rp_ref.py            按型号标定的分词参考值
    ├── ../../tools/gen_codes_doc.py  从判据表生成 scoring.md
    └── limitations.md        已证伪的判据与实验数据
    ├── rp_mcp_tools.py      MCP 工具 schema + 客户端配置
    └── rp_mcp_report.py     MCP 报告渲染
```

---

## 三种用法，按侵入性从低到高

### A. 命令行

将项目整目录部署在本机。在可信环境中向进程提供 `RELAY_KEY`，然后从项目目录运行：

```powershell
python scripts/relay_probe.py --base https://relay.example --models gpt-example --focus leak --samples 30 --max-requests 35
```

### B. 装成技能（支持 SKILL.md 的 agent）

把 `relay-water-check/` 整个目录放进对应位置，重启会话即生效，无需改任何代码。

| 软件 | 用户级（所有项目可用） | 项目级（仅当前仓库） |
|---|---|---|
| **DeepSeek Harness** | `~/.dsh/skills/` | `<项目>/.dsh/skills/` 或 `<项目>/.agents/skills/` |
| **Claude Code** | `~/.claude/skills/` | `<项目>/.claude/skills/` |
| **其他遵循 Agent Skills 的** | `~/.agents/skills/` | `<项目>/.agents/skills/` |

（`~` 在 Windows 上是 `C:\Users\<你>`，在 macOS/Linux 上是 `/Users/<你>` 或 `/home/<你>`）

一键安装：

```powershell
# Windows（默认策略可能禁止运行脚本，显式绕过）
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
```

```bash
# macOS / Linux
chmod +x install.sh && ./install.sh
```

脚本会自动检测 `~/.claude`、`~/.agents` 是否存在，存在才装，不会到处建空目录。

装完确认：

```bash
ls ~/.dsh/skills/relay-water-check/SKILL.md
```

然后在对话里说「帮我测一下这个中转站有没有掺水」即可，agent 会自动加载。

---

### C. 没有技能机制的软件（Trae / Cursor / Codex 的 rules 模式）

这些工具读 `AGENTS.md` 或规则文件，不读 `SKILL.md`。做法：

1. 把整个 `scripts/` 目录放到项目里的固定位置，例如 `tools/relay-water-check/`
2. 把 `AGENTS.snippet.md` 的内容追加到项目的 `AGENTS.md`（Trae 是 `.trae/rules/*.md`，Cursor 是 `.cursor/rules`）

这样模型看到规则后就知道有这么个工具、怎么调、怎么判读。

---

### D. MCP 模式（工具调用形态）

`scripts/mcp_server.py` 把检测器包成 MCP 工具，客户端里直接"调用工具"，不用敲 shell。零依赖，stdio 传输。

暴露两个工具：

| 工具 | 作用 |
|---|---|
| `check_relay` | 完整检测，返回四档结论 + 风险分 + 硬证据表（同时给 `structuredContent`） |
| `list_relay_models` | 列出 `/v1/models` 的模型名 |

`check_relay` 的 `mode` 三档：`meter_only`（约 20s）、`quick`（1–3 分钟）、`full`（加 Claude 签名与缓存校验）。
另有 `lang`（`zh`/`en`）控制报告语言。

**不要手写配置，让脚本生成：**

```bash
python scripts/mcp_server.py --print-config claude-desktop
python scripts/mcp_server.py --print-config claude-code
python scripts/mcp_server.py --print-config codex
python scripts/mcp_server.py --print-config cursor
python scripts/mcp_server.py --print-config trae
python scripts/mcp_server.py --print-config windsurf
python scripts/mcp_server.py --print-config cline
python scripts/mcp_server.py --print-config vscode
python scripts/mcp_server.py --print-config dsh
```

每条命令都会打印**该客户端专用的格式**和**配置文件的确切位置**：

| 客户端 | 格式 | 位置 |
|---|---|---|
| Claude Desktop | JSON `mcpServers` | `%APPDATA%\Claude\claude_desktop_config.json` |
| Claude Code | CLI 命令 | `claude mcp add relay --scope user -- python <脚本>` |
| Codex CLI | TOML | `~/.codex/config.toml` 的 `[mcp_servers.relay]` |
| Cursor | JSON | `~/.cursor/mcp.json` |
| Trae | JSON | 侧边栏 MCP → 添加 → 手动配置 |
| Windsurf | JSON | `~/.codeium/windsurf/mcp_config.json` |
| Cline | JSON | 扩展 → MCP Servers → Configure |
| VS Code | JSON `servers` | `<项目>/.vscode/mcp.json` |
| DeepSeek Harness | YAML | `~/.dsh/profiles/desktop/cordis.patch.yml` |

生成时会自动填入**当前脚本的绝对路径**。

> **注意**：`scripts/` 下有 23 个模块，`relay_probe.py` 只是门面。
> 手工部署时**必须整个目录一起复制**，只拷门面会 `ModuleNotFoundError: rp_core`。若 `python` 不在 PATH，`--print-config` 的提示行里会给出本机可用的绝对路径。

#### 密钥从哪里读取

在本机为 MCP 服务进程配置 `RELAY_KEY`（或 `RELAY_KEY_FILE`）及 `RELAY_BASE_URL`。只允许向与配置相同的 HTTPS origin 发送本机凭据；端口也必须一致。若安全客户端另外注入的凭据与本机凭据冲突，调用会被拒绝。不要把密钥发到聊天、写入示例或提交仓库。

#### 协议与超时

服务端支持 MCP 协议 `2026-07-28` / `2025-06-18` / `2025-03-26` / `2024-11-05`，
按规范与客户端协商（客户端给不支持的版本时回自己的首选版本，而不是无脑回显）。

长任务会发 `notifications/progress`，并响应 `notifications/cancelled` —— 但**客户端的工具超时仍需调到 ≥600 秒**，
否则 `full` 档会在客户端侧被掐断。各客户端的超时字段见 `--print-config` 的输出。

#### DeepSeek Harness 专用（走 profile 配置，不是 JSON）

DSH 的 MCP 服务器由 `@deepseek-ai/dsh-mcp-client` 插件管理，配置写在 profile 的 patch 层：

```
Windows: C:\Users\<你>\.dsh\profiles\desktop\cordis.patch.yml
macOS/Linux: ~/.dsh/profiles/desktop/cordis.patch.yml
```

在文件末尾追加一条（注意缩进要和已有的 `- id:` 对齐）：

```yaml
- id: mcp-relay-water-check
  name: '@deepseek-ai/dsh-mcp-client'
  config:
    serverName: relay
    transport: stdio
    command: python
    args:
      - '<本地路径>
    env:
      RELAY_KEY: !!js process.env.RELAY_KEY
      RELAY_BASE_URL: !!js process.env.RELAY_BASE_URL
    toolCallTimeoutMs: 600000
```

三个要点：

1. **`toolCallTimeoutMs` 必须调大。** 默认只有 60 秒，而 `check_relay` 的 `quick` 档要 1–3 分钟、`full` 档 3–5 分钟，不改一定超时。
2. **`serverName` 决定工具前缀。** 这里设 `relay`，模型看到的工具名就是 `mcp__relay__check_relay`。
3. **`env` 用 `!!js process.env.RELAY_KEY`**，不要在 YAML 里写死 Key。前提是先在系统里设好这个环境变量并重启 DSH —— stdio 子进程拿到的是**清洗过的环境**，光靠继承拿不到。

改完重启 DSH。如果起不来，多半是 YAML 缩进或 `!!js` 写错，把它删掉即可恢复。

#### 客户端超时

`full` 档可能跑 3–5 分钟，部分客户端默认超时 60 秒。两个办法：

- 先用 `mode: "meter_only"` 快速筛一遍（20 秒内出结果）
- 服务端已实现 `notifications/progress`，支持进度显示的客户端会一直保持连接

---

## 迁移到新设备的最短路径

1. 把整个 `relay-water-check` 目录拷过去（U 盘 / 网盘 / `scp` / git 都行）
2. 新设备上确认有 Python 3.9+：`python3 -V`
3. 跑 `install.ps1` 或 `install.sh`，或者直接把目录丢进上表对应位置
4. 完事 —— 没有 pip install，没有 venv，没有配置文件

方式 A 也需要**整个 `scripts/` 目录**（23 个模块），只是不需要 `SKILL.md`。
少了 `SKILL.md` 就没有「agent 自动发现 + 判读规则」，检测本身照常工作。

---

## 跨平台注意事项

| 项 | 说明 |
|---|---|
| **Python 版本** | 3.9 及以上。脚本用了 `from __future__ import annotations`，3.9 也能跑 |
| **依赖** | 无。只用 `urllib` / `json` / `ssl` / `hashlib` / `base64` / `random` / `re` |
| **Windows 控制台** | 老式 GBK 控制台如果出现乱码，加 `--ascii` |
| **代理** | 走系统 `HTTP_PROXY` / `HTTPS_PROXY`，`urllib` 默认行为 |
| **自签证书** | 默认严格校验 SSL；内网自签站点需要先导入 CA，脚本不提供 `--insecure`（避免误连中间人） |

---

## 隐私保证（迁移后依然成立）

- Key 只从 `RELAY_KEY` 环境变量 / `--key-stdin` / `--key-file` 读，**不接受 `--key` 参数**
- 所有输出（终端 + `--out` 报告 + `--json`）都过同一个脱敏器，Key 与 base_url 一律变 `<REDACTED>`
- 不写配置文件、不写缓存、不写历史、无遥测
- 进程退出后 Key 从内存消失

换设备时**不需要搬运任何凭据**——每个新环境自己设一次 `RELAY_KEY` 就行。

---

## 校验完整性

如果你从别人那里拿到这个包，先看一眼脚本有没有被动过：

```bash
# 检查有没有可疑的外发请求
grep -nE "requests\.|http[s]?://[^\"']*" scripts/relay_probe.py | head
# 正常只应看到 base_url 拼接，不应有任何写死的第三方域名
```

脚本全文 45 KB，没有混淆、没有打包、没有 `exec`/`eval`，可以直接读。

探针模块：`rp_probe_base.py`（公用状态）、`rp_probe_protocol.py`（协议）、`rp_probe_alias.py`（型号对照）、`rp_probe_leak.py`（身份采样）、`rp_probe_claude.py`（缓存与签名）、`rp_probe_meter.py`（计量）、`rp_probe_judge.py`（判读）。
