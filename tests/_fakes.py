# -*- coding: utf-8 -*-
"""共享的测试替身，供 test_cold_paths.py 使用（不改动 test_probe.py）。"""
from __future__ import annotations

import json


class FakeHttp:
    def __init__(self, responses_body=None):
        self.stats = {"ok": 5, "fail": 0, "requests": 0,
                      "retries": 0, "network_errors": 0}
        self.forbidden = 0
        self.net_streak = 0
        self.net_fail_seconds = 0.0
        self.rate_limited = 0
        self.auth_failed = False
        self.network_failures = 0
        self.responses_body = responses_body or {}

    def post(self, path, payload=None, **kw):
        body = self.responses_body.get(
            path, {"usage": {"prompt_tokens": 900, "completion_tokens": 2,
                             "total_tokens": 902}})
        return {"status": 200, "body": json.dumps(body).encode("utf-8"),
                "headers": {}, "dt": 0.01}

    def get(self, path, **kw):
        return {"status": 200, "body": b"{}", "headers": {}, "dt": 0.0}

    def stream(self, *a, **k):
        return {}


class FakeAdapter:
    def __init__(self, handler):
        self.handler = handler
        self.anthropic_unavailable = False

    def _res(self, model, prompt, max_tokens, kind):
        status, body = self.handler(model, prompt, max_tokens, kind)
        return {"status": status,
                "body": json.dumps(body).encode("utf-8") if isinstance(body, dict) else body,
                "headers": {}, "dt": 0.01}

    def openai_chat(self, model, prompt, max_tokens=16, timeout=120, **kw):
        return self._res(model, prompt, max_tokens, "chat")

    def anthropic(self, model, prompt, max_tokens=16, timeout=120, system=None, **kw):
        return self._res(model, prompt, max_tokens, "messages")


def openai_body(prompt_tokens, completion_tokens=2, total=None, cached=0, content="ok"):
    u = {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens,
         "total_tokens": total if total is not None else prompt_tokens + completion_tokens}
    if cached:
        u["prompt_tokens_details"] = {"cached_tokens": cached}
    return {"usage": u,
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": content}}]}


def thinking_body(sig, text="鸡 23 只，兔 12 只"):
    return {"content": [
        {"type": "thinking", "thinking": "设鸡 x 只", "signature": sig},
        {"type": "text", "text": text},
    ], "usage": {"input_tokens": 40, "output_tokens": 20}}
