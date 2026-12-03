# -*- coding: utf-8 -*-
"""从 rp_codes.py 重新生成 scoring.md 里的判据表。改完表就跑一次。"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.dont_write_bytecode = True

import rp_codes  # noqa: E402

BEGIN, END = "<!-- BEGIN GENERATED: codes -->", "<!-- END GENERATED: codes -->"


def main():
    doc = os.path.join(ROOT, "references", "scoring.md")
    text = open(doc, encoding="utf-8").read()
    block = (f"{BEGIN}\n\n"
             "以下表格由 `rp_codes.py` 自动生成，**不要手改**；\n"
             "改判据请改表，再跑 `tools/gen_codes_doc.py`。\n\n"
             + rp_codes.render_table()
             + f"\n\n{END}")
    if BEGIN in text and END in text:
        text = text[:text.index(BEGIN)] + block + text[text.index(END) + len(END):]
    else:
        text = text.rstrip() + "\n\n---\n\n## 附：判据速查表\n\n" + block + "\n"
    open(doc, "w", encoding="utf-8").write(text)
    print(f"已更新 {doc}（{len(rp_codes.CODES)} 条）")


if __name__ == "__main__":
    main()
