# -*- coding: utf-8 -*-
"""MCP 报告渲染的直接单测。

v1.23 出过"算出来了但报告没渲染"的事故——数据在 result 里，文本里却没有。
这里直接调 summarize()，逐段断言标题存在，不依赖 e2e 的间接覆盖。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import rp_mcp_report  # noqa: E402


def result_with(**kwargs):
    base = {
        "version": "test",
        "models": ["m1", "m2"],
        "mode": "full",
        "findings": [],
        "score": {"score": 0, "verdict": "clean", "label": "🟢 未发现掺水迹象",
                  "hard_evidence": []},
        "assessment": {"success_rate": 1.0},
    }
    base.update(kwargs)
    return base


class TestSummarizeSections(unittest.TestCase):
    """每个"算出来了"的字段，都必须在文本里出现。"""

    def test_signature(self):
        txt = rp_mcp_report.summarize(result_with(signature={
            "m1": {"sig_bytes": 48, "good": 200, "tampered": 400,
                   "random": 400, "verdict": "✓ 真校验"}}), "zh")
        self.assertIn("Claude 签名校验", txt)
        self.assertIn("48", txt)

    def test_features(self):
        txt = rp_mcp_report.summarize(result_with(features={
            "m1": {"logprobs": False, "n": 1}}), "zh")
        self.assertIn("特性矩阵", txt)
        self.assertIn("logprobs=False", txt)

    def test_shape(self):
        txt = rp_mcp_report.summarize(result_with(shape={
            "m1": {"variants": 1, "unique_out": 2, "reused": 0}}), "zh")
        self.assertIn("形态稳定性", txt)
        self.assertNotIn("| None |", txt)

    def test_alias(self):
        txt = rp_mcp_report.summarize(result_with(alias={"pairs": [
            {"sim": 0.42, "votes": 0, "a": "m1", "b": "m2"}]}), "zh")
        self.assertIn("跨模型同源检测", txt)
        self.assertIn("0.42", txt)

    def test_cutoff(self):
        txt = rp_mcp_report.summarize(result_with(cutoff={"m1": 6}), "zh")
        self.assertIn("知识边界", txt)

    def test_claude_cache_and_leaks(self):
        txt = rp_mcp_report.summarize(result_with(
            claude_cache={"m1": {"created": 3044, "read": 3044}},
            leaks={"m1": ["anthropic"]}), "zh")
        self.assertIn("Claude 提示缓存", txt)
        self.assertIn("上游字段扫描", txt)

    def test_english_mode(self):
        txt = rp_mcp_report.summarize(result_with(features={
            "m1": {"n": 1}}), "en")
        self.assertIn("Feature matrix", txt)

    def test_empty_result_does_not_crash(self):
        txt = rp_mcp_report.summarize({"models": [], "findings": [],
                                       "score": {"score": 0, "verdict": "clean",
                                                 "label": "🟢", "hard_evidence": []},
                                       "assessment": {}}, "zh")
        self.assertIn("结论", txt)

    def test_unavailable_shows_dash_score(self):
        txt = rp_mcp_report.summarize(result_with(
            score={"score": 9, "verdict": "unavailable", "label": "⚫",
                   "hard_evidence": []}), "zh")
        self.assertIn("**—**", txt)
        self.assertNotIn("**9**", txt)

    def test_all_sections_together(self):
        txt = rp_mcp_report.summarize(result_with(
            signature={"m1": {"sig_bytes": 48, "good": 200, "tampered": 400,
                              "random": 400, "verdict": "✓"}},
            claude_cache={"m1": {"created": 1, "read": 2}},
            leaks={"m1": []},
            features={"m1": {"n": 1}},
            shape={"m1": {"variants": 1, "unique_out": 1, "reused": 0}},
            alias={"pairs": []},
            cutoff={"m1": 6}), "zh")
        for title in ("Claude 签名校验", "Claude 提示缓存", "上游字段扫描",
                      "特性矩阵", "形态稳定性", "知识边界"):
            self.assertIn(title, txt, f"缺少段落：{title}")


if __name__ == "__main__":
    unittest.main()
