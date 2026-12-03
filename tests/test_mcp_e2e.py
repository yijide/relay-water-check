# -*- coding: utf-8 -*-
"""MCP 编排层端到端：真的起一个 stdio 服务进程，走完整 JSON-RPC 调用。

单测只覆盖到函数返回值，抓不到"整条调用链产出的结论对不对"。
v1.20 的假阳性（整站不可用却写 🔴）就是这类问题。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "bench"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import mock_relay as mk  # noqa: E402

SERVER = os.path.join(ROOT, "scripts", "mcp_server.py")


def call_tool(url: str, mode: str = "quick", timeout: int = 240) -> dict:
    """起一个 MCP 服务进程，发 initialize + tools/call，返回 tools/call 的 result。"""
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
         "params": {"name": "check_relay",
                    "arguments": {"base_url": url, "api_key": "sk-test",
                                  "mode": mode, "limit": 1, "jobs": 1,
                                  "interval": 0}}},
    ]
    payload = "\n".join(json.dumps(r, ensure_ascii=False) for r in reqs) + "\n"
    proc = subprocess.run([sys.executable, SERVER], input=payload,
                          capture_output=True, text=True, encoding="utf-8",
                          timeout=timeout)
    out = {}
    for line in (proc.stdout or "").splitlines():
        try:
            msg = json.loads(line)
        except Exception:
            continue
        if msg.get("id") == 2:
            out = msg
    return {"msg": out, "stderr": proc.stderr or "", "returncode": proc.returncode}


class TestMcpOrchestration(unittest.TestCase):
    """整站不可用 / 中途 401 / 单端点 403 三种失败场景，结论必须是"没测成"。"""

    @classmethod
    def setUpClass(cls):
        cls._servers = {}

    def _serve(self, flavor):
        if flavor not in self._servers:
            self._servers[flavor] = mk.serve(flavor)
        return self._servers[flavor][1]

    @classmethod
    def tearDownClass(cls):
        for srv, _ in cls._servers.values():
            srv.shutdown()

    def test_relay_down_is_unavailable(self):
        res = call_tool(self._serve("net_dead"))
        self.assertNotIn("Traceback", res["stderr"])
        msg = res["msg"]
        self.assertTrue(msg, "没有收到 tools/call 的响应")
        self.assertFalse(msg["result"].get("isError"), msg["result"].get("content"))
        sc = msg["result"].get("structuredContent") or {}
        self.assertEqual(sc.get("verdict"), "unavailable", sc.get("label"))
        self.assertEqual(sc.get("hard_evidence"), [])

    def test_mid_401_gives_partial_report(self):
        res = call_tool(self._serve("mid_401"))
        msg = res["msg"]
        self.assertTrue(msg)
        self.assertFalse(msg["result"].get("isError"))
        sc = msg["result"].get("structuredContent") or {}
        self.assertIn("skipped", sc)                 # 机器可读的"哪些没测"
        text = msg["result"]["content"][0]["text"]
        self.assertIn("未执行", text)                # 人读的报告也要有

    def test_forbidden_endpoint_still_concludes(self):
        res = call_tool(self._serve("forbidden_endpoint"))
        msg = res["msg"]
        self.assertFalse(msg["result"].get("isError"))
        sc = msg["result"].get("structuredContent") or {}
        self.assertNotEqual(sc.get("verdict"), "unavailable")
        self.assertTrue(sc.get("findings") is not None)


if __name__ == "__main__":
    unittest.main()
