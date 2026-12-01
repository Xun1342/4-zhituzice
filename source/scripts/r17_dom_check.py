# -*- coding: utf-8 -*-
"""模板 DOM 契约校验：JS 里 EL("#id") / getElementById 引用的 id，必须在同一文件里存在 id="id"。

只查常量 id（不含拼接），用于防止改文案时把带 id 的元素整段删掉。
"""
from __future__ import annotations

import re
from pathlib import Path

root = Path(r"C:\Users\Wu\Desktop\zhitu-zhice\src\web\templates")
files = sorted(root.glob("*.html"))
bad = 0
for f in files:
    t = f.read_text(encoding="utf-8")
    used = set(re.findall(r'EL\(\s*"#([A-Za-z][\w-]*)"', t))
    used |= set(re.findall(r'getElementById\(\s*"([A-Za-z][\w-]*)"\s*\)', t))
    defined = set(re.findall(r'id="([A-Za-z][\w-]*)"', t))
    missing = sorted(used - defined)
    print(f"{f.name}: 引用 {len(used)} 个，缺失 {len(missing)} -> {missing}")
    bad += len(missing)
print("TOTAL_MISSING", bad)
