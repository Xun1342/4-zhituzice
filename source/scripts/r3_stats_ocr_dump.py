# -*- coding: utf-8 -*-
"""dump：对统计局截图裁切区做 OCR，输出原始行，供比对脚本设计。"""
import sys
from pathlib import Path
from PIL import Image

CROP = Path(r"C:\Users\Wu\Desktop\zhitu-zhice\data\images\r3_stats\crop")

try:
    from winocr import recognize_pil_sync
except ImportError:
    from winocr import recognize_pil as recognize_pil_sync

for name in sys.argv[1:] or ["fj2025_tables.png"]:
    p = CROP / name
    im = Image.open(p)
    up = im.resize((im.width * 2, im.height * 2), Image.LANCZOS)
    res = recognize_pil_sync(up, "zh-Hans")
    lines = res.get("lines", []) if isinstance(res, dict) else []
    print(f"{name}: {im.size} -> {up.size} | {len(lines)} lines")
    for ln in lines:
        print(repr(ln.get("text")))
