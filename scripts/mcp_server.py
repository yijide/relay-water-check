#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
mcp_server.py — relay-water-check 的 MCP 服务端（stdio，零依赖）

把中转站掺水检测封装成 MCP 工具，供 Claude Desktop / Claude Code / Codex /
Cursor / Trae / Windsurf / VS Code / DeepSeek Harness 等客户端调用。

传输：stdin/stdout，每行一个 JSON-RPC 2.0 消息（UTF-8）
业务日志一律走 stderr，绝不污染 stdout。

隐私：
  * API Key 优先从服务进程环境变量 RELAY_KEY 读取，这样它不会出现在
    客户端的工具调用参数里（也就不会进客户端日志）。
  * 也接受 api_key 参数，但会在结果里提示风险。
  * 所有返回文本都过脱敏器：Key 与 base_url 一律变 <REDACTED>。
  * 不写任何文件、不落盘、无遥测。

用法：
  python mcp_server.py                     # 作为 MCP 服务运行（stdio）
  python mcp_server.py --print-config codex # 打印某客户端的配置片段
  python mcp_server.py --selftest           # 自检：握手 + tools/list
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import sys
import threading
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True  # 不在用户磁盘上留 __pycache__
import relay_probe as rp
from rp_plan import build_plan, execute, select_models, set_samples
from rp_mcp_report import summarize       # noqa: E402
from rp_mcp_tools import (                # noqa: E402
    INSTRUCTIONS, TOOLS, _cmd, _script, print_config)  # noqa: E402

SERVER_NAME = "relay-water-check"
SERVER_VERSION = "1.54.1"

# 服务器自己支持的协议版本，按新到旧排列；首个是首选版本
SUPPORTED_PROTOCOLS = ["2026-07-28", "2025-06-18", "2025-03-26", "2024-11-05"]
PREFERRED_PROTOCOL = SUPPORTED_PROTOCOLS[0]

# JSON-RPC / MCP 错误码
ERR_PARSE = -32700
ERR_INVALID_REQUEST = -32600
ERR_METHOD_NOT_FOUND = -32601
ERR_INVALID_PARAMS = -32602
ERR_INTERNAL = -32603
ERR_NOT_INITIALIZED = -32002
ERR_CANCELLED = -32800

OUT = sys.stdout.buffer
WRITE_LOCK = threading.Lock()
LOG_LEVEL = "info"
_LEVELS = {"debug": 10, "info": 20, "notice": 25, "warning": 30, "error": 40}


def send(msg: dict) -> None:
    data = json.dumps(msg, ensure_ascii=False).encode("utf-8")
    with WRITE_LOCK:
        OUT.write(data + b"\n")
        OUT.flush()


def send_result(msg_id, result) -> None:
    send({"jsonrpc": "2.0", "id": msg_id, "result": result})


def send_error(msg_id, code: int, message: str, data=None) -> None:
    err = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    send({"jsonrpc": "2.0", "id": msg_id, "error": err})


def notify(method: str, params: dict) -> None:
    send({"jsonrpc": "2.0", "method": method, "params": params})


def send_progress(token, current: int, total: int, message: str) -> None:
    if token is None:
        return
    notify("notifications/progress", {"progressToken": token, "progress": current,
                                      "total": total, "message": message})


def log(msg: str, level: str = "info") -> None:
    if _LEVELS.get(level, 20) < _LEVELS.get(LOG_LEVEL, 20):
        return
    sys.stderr.write(rp.SecretBox.scrub(str(msg)) + "\n")
    sys.stderr.flush()


# ---------------------------------------------------------------------------
# 工具定义（描述用英文，模型跨语种都能理解；报告语言由 lang 参数控制）
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# 业务
# ---------------------------------------------------------------------------

def resolve_key(args: dict) -> tuple[str | None, str | None]:
    from rp_transport import origin
    env_key = os.environ.get('RELAY_KEY')
    key_file = os.environ.get('RELAY_KEY_FILE')
    arg = (args.get('api_key') or '').strip()
    if env_key or key_file:
        bound = os.environ.get('RELAY_BASE_URL')
        target = origin(args.get('base_url') or '')
        if not bound or target[0] != 'https' or target != origin(bound):
            raise ValueError('本机凭据需要匹配的 HTTPS RELAY_BASE_URL；未发送请求')
        if not env_key:
            with open(key_file, encoding='utf8') as f:
                env_key = f.readline().strip()
        if arg and env_key != arg:
            raise ValueError('凭据冲突；未发送请求')
        return env_key, None
    return (arg, '工具参数可能进入客户端日志，请优先使用本机凭据配置。') if arg else (None,None)


def _normalize_base(raw: str) -> str:
    base = (raw or "").strip()
    if not base:
        raise ValueError("base_url 必填")
    if not base.lower().startswith(("http://", "https://")):
        raise ValueError("base_url 必须以 http:// 或 https:// 开头")
    # 用户常把完整接口地址粘进来（https://x.com/v1），归一成站点根
    return rp.normalize_base(base)


def run_check(args: dict, progress_token=None, cancel=None) -> tuple[str, dict]:
    base = _normalize_base(args.get("base_url"))
    rp.SecretBox.add(base)

    key, warn = resolve_key(args)
    if not key:
        raise ValueError("请在本机配置 RELAY_KEY 和 RELAY_BASE_URL，不要向对话发送密钥。")
    rp.SecretBox.add(key)

    mode = (args.get("mode") or "quick").lower()
    if mode not in ("meter_only", "quick", "full"):
        mode = "quick"
    lang = (args.get("lang") or "zh").lower()
    limit = int(args.get("limit") or 6)
    want_models = args.get("models") or []

    delay = float(args.get("interval",
                           os.environ.get("RELAY_DELAY", "0")) or 0)
    http = rp.Http(base, key, timeout=150, min_interval=delay)
    # 模型之间互相独立，并发能显著缩短检测时间；遇到限流可用 RELAY_JOBS=1 关掉
    jobs = int(args.get("jobs", os.environ.get("RELAY_JOBS", "2")) or 2)
    jobs = max(1, min(8, jobs))
    http.max_rpm = max(0, int(args.get("max_rpm") or 0))
    http.max_requests = max(0, int(args.get("max_requests") or 0))
    if http.max_rpm > 0 and jobs > 1:
        # 并发才是封号主因：MCP 侧也必须降到单线程
        jobs = 1
    # 阶段计划：与 CLI 完全同一份
    focus = args.get("focus") or None
    low_quota = bool(args.get("low_quota"))
    plan = build_plan(mode, focus=focus, low_quota=low_quota)
    set_samples(plan, args.get("samples"))
    if focus == "signature":
        mode = "full"
    if plan["limit"]:
        limit = plan["limit"]
    if plan["max_requests"] and not http.max_requests:
        http.max_requests = plan["max_requests"]

    probe = rp.Probe(http, [], limit, False, full=(mode == "full"),
                     cancel=(lambda: bool(cancel and cancel.is_set())),
                     jobs=jobs)
    probe.focus = focus
    probe.low_quota = low_quota
    probe.plan = plan
    off = args.get("official") or ""
    if off:
        names = [x.strip().lower() for x in str(off).split(",") if x.strip()]
        probe.official = names
        for nm in names:
            v = args.get(f"official_key_{nm}") or os.environ.get(
                "OFFICIAL_" + nm.upper())
            if v:
                probe.official_keys[nm] = v

    def stage(fn, label, default=None):
        """跑一个阶段；遇到 RelayDown 就记下来并继续，保住已得结果。

        --focus 指定的模式下，其余阶段直接跳过，把预算留给目标检查。
        """
        try:
            return fn()
        except rp.RelayDown as e:
            probe.interrupted = True
            probe.skip(label, e.reason)
            return {} if default is None else default
        except rp.Cancelled:
            raise
        except Exception as e:      # 未预期异常也不该让整次调用变成 isError
            probe.skip(label, f"未预期异常：{type(e).__name__}: {e}")
            return {} if default is None else default

    steps = 16 if mode == "full" else (2 if mode == "meter_only" else 13)
    done = [0]

    def tick(name):
        done[0] += 1
        send_progress(progress_token, done[0], steps, name)

    buf = _StringIO()
    real_stdout = sys.stdout
    sys.stdout = buf
    try:
        ids = probe.s1_models()
        tick("models")
        catalog = list(ids)
        if want_models and ids:
            ids = [m for m in ids if m in want_models] or list(want_models)
        select_models(probe, ids, limit)
        result = {"version": rp.VERSION, "models": probe.models, "catalog_models": catalog, "mode": mode}
        runnable = bool(probe.models)
        if runnable and mode != "meter_only":
            try:
                result["protocol"] = probe.s2_protocol()
            except rp.RelayDown as e:
                runnable = False
                probe.interrupted = True
                probe.add("fail", "RELAY_DOWN",
                          e.reason + "：" + "；".join(e.errors[:3]))
                result["protocol"] = {}
                probe.skip("协议端点探测", e.reason)
            tick("protocol")

        if runnable:
            execute(probe, result, stage, full=mode == 'full', meter_only=mode == 'meter_only')
        probe.relative_judgement()
        result["findings"] = probe.findings
        result["skipped"] = dict(getattr(probe, "skipped", {}) or {})
        result["score"] = probe.score()
        result["assessment"] = probe.assessment()
        result["http"] = dict(http.stats)
    finally:
        sys.stdout = real_stdout
        sys.stderr.write(rp.SecretBox.scrub(buf.getvalue()))

    text = summarize(result, lang)
    if warn:
        text += f"\n\n> ⚠ {warn}"

    structured = {
        "verdict": result["score"].get("verdict"),
        "label": result["score"].get("label"),
        "score": (None if result["score"].get("verdict") == "unavailable"
                  and not result["score"].get("hard_evidence")
                  else result["score"].get("score")),
        "score_valid": not (result["score"].get("verdict") == "unavailable"
                            and not result["score"].get("hard_evidence")),
        "models": result["models"], "catalog_models": catalog, "protocol": result.get("protocol"),
        "mode": mode,
        "hard_evidence": result["score"].get("hard_evidence") or [],
        "findings": [{"level": f["level"], "model": f["model"],
                      "code": f["code"], "detail": f["detail"],
                      "confidence": f.get("confidence", "medium")}
                     for f in result["findings"]],
        "skipped": result.get("skipped") or {},
        "signature": result.get("signature") or None,
        "claude_cache": result.get("claude_cache") or None,
        "leaks": result.get("leaks") or None,
        "features": result.get("features") or None,
        "shape": result.get("shape") or None,
        "alias": result.get("alias") or None,
        "cutoff": result.get("cutoff") or None,
        "official_count": result.get("official_count") or None,
        "official_baseline": result.get("official_baseline") or None,
        "tokenizer_family": result.get("tokenizer_family") or None,
        "tier_profile": result.get("tier_profile") or None,
        "peer_compare": result.get("peer_compare") or None,
        "pricing": result.get("pricing") or None,
        "output_cap": result.get("output_cap") or None,
        "cache": result.get("cache") or None,
        "meter": {m: [v.get("tokens") for v in vals if isinstance(v, dict)]
                  for m, vals in (result.get("meter") or {}).items()
                  if isinstance(vals, list)},
        "assessment": result.get("assessment"),
        "billing": result.get("tokenizer") or None,
        "protocols": result.get("protocols") or None,
        "tools": result.get("tools") or None,
        "stream": result.get("stream") or None,
    }
    return text, structured


class _StringIO:
    """极简 stdout 替身，避免 import io 又被 rp 影响。"""

    def __init__(self):
        self.buf = []

    def write(self, s):
        self.buf.append(s)
        return len(s)

    def flush(self):
        pass

    def getvalue(self):
        return "".join(self.buf)


def run_list_models(args: dict) -> tuple[str, dict]:
    base = _normalize_base(args.get("base_url"))
    rp.SecretBox.add(base)
    key, _ = resolve_key(args)
    if not key:
        raise ValueError("请在本机配置 RELAY_KEY 和 RELAY_BASE_URL，不要向对话发送密钥。")
    rp.SecretBox.add(key)

    http = rp.Http(base, key, timeout=60)
    res = http.get("/v1/models")
    if res["status"] != 200:
        raise RuntimeError(f"/v1/models 返回 {res['status']}：{res['error']}")
    body = rp.as_json(res)
    data = body.get("data") or body.get("models") or []
    ids = []
    for m in data:
        if isinstance(m, dict):
            ids.append(m.get("id") or m.get("name") or "")
        elif isinstance(m, str):
            ids.append(m)
    ids = [i for i in ids if i]
    if not ids:
        return "（模型列表为空或格式无法识别）", {"models": []}
    text = "## 模型目录\n\n共 %d 个：\n\n" % len(ids) + "\n".join(f"- `{i}`" for i in ids)
    return rp.SecretBox.scrub(text), {"models": ids}


# ---------------------------------------------------------------------------
# 请求分发
# ---------------------------------------------------------------------------

CALLS: dict[object, threading.Event] = {}
CALLS_LOCK = threading.Lock()
CLIENT_PROTOCOL = None


def _negociate_protocol(requested: str | None) -> str:
    """按 MCP 规范：支持客户端版本就用它，否则回我们首选版本。"""
    if requested and requested in SUPPORTED_PROTOCOLS:
        return requested
    return PREFERRED_PROTOCOL


def handle_initialize(msg_id, params):
    global CLIENT_PROTOCOL
    requested = params.get("protocolVersion")
    chosen = _negociate_protocol(requested)
    CLIENT_PROTOCOL = chosen
    if requested and requested not in SUPPORTED_PROTOCOLS:
        log(f"客户端协议 {requested!r} 不受支持，回退到 {chosen}", "warning")
    send_result(msg_id, {
        "protocolVersion": chosen,
        "capabilities": {
            "tools": {"listChanged": False},
            "logging": {},
        },
        "serverInfo": {
            "name": SERVER_NAME,
            "version": SERVER_VERSION,
        },
        "instructions": INSTRUCTIONS,
    })


def _tool_worker(msg_id, name, args, token, cancel_event):
    try:
        if name == "check_relay":
            text, structured = run_check(args, token, cancel_event)
        elif name == "list_relay_models":
            text, structured = run_list_models(args)
        else:
            send_result(msg_id, {"content": [{"type": "text", "text": f"未知工具：{name}"}],
                                 "isError": True})
            return
        if cancel_event.is_set():
            send_error(msg_id, ERR_CANCELLED, "Request cancelled")
            return
        send_result(msg_id, {
            "content": [{"type": "text", "text": text}],
            "structuredContent": structured,
            "isError": False,
        })
    except rp.Cancelled:
        send_error(msg_id, ERR_CANCELLED, "Request cancelled")
    except Exception as e:
        detail = rp.SecretBox.scrub(f"{type(e).__name__}: {e}")
        log("tool error: " + detail + "\n" + traceback.format_exc(), "error")
        send_result(msg_id, {"content": [{"type": "text", "text": f"检测失败：{detail}"}],
                             "isError": True})
    finally:
        with CALLS_LOCK:
            CALLS.pop(msg_id, None)


def handle(msg: dict) -> None:
    method = msg.get("method")
    msg_id = msg.get("id")
    params = msg.get("params") or {}

    if method == "initialize":
        handle_initialize(msg_id, params)
        return

    if method in ("notifications/initialized", "initialized"):
        return

    if method == "notifications/cancelled":
        rid = params.get("requestId")
        with CALLS_LOCK:
            ev = CALLS.get(rid)
        if ev:
            ev.set()
            log(f"已请求取消 {rid}", "debug")
        if msg_id is not None:  # 规范里这是通知；万一客户端带 id 也要回包
            send_result(msg_id, {})
        return

    if method == "ping":
        send_result(msg_id, {})
        return

    if method == "logging/setLevel":
        global LOG_LEVEL
        lvl = str(params.get("level") or "info").lower()
        if lvl in _LEVELS:
            LOG_LEVEL = lvl
        send_result(msg_id, {})
        return

    if method == "tools/list":
        send_result(msg_id, {"tools": TOOLS})
        return

    if method == "resources/list":
        send_result(msg_id, {"resources": []})
        return

    if method == "prompts/list":
        send_result(msg_id, {"prompts": []})
        return

    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        token = (params.get("_meta") or {}).get("progressToken")
        ev = threading.Event()
        with CALLS_LOCK:
            CALLS[msg_id] = ev
        t = threading.Thread(target=_tool_worker,
                             args=(msg_id, name, args, token, ev), daemon=True)
        t.start()
        return

    if msg_id is not None:
        send_error(msg_id, ERR_METHOD_NOT_FOUND, f"未实现的方法：{method}")


def serve() -> int:
    log(f"{SERVER_NAME} v{SERVER_VERSION} 已启动（stdio，支持协议 "
        f"{', '.join(SUPPORTED_PROTOCOLS)}）")
    if not os.environ.get("RELAY_KEY"):
        log("请在本机配置凭据及匹配的 HTTPS RELAY_BASE_URL。")

    for raw in sys.stdin.buffer:
        line = raw.decode("utf-8", "replace").strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            send_error(None, ERR_PARSE, "无法解析的 JSON")
            continue
        try:
            handle(msg)
        except Exception:
            log("处理消息异常:\n" + traceback.format_exc(), "error")
            if isinstance(msg, dict) and msg.get("id") is not None:
                send_error(msg["id"], ERR_INTERNAL, "内部错误")

    # stdin 关闭后不能立刻退出：还有工具调用在工作线程里跑，
    # 必须等它们把响应写完，否则客户端永远收不到结果。
    drain_deadline = time.time() + 900
    while True:
        with CALLS_LOCK:
            pending = len(CALLS)
        if pending == 0 or time.time() > drain_deadline:
            break
        time.sleep(0.05)
    if pending:
        log(f"仍有 {pending} 个调用未完成，强制退出", "warning")
    return 0


# ---------------------------------------------------------------------------
# 配置生成
# ---------------------------------------------------------------------------

def selftest() -> int:
    print(f"{SERVER_NAME} v{SERVER_VERSION}")
    print(f"  python      : {sys.version.split()[0]}")
    print(f"  script      : {_script()}")
    print(f"  protocols   : {', '.join(SUPPORTED_PROTOCOLS)}")
    print(f"  tools       : {', '.join(t['name'] for t in TOOLS)}")
    ok = True
    for t in TOOLS:
        if "inputSchema" not in t:
            print(f"  ✗ {t['name']} 缺 inputSchema")
            ok = False
    # 协议协商
    for req in SUPPORTED_PROTOCOLS + ["1999-01-01", None]:
        got = _negociate_protocol(req)
        exp = req if req in SUPPORTED_PROTOCOLS else PREFERRED_PROTOCOL
        if got != exp:
            print(f"  ✗ 协议协商 {req} -> {got}，期望 {exp}")
            ok = False
    print("  " + ("✓ 自检通过" if ok else "✗ 自检失败"))
    return 0 if ok else 1


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="relay-water-check MCP server")
    ap.add_argument("--print-config", metavar="CLIENT",
                    help="打印指定客户端的配置片段")
    ap.add_argument("--selftest", action="store_true", help="自检后退出")
    ap.add_argument("--version", action="version", version=f"{SERVER_NAME} {SERVER_VERSION}")
    args = ap.parse_args()
    if args.print_config:
        return print_config(args.print_config.lower())
    if args.selftest:
        return selftest()
    return serve()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
