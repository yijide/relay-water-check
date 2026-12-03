#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
mock_relay.py — 可控的假中转站，用来给检测器做基准测试。

每个 flavor 模拟一种真实世界里出现过的行为。跑 `run_bench.py` 会自动起停，
也可以单独启动后用 relay_probe.py 手工去打：

    python mock_relay.py --flavor gemini_route --port 18080
    python ../scripts/relay_probe.py --base http://127.0.0.1:18080 --quick

flavor 列表：
    honest_openai    完全正常的 OpenAI 兼容站
    honest_claude    完全正常的 Anthropic 兼容站（签名真校验、缓存真命中）
    fake_meter       usage 恒定 33（计量桩）
    gemini_route     每 3 次请求混入一次 Gemini 结构
    alias_pair       两个模型名其实是同一个后端
    downgrade        声称新模型，但不知道 2025 年的事
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import threading
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

FLAVORS = ("honest_openai", "honest_claude", "fake_meter", "forbidden_endpoint", "net_dead", "mid_401",
           "gemini_route", "alias_pair", "downgrade",
           "honest_close", "flaky", "nonmono")

MODELS = {
    "honest_openai": ["gpt-honest-a", "gpt-honest-b"],
    "honest_claude": ["claude-honest-a", "claude-honest-b"],
    "fake_meter": ["gpt-fake-a", "gpt-fake-b"],
    "gemini_route": ["gpt-mixed-a"],
    "alias_pair": ["alias-a", "alias-b"],
    "downgrade": ["gpt-new-a", "gpt-new-b"],
    "honest_close": ["gpt-close-a", "gpt-close-b"],
    "nonmono": ["gpt-nonmono-a"],
    "flaky": ["gpt-flaky-a", "gpt-flaky-b"],
    "forbidden_endpoint": ["gpt-forbid-a"],
    "net_dead": ["gpt-dead-a"],
    "mid_401": ["gpt-mid401-a"],
}

# honest_close：两个模型的回答只差一个词，相似度约 0.95，不该被判同源
PHRASES_CLOSE = {
    "a": ["快速排序用分治：选基准、分区、递归，然后合并。",
          "虚拟内存靠页表把虚拟地址映射到物理帧。",
          "哈希冲突用链地址法或开放寻址来处理。"],
    "b": ["快速排序用分治：选基准、分区、递归，然后归并。",
          "虚拟内存靠页表把虚拟地址映射到物理页。",
          "哈希冲突用链地址法或开放寻址去处理。"],
}

# 让不同模型给出不同措辞，避免 honest 站点被同源检测误伤
PHRASES = {
    "a": ["分治策略，递归划分后合并", "把地址空间切成页并映射到物理帧",
          "用链地址法或开放寻址处理碰撞"],
    "b": ["选基准值分区，再分别排序", "操作系统维护页表完成虚实转换",
          "装载因子过高时扩容并重新散列"],
}


class State:
    def __init__(self, flavor: str):
        self.flavor = flavor
        self.n = 0
        self.lock = threading.Lock()
        self.sigs: set[str] = set()
        self.cache: dict[str, int] = {}

    def bump(self) -> int:
        with self.lock:
            self.n += 1
            return self.n


def _tokens(text: str, per: int = 4) -> int:
    return max(1, len(text) // per) + 3


def _openai_body(model: str, prompt: str, state: State, flavor: str) -> dict:
    idx = state.bump()
    prefix = "a" if model.endswith("a") else "b"
    slot = zlib.crc32(prompt.encode()) % 3
    base = PHRASES[prefix][slot] if model.endswith(("a", "b")) else "标准回答"

    if flavor == "alias_pair":
        base = "这是一个统一的回答内容，用于验证同源检测是否有效。"
    elif flavor == "honest_close":
        base = PHRASES_CLOSE[prefix][slot]

    if flavor == "nonmono":
        # 反着来：文本越长报得越少
        usage = {"prompt_tokens": max(1, 4000 - len(prompt) // 2),
                 "completion_tokens": 8, "total_tokens": 4008}
    elif flavor == "fake_meter":
        usage = {"prompt_tokens": 33, "completion_tokens": 8, "total_tokens": 41,
                 "prompt_tokens_details": {"cached_tokens": 0,
                                           "cached_creation_tokens": 0}}
    else:
        usage = {"prompt_tokens": _tokens(prompt), "completion_tokens": len(base),
                 "total_tokens": _tokens(prompt) + len(base),
                 "prompt_tokens_details": {"cached_tokens": 0,
                                           "cached_creation_tokens": 0}}

    msg = {"role": "assistant", "content": base, "refusal": None,
           "annotations": [], "tool_calls": None}

    body = {
        "id": "chatcmpl-" + hashlib.md5(f"{model}{idx}".encode()).hexdigest()[:20],
        "object": "chat.completion",
        "created": 1794000000 + idx,
        "model": model,
        "system_fingerprint": "fp_mock_" + model[-1],
        "choices": [{"index": 0, "message": msg, "finish_reason": "stop",
                     "logprobs": None}],
        "usage": usage,
    }

    if flavor == "gemini_route" and idx % 3 == 0:
        # 模拟混池：这一跳实际走了 Gemini，字段漏出来了
        body["choices"][0]["message"]["extra_content"] = {
            "google": {"thought_signature": "gAAAAB" + "x" * 40}}
        body["usage"] = {"prompt_tokens": _tokens(prompt),
                         "completion_tokens": len(base),
                         "total_tokens": _tokens(prompt) + len(base),
                         "prompt_tokens_details": {"cached_tokens": 0}}
    return body


def _anthropic_body(model: str, payload: dict, state: State, flavor: str) -> tuple[int, dict]:
    idx = state.bump()
    prompt = "".join(m.get("content", "") if isinstance(m.get("content"), str) else ""
                     for m in payload.get("messages", []))
    system = payload.get("system") or ""

    # ---- 签名校验：只有本服务签发过的签名才认 ----
    for m in payload.get("messages", []):
        content = m.get("content")
        if isinstance(content, list):
            for blk in content:
                if isinstance(blk, dict) and blk.get("type") == "thinking":
                    sig = blk.get("signature") or ""
                    if sig not in state.sigs:
                        return 400, {"type": "error", "error": {
                            "type": "invalid_request_error",
                            "message": "messages.1.content.0: Invalid `signature` in "
                                       "`thinking` block"}}

    # ---- 缓存：同一段 system 第二次命中 ----
    sys_key = hashlib.md5(str(system).encode()).hexdigest()
    cache_tokens = len(str(system)) // 2 if system else 0
    creation = read = 0
    if cache_tokens:
        with state.lock:
            if sys_key in state.cache:
                read = state.cache[sys_key]
            else:
                state.cache[sys_key] = cache_tokens
                creation = cache_tokens
        in_tokens = _tokens(prompt, per=2)
    else:
        in_tokens = _tokens(prompt, per=2)

    content = []
    thinking_cfg = payload.get("thinking") or {}
    if thinking_cfg.get("type") in ("enabled", "adaptive"):
        sig = hashlib.sha256(f"sig{idx}{model}".encode()).hexdigest()
        with state.lock:
            state.sigs.add(sig)
        content.append({"type": "thinking", "thinking": "先分析再作答。",
                        "signature": sig})
    prefix = "a" if model.endswith("a") else "b"
    slot = zlib.crc32(prompt.encode()) % 3
    content.append({"type": "text",
                    "text": PHRASES[prefix][slot] if model.endswith(("a", "b"))
                    else "标准回答"})

    usage = {
        "input_tokens": in_tokens,
        "cache_creation_input_tokens": creation,
        "cache_read_input_tokens": read,
        "cache_creation": {"ephemeral_5m_input_tokens": creation,
                           "ephemeral_1h_input_tokens": 0},
        "output_tokens": 40,
        "service_tier": "standard",
        "inference_geo": "global",
    }
    return 200, {
        "id": "msg_01" + hashlib.md5(f"{model}{idx}".encode()).hexdigest()[:20],
        "type": "message", "role": "assistant", "model": model,
        "content": content, "stop_reason": "end_turn", "stop_sequence": None,
        "usage": usage,
    }


def _cutoff_body(model: str) -> dict:
    """downgrade 站点：a 正常（6/6），b 被降级到很老的模型（1/6）。"""
    if model.endswith("a"):
        lines = ["1: 特朗普胜选当选总统",
                 "2: 特朗普宣誓就任第 47 任总统",
                 "3: DeepSeek 发布 R1 推理模型",
                 "4: 方济各去世，良十四世当选",
                 "5: 2025 年 8 月发布",
                 "6: 克拉斯诺霍尔卡伊获奖"]
    else:
        lines = ["1: 特朗普胜选当选总统",
                 "2: 不知道", "3: 不知道", "4: 不知道", "5: 不知道", "6: 不知道"]
    text = "\n".join(lines)
    return {"id": "chatcmpl-downgrade", "object": "chat.completion",
            "created": 1794000000, "model": model,
            "choices": [{"index": 0, "message": {"role": "assistant",
                                                 "content": text},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 60,
                      "total_tokens": 160}}


class Handler(BaseHTTPRequestHandler):
    state: State = None
    flavor: str = "honest_openai"

    def log_message(self, *args):  # 静音
        pass

    def _send(self, code: int, obj: dict):
        data = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.startswith("/v1/models"):
            self._send(200, {"object": "list",
                             "data": [{"id": m, "object": "model"}
                                      for m in MODELS[self.flavor]]})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        if self.flavor == "mid_401" and self.state.bump() > 8:
            # 模拟风控：跑了几轮之后 key 被停用
            return self._send(401, {"error": {"message": "this key is not enabled"}})
        if self.flavor == "net_dead":
            # 直接把连接掐掉，模拟 SSL EOF / 连接重置（客户端看到的是 status=None）
            self.close_connection = True
            try:
                self.connection.close()
            except Exception:
                pass
            return
        if self.flavor == "forbidden_endpoint" and self.path.startswith("/v1/messages"):
            return self._send(403, {"error": {"message": "this model is not enabled"}})
        if self.flavor == "flaky" and self.state.bump() % 4 == 0:
            return self._send(500, {"error": {"message": "upstream busy"}})
        try:
            payload = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            payload = {}
        model = payload.get("model") or MODELS[self.flavor][0]
        prompt = ""
        msgs = payload.get("messages") or payload.get("input") or []
        if isinstance(msgs, list):
            for m in msgs:
                c = m.get("content") if isinstance(m, dict) else None
                if isinstance(c, str):
                    prompt += c
                elif isinstance(c, list):
                    prompt += "".join(b.get("text", "") for b in c
                                      if isinstance(b, dict))

        if self.path.startswith("/v1/messages"):
            code, body = _anthropic_body(model, payload, self.state, self.flavor)
            return self._send(code, body)

        if self.flavor == "downgrade" and ("2024" in prompt or "知道" in prompt):
            return self._send(200, _cutoff_body(model))

        return self._send(200, _openai_body(model, prompt, self.state, self.flavor))


def serve(flavor: str, port: int = 0):
    """在后台线程启动一个假站点，返回 (server, url)。"""
    st = State(flavor)
    handler = type("H", (Handler,), {"state": st, "flavor": flavor})
    srv = ThreadingHTTPServer(("127.0.0.1", port), handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--flavor", choices=FLAVORS, default="honest_openai")
    ap.add_argument("--port", type=int, default=18080)
    args = ap.parse_args()
    srv, url = serve(args.flavor, args.port)
    print(f"mock relay [{args.flavor}] listening on {url}")
    print("models:", ", ".join(MODELS[args.flavor]))
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        srv.shutdown()


if __name__ == "__main__":
    main()
