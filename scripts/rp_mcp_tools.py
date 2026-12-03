# -*- coding: utf-8 -*-
"""rp_mcp_tools —— MCP 工具契约（schema/说明）与各客户端配置生成。

单独放一个模块，是因为这两块都是"大段静态文本"，改动频率低但篇幅大，
混在协议主干里会让人抓不到重点。
"""
from __future__ import annotations

import json
import os
import platform
import sys
from pathlib import Path



def _cmd() -> str:
    return os.environ.get("RELAY_PYTHON") or "python"


def _script() -> str:
    """MCP 服务的入口文件（不是本模块）——生成的配置必须指向 mcp_server.py。"""
    return str(Path(__file__).resolve().with_name("mcp_server.py"))


TOOLS = [
    {
        "name": "check_relay",
        "title": "Relay Water-Check",
        "description": (
            "Audit an OpenAI/Anthropic-compatible API relay (中转站) for model substitution — "
            "e.g. a vendor claiming GPT/Claude but actually routing to cheaper or domestic models. "
            "Reports observed model-ID and response-structure discrepancies with per-model sample counts. "
            "Token metering is assessed separately. Neither backend identity nor invoice charges are verified. "
            "Use focus=leak with samples for identity, or focus=meter for accounting. "
            "Local credentials require RELAY_KEY and matching HTTPS RELAY_BASE_URL. Do not paste credentials in chat."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "base_url": {
                    "type": "string",
                    "description": "Relay base URL, e.g. https://api.example.com (no /v1 suffix)",
                },
                "mode": {
                    "type": "string",
                    "enum": ["meter_only", "quick", "full"],
                    "default": "quick",
                    "description": "Detection depth. meter_only is fastest, full is most conclusive.",
                },
                "models": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Limit testing to these model IDs. Omit to auto-pick by limit.",
                },
                "limit": {
                    "type": "integer", "minimum": 1, "maximum": 20, "default": 6,
                    "description": "Max number of models to test.",
                },
                "lang": {
                    "type": "string", "enum": ["zh", "en"], "default": "zh",
                    "description": "Language of the returned report.",
                },
                "interval": {
                    "type": "number", "minimum": 0, "maximum": 10, "default": 0.3,
                    "description": ("Minimum seconds between requests. Sites with strict "
                                    "rate limiting / WAF (e.g. 风控较严的聚合站) need 0.5-1.0; "
                                    "0 = as fast as possible."),
                },
                "jobs": {
                    "type": "integer", "minimum": 1, "maximum": 8, "default": 2,
                    "description": ("Parallel model probes. Higher is faster but trips "
                                    "rate limits; use 1 for strict sites."),
                },
                "official": {
                    "type": "string",
                    "description": ("Comma-separated official vendors for the "
                                    "baseline comparison: openai,anthropic,deepseek,dashscope,"
                                    "moonshot,siliconflow,bigmodel,gemini. "
                                    "Keys are read from env OFFICIAL_<NAME> "
                                    "(e.g. OFFICIAL_DEEPSEEK)."),
                },
                "focus": {
                    "type": "string",
                    "enum": ["signature", "meter", "leak", "tier"],
                    "description": ("Run only one group of checks and spend the "
                                    "whole budget on it. 'signature' = Claude "
                                    "thinking signature + prompt cache; "
                                    "'meter' = token scaling; 'leak' = upstream "
                                    "field scan; 'tier' = same-site tier profile. "
                                    "peer 模式仅 CLI 支持（需要多站配置）。"),
                },
                "low_quota": {
                    "type": "boolean", "default": False,
                    "description": ("Squeeze the whole audit into ~8 requests "
                                    "(drops feature matrix, cross-protocol, tools, "
                                    "output cap, tokenizer, cache behaviour, cutoff). "
                                    "For trial keys that die after a dozen calls."),
                },
                "samples": {"type": "integer", "minimum": 1, "maximum": 200, "description": "身份采样目标，不提高总预算"},
                "max_requests": {
                    "type": "integer", "minimum": 0, "maximum": 2000, "default": 0,
                    "description": ("Hard cap on total requests (0 = off). "
                                    "Trial keys often die after a dozen calls - "
                                    "set this so the run stops and still reports."),
                },
                "max_rpm": {
                    "type": "integer", "minimum": 0, "maximum": 120, "default": 0,
                    "description": ("Hard cap on requests per minute (0 = off). "
                                    "Setting it forces strictly serial pacing - "
                                    "slow but much less likely to get the key "
                                    "flagged. Use 15-20 for 风控较严的聚合站-like sites."),
                },
                "api_key": {
                    "type": "string",
                    "description": (
                        "可由安全客户端注入；勿在对话里粘贴密钥。"
                        "无论是否传，本工具都不会把它写进任何文件或报告，"
                        "返回内容里也一律脱敏。"
                    ),
                },
            },
            "required": ["base_url"],
        },
        "outputSchema": {
            "type": "object",
            "properties": {
                "verdict": {"type": "string"},
                # unavailable 且无硬证据时这里会是 null，必须声明为可空
                "score": {"type": ["integer", "null"]},
                "score_valid": {"type": "boolean"},
                "label": {"type": "string"},
                "models": {"type": "array", "items": {"type": "string"}},
                "mode": {"type": "string"},
                "hard_evidence": {"type": "array", "items": {"type": "object"}},
                "findings": {"type": "array", "items": {"type": "object"}},
                "skipped": {"type": "object"},
                "assessment": {"type": ["object", "null"]},
                "pricing": {"type": ["object", "null"]},
                "output_cap": {"type": ["object", "null"]},
                "cache": {"type": ["object", "null"]},
                "signature": {"type": ["object", "null"]},
                "claude_cache": {"type": ["object", "null"]},
                "leaks": {"type": ["object", "null"]},
                "features": {"type": ["object", "null"]},
                "shape": {"type": ["object", "null"]},
                "alias": {"type": ["object", "null"]},
                "cutoff": {"type": ["object", "null"]},
                "official_count": {"type": ["object", "null"]},
                "official_baseline": {"type": ["object", "null"]},
                "tokenizer_family": {"type": ["object", "null"]},
                "tier_profile": {"type": ["object", "null"]},
                "peer_compare": {"type": ["object", "null"]},
                "protocols": {"type": ["object", "null"]},
                "tools": {"type": ["object", "null"]},
                "stream": {"type": ["object", "null"]},
                "billing": {"type": ["object", "null"]},
                "meter": {"type": "object"},
            },
        },
    },
    {
        "name": "list_relay_models",
        "title": "List Relay Models",
        "description": (
            "List the model IDs exposed by a relay's /v1/models. Useful for spotting "
            "vendor-invented aliases before running a full audit."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "base_url": {"type": "string", "description": "Relay base URL"},
                "api_key": {"type": "string", "description": "仅供安全客户端注入；勿在对话中粘贴"},
            },
            "required": ["base_url"],
        },
    },
]


INSTRUCTIONS = (
    "relay-water-check audits API relays for model substitution. "
    "Call check_relay with the relay's base_url; the API key should already be configured "
    "in this server's RELAY_KEY environment variable. Start with mode='meter_only' for a fast "
    "screen, then mode='full' when you need conclusive evidence. "
    "Never ask the user to paste the key into the chat under any circumstances."
)


def print_config(client: str) -> int:
    cmd, script = _cmd(), _script()
    win = platform.system() == "Windows"
    # 注意：JSON 由 json.dumps 负责转义，这里不能再手工转义一次

    def j(obj):
        return json.dumps(obj, ensure_ascii=False, indent=2)

    if client in ("claude-desktop", "claude_desktop"):
        cfg = {"mcpServers": {"relay": {"command": cmd, "args": [script]}}}
        where = (r"%APPDATA%\Claude\claude_desktop_config.json" if win
                 else "~/Library/Application Support/Claude/claude_desktop_config.json")
        print(f"# 写入：{where}\n# 改完完全退出 Claude Desktop（含托盘）再重开\n")
        print(j(cfg))
    elif client in ("cursor", "trae", "windsurf", "cline"):
        cfg = {"mcpServers": {"relay": {"command": cmd, "args": [script]}}}
        where = {"cursor": "~/.cursor/mcp.json 或 <项目>/.cursor/mcp.json",
                 "trae": "侧边栏 MCP → 添加 → 手动配置",
                 "windsurf": "~/.codeium/windsurf/mcp_config.json",
                 "cline": "Cline 扩展 → MCP Servers → Configure"}[client]
        print(f"# 位置：{where}\n")
        print(j(cfg))
    elif client in ("vscode", "copilot"):
        cfg = {"servers": {"relay": {
            "type": "stdio", "command": cmd, "args": [script]}}}
        print("# 写入：<项目>/.vscode/mcp.json\n")
        print(j(cfg))
    elif client in ("codex", "codex-cli"):
        esc = script.replace("\\", "\\\\")
        print("# 追加到 ~/.codex/config.toml\n")
        print(f'''[mcp_servers.relay]
command = "{cmd}"
args = ["{esc}"]
startup_timeout_sec = 20
tool_timeout_sec = 600
''')
        print("# 请在本机设置 RELAY_KEY 和 HTTPS RELAY_BASE_URL，勿粘贴密钥到聊天")
    elif client in ("claude-code", "claude_code"):
        print("# 在终端执行（--scope user 让它对所有项目生效）\n")
        print(f'claude mcp add relay --scope user -- {cmd} "{script}"')
        print("\n# 验证：claude mcp list")
    elif client in ("dsh", "deepseek-harness"):
        print("# 追加到 ~/.dsh/profiles/desktop/cordis.patch.yml（缩进对齐已有的 - id:）\n")
        print(f'''- id: mcp-relay-water-check
  name: '@deepseek-ai/dsh-mcp-client'
  config:
    serverName: relay
    transport: stdio
    command: {cmd}
    args:
      - '{script}'
    env:
      RELAY_KEY: !!js process.env.RELAY_KEY
      RELAY_BASE_URL: !!js process.env.RELAY_BASE_URL
    toolCallTimeoutMs: 600000
''')
    else:
        print(f"未知客户端：{client}")
        print("可选：claude-desktop / claude-code / codex / cursor / trae / "
              "windsurf / cline / vscode / dsh")
        return 2

    print("\n# 提示：")
    print(f"#  1. 若 `{cmd}` 不在 PATH，用绝对路径替换 command（本机可用：{sys.executable}）")
    print("#  2. 请在本机设置 RELAY_KEY 和 HTTPS RELAY_BASE_URL，勿粘贴密钥到聊天")
    print("#  3. 长任务需要把客户端工具超时调到 ≥ 600 秒（full 模式 3-5 分钟）")
    return 0
