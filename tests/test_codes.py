# -*- coding: utf-8 -*-
"""判据表的 CI 校验：源码、文档、判据表三者必须一致。

这条测试的存在意义：s17/s18 曾经互相打架——两个判据单独看都合理，
放在同一份报告里就自相矛盾。把"评级依据 + 互斥/抑制关系"固化成表之后，
只有这三条同时成立，才算一致。
"""
from __future__ import annotations

import ast
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import rp_codes  # noqa: E402


def emitted_codes() -> dict:
    """扫描 scripts/*.py，返回 {code: {levels}}。"""
    out = {}
    for path in (ROOT / "scripts").glob("*.py"):
        if path.name == "rp_codes.py":
            continue
        src = path.read_text(encoding="utf-8")
        for m in re.finditer(r'self\.add\("([a-z]+)",\s*"([A-Z0-9_]+)"', src):
            out.setdefault(m.group(2), set()).add(m.group(1))
    # 这两个不走常规 add 路径
    out.setdefault("BALANCE_EXHAUSTED", {"fail"})
    out.setdefault("RELAY_DOWN", {"fail"})
    return out


class TestCodeRegistry(unittest.TestCase):
    def test_every_emitted_code_is_registered(self):
        missing = sorted(set(emitted_codes()) - set(rp_codes.CODES))
        self.assertEqual(missing, [],
                         f"这些代码没在 rp_codes.CODES 登记：{missing}")

    def test_level_matches_source(self):
        """表里写的 level 必须和代码里实际用的一致。"""
        wrong = []
        for code, levels in emitted_codes().items():
            row = rp_codes.CODES.get(code)
            if not row:
                continue
            if row["level"] not in levels:
                wrong.append(f"{code}: 表={row['level']} 代码={sorted(levels)}")
        self.assertEqual(wrong, [], "等级不一致：" + "; ".join(wrong))

    def test_confidence_is_known(self):
        allowed = {"high", "medium", "low"}
        bad = [f"{c}: {r['confidence']}" for c, r in rp_codes.CODES.items()
               if r.get("confidence") not in allowed]
        self.assertEqual(bad, [], "未知置信度：" + "; ".join(bad))

    def test_exclusive_pairs_documented(self):
        for a, b, why in rp_codes.EXCLUSIVE:
            self.assertIn(a, rp_codes.CODES, f"互斥规则里的 {a} 未登记")
            self.assertIn(b, rp_codes.CODES, f"互斥规则里的 {b} 未登记")
            self.assertTrue(why, f"{a}/{b} 缺少理由")

    def test_suppression_rules_are_tuples(self):
        for rule in rp_codes.SUPPRESSES:
            self.assertGreaterEqual(len(rule), 3, f"{rule} 至少要 3 个字段")

    def test_suppression_targets_exist(self):
        for rule in rp_codes.SUPPRESSES:
            a, b, why = rule[0], rule[1], rule[2]
            self.assertIn(a, rp_codes.CODES, f"抑制规则里的 {a} 未登记")
            self.assertIn(b, rp_codes.CODES, f"抑制规则里的 {b} 未登记")
            self.assertTrue(why, f"{a}->{b} 缺少理由")
            if len(rule) > 3 and rule[3]:
                self.assertIn(rule[3], rp_codes.CODES,
                              f"例外代码 {rule[3]} 未登记")

    def test_violations_detects_conflict(self):
        found = [{"code": "OFFICIAL_OVERHEAD"}, {"code": "OFFICIAL_TOKENIZER_MISMATCH"}]
        self.assertTrue(rp_codes.violations(found))

    def test_violations_detects_suppressed(self):
        found = [{"code": "TOKENIZER_BILLING_ANOMALY"},
                 {"code": "OFFICIAL_TOKENIZER_MISMATCH"}]
        self.assertTrue(rp_codes.violations(found))

    def test_suppression_exception(self):
        """B 被 A 压制，但如果"例外"代码也在，就允许同时出现。"""
        found = [{"code": "TOKENIZER_BILLING_ANOMALY"},
                 {"code": "OFFICIAL_TOKENIZER_MISMATCH"},
                 {"code": "TOKENIZER_FAMILY_MISMATCH"}]
        self.assertEqual(rp_codes.violations(found), [])

    def test_violations_allows_clean_set(self):
        found = [{"code": "OFFICIAL_MATCH"}, {"code": "TOKENIZER_FAMILY_MATCH"}]
        self.assertEqual(rp_codes.violations(found), [])

    def test_docs_table_matches_registry(self):
        """scoring.md 里的判据表必须与 rp_codes 生成结果逐字一致。"""
        doc = (ROOT / "references" / "scoring.md").read_text(encoding="utf-8")
        self.assertIn("<!-- BEGIN GENERATED: codes -->", doc,
                      "scoring.md 缺少生成区块，请跑 tools/gen_codes_doc.py")
        self.assertIn(rp_codes.render_table(), doc,
                      "scoring.md 的判据表已过期，请跑 tools/gen_codes_doc.py")

    def test_confidence_single_source(self):
        """add() 取的置信度必须来自 rp_codes。"""
        import relay_probe as rp
        p = rp.Probe(rp.Http("https://x.test", "k"), [], 1, False)
        p.add("info", "TOKENIZER_PROFILE_UNKNOWN", "x", "m")
        want = rp_codes.CODES["TOKENIZER_PROFILE_UNKNOWN"]["confidence"]
        self.assertEqual(p.findings[-1]["confidence"], want)

    def test_conflict_not_duplicated(self):
        """score() 调两次，FINDING_CONFLICT 只应有一条。"""
        import relay_probe as rp
        p = rp.Probe(rp.Http("https://x.test", "k"), [], 1, False)
        p.models = ["m"]
        p.usable = 1
        p.meter_attempted = True
        p.add("warn", "OFFICIAL_OVERHEAD", "开销", "m")
        p.add("bad", "OFFICIAL_TOKENIZER_MISMATCH", "斜率", "m")
        p.score()
        p.score()
        n = sum(1 for f in p.findings if f["code"] == "FINDING_CONFLICT")
        self.assertEqual(n, 1)

    def test_score_marks_conflict(self):
        """真出现互斥判据时，报告里应有 FINDING_CONFLICT。"""
        import relay_probe as rp
        p = rp.Probe(rp.Http("https://x.test", "k"), [], 1, False)
        p.models = ["m"]
        p.usable = 1
        p.meter_attempted = True
        p.add("warn", "OFFICIAL_OVERHEAD", "固定开销", "m")
        p.add("bad", "OFFICIAL_TOKENIZER_MISMATCH", "斜率不符", "m")
        p.score()
        self.assertIn("FINDING_CONFLICT", [f["code"] for f in p.findings])

    def test_every_code_has_trigger_text(self):
        """每行都要能说清"什么条件下触发"，空着就是没写完。"""
        empty = [c for c, r in rp_codes.CODES.items() if not r.get("trigger")]
        # 允许一部分暂缺，但不能超过一半（否则这张表名存实亡）
        self.assertLess(len(empty), len(rp_codes.CODES) // 2,
                        f"还有 {len(empty)} 条没写触发条件")


if __name__ == "__main__":
    unittest.main()
