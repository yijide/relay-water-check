# -*- coding: utf-8 -*-
"""Markdown 结构检查：防止"文档改坏"这类事故再次发生。

v1.27.0 曾把一段 blockquote 警告插进代码块内部，把 README 的 Quick start
变成了 `python > **Deploy the whole ...`。代码测试全绿，但用户照抄会直接失败。
这里把这类问题变成会失败的测试。
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ["README.md", "SKILL.md", "INSTALL.md", "CHANGELOG.md",
        "references/scoring.md", "AGENTS.snippet.md"]

FENCE = re.compile(r"^\s*```")


def doc_paths():
    return [ROOT / name for name in DOCS if (ROOT / name).exists()]


def iter_blocks(text: str):
    """产出 (起始行号, 语言, 代码块内的行列表)。"""
    lines = text.splitlines()
    block, lang, start = None, "", 0
    for i, line in enumerate(lines, start=1):
        if FENCE.match(line):
            if block is None:
                block, lang, start = [], line.strip().strip("`").strip(), i
            else:
                yield start, lang, block
                block = None
            continue
        if block is not None:
            block.append((i, line))
    if block is not None:
        yield start, lang, [(-1, l) for l in block]   # 未闭合


class TestMarkdownStructure(unittest.TestCase):
    def test_fences_are_balanced(self):
        for path in doc_paths():
            text = path.read_text(encoding="utf-8")
            n = sum(1 for line in text.splitlines() if FENCE.match(line))
            self.assertEqual(n % 2, 0, f"{path.name}: 代码围栏数量为奇数（{n}），有未闭合的块")

    def test_no_blockquote_inside_code_block(self):
        """代码块里出现 `>` 引用行 = 警告被插错位置。"""
        bad = []
        for path in doc_paths():
            for start, lang, block in iter_blocks(path.read_text(encoding="utf-8")):
                for lineno, line in block:
                    if line.lstrip().startswith(">"):
                        bad.append(f"{path.name}:{lineno}（块起始 {start}）")
        self.assertEqual(bad, [], "这些代码块里混进了引用/警告：" + "; ".join(bad))

    def test_shell_blocks_have_no_stray_redirect(self):
        """`python > **...` 这种把警告拼进命令的痕迹。"""
        bad = []
        shell_like = {"", "bash", "sh", "powershell", "ps1", "console", "shell"}
        for path in doc_paths():
            for start, lang, block in iter_blocks(path.read_text(encoding="utf-8")):
                if lang.lower() not in shell_like:
                    continue
                for lineno, line in block:
                    if re.search(r"\b(python|python3|node)\s+>\s", line):
                        bad.append(f"{path.name}:{lineno} → {line.strip()[:60]}")
        self.assertEqual(bad, [], "命令被警告截断：" + "; ".join(bad))

    def test_listing_blocks_have_single_comment_per_line(self):
        """文件清单里一行两个 `#` = 两行注释被挤成一行（v1.27.0 发生过）。"""
        bad = []
        for path in doc_paths():
            for start, lang, block in iter_blocks(path.read_text(encoding="utf-8")):
                if lang.lower() in ("bash", "sh", "powershell", "python", "json", "yaml"):
                    continue
                for lineno, line in block:
                    if line.count("#") > 1 and not line.lstrip().startswith("#"):
                        bad.append(f"{path.name}:{lineno} → {line.strip()[:70]}")
        self.assertEqual(bad, [], "清单行疑似被合并：" + "; ".join(bad))

    def test_deploy_warning_exists_and_is_outside_fence(self):
        """「整目录复制」的警告必须存在，且不能出现在代码块里。"""
        marks = ("整目录", "整个目录", "whole `scripts/`", "whole scripts/")
        for name in ("README.md", "SKILL.md", "INSTALL.md"):
            path = ROOT / name
            if not path.exists():
                continue
            text = path.read_text(encoding="utf-8")
            in_block = set()
            for _start, _lang, block in iter_blocks(text):
                for lineno, line in block:
                    if any(m.lower() in line.lower() for m in marks):
                        in_block.add(lineno)
            outside = [i for i, line in enumerate(text.splitlines(), start=1)
                       if any(m.lower() in line.lower() for m in marks)
                       and i not in in_block]
            self.assertTrue(outside, f"{name}: 找不到代码块外的「整目录部署」警告")
            self.assertEqual(in_block, set(),
                             f"{name}: 部署警告被写进了代码块（行 {sorted(in_block)}）")



    def test_every_script_is_listed_in_docs(self):
        """文档的文件清单必须覆盖 scripts/ 下所有模块。

        v1.28 新增了两个 MCP 模块，README 清单没跟上——格式检查全绿，但清单是错的。
        """
        scripts = {p.name for p in (ROOT / "scripts").glob("*.py")}
        self.assertGreaterEqual(len(scripts), 14, f"scripts 数量异常：{scripts}")

        listed = set()
        for name in ("README.md", "SKILL.md", "INSTALL.md"):
            path = ROOT / name
            if not path.exists():
                continue
            text = path.read_text(encoding="utf-8")
            for mod in scripts:
                if mod in text:
                    listed.add(mod)
        missing = sorted(scripts - listed)
        self.assertEqual(missing, [],
                         f"这些模块没有出现在任何文档清单里：{missing}")

    def test_module_count_claims_match_reality(self):
        """文档里写的模块数必须等于实际数量（12/14 这类数字最容易过期）。"""
        import re as _re
        actual = len(list((ROOT / "scripts").glob("*.py")))
        bad = []
        for name in ("README.md", "SKILL.md", "INSTALL.md"):
            path = ROOT / name
            if not path.exists():
                continue
            for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                for m in _re.finditer(
                        r"(\d+)\s*(?:个模块|sibling modules|modules|\.py files)", line):
                    if int(m.group(1)) != actual:
                        bad.append(f"{name}:{lineno} 写的是 {m.group(1)}，实际 {actual}")
        self.assertEqual(bad, [], "模块数过期：" + "; ".join(bad))


if __name__ == "__main__":
    unittest.main()
