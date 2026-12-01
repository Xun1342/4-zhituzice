"""批量给已导出的 docx 更新目录页码（渲染时已自动做，这里留个手动入口）。

用法：python scripts/finalize_docx.py data/processed/exports/xxx.docx
没装 Word 或非 Windows 会打印 skipped，不影响文档本身。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.web.export_docx import word_update_fields  # noqa: E402


if __name__ == "__main__":
    for p in sys.argv[1:]:
        print(p, "updated" if word_update_fields(p) else "skipped")
