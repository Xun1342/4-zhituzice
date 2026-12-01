# -*- coding: utf-8 -*-
"""在统计局页面截图里自动定位表格区域（按横线簇），输出裁切预览。"""
import sys
from pathlib import Path
from PIL import Image

IMG_DIR = Path(r"C:\Users\Wu\Desktop\zhitu-zhice\data\images\r3_stats")
OUT = IMG_DIR / "crop"


def dark_rows(img):
    g = img.convert("L")
    w, h = g.size
    px = g.load()
    rows = []
    for y in range(0, h):
        dark = 0
        for x in range(0, w, 4):
            if px[x, y] < 215:
                dark += 1
        rows.append(dark / (w / 4))
    return rows


def find_tables(rows, width_ratio=0.45):
    lines = [y for y, r in enumerate(rows) if r > width_ratio]
    groups, cur = [], []
    for y in lines:
        if not cur or y - cur[-1] <= 70:
            cur.append(y)
        else:
            groups.append(cur)
            cur = [y]
    if cur:
        groups.append(cur)
    return [(g[0], g[-1]) for g in groups if g[-1] - g[0] > 300]


for name in sys.argv[1:] or ["fj2024.png", "fj2025.png"]:
    p = IMG_DIR / name
    if not p.exists():
        print(f"MISS {p}")
        continue
    im = Image.open(p)
    print(f"{name}: {im.size}")
    # 表格条带：页头以下、页脚以上；横向只取内容区
    box = (280, 880, 1220, 3100)
    crop = im.crop(box)
    cp = OUT / f"{p.stem}_tables.png"
    cp.parent.mkdir(parents=True, exist_ok=True)
    crop.save(cp)
    print(f"  crop {box} -> {cp.name} {crop.size}")
