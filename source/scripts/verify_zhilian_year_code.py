# -*- coding: utf-8 -*-
"""验证智联 min_years 是否"起始-结束年"拼接编码：抽样检查正文中的年限表述"""
import re
import json
import pathlib
from _paths import ROOT, TABLE2
from collections import Counter, defaultdict

SRC = TABLE2
OUT = ROOT / "data" / "processed" / "r2" / "zhilian_year_code_check.json"

CODES = ["103", "305", "510", "1099", "0", "1", "-1", "399"]
RANGE_PAT = re.compile(r"(\d+)\s*(?:-|~|至|到)\s*(\d+)\s*年")
ANY_PAT = re.compile(r"(\d+)\s*年(?:以上|及以上|以内|以下)?")

stats = defaultdict(Counter)
any_stats = defaultdict(Counter)
seen = defaultdict(int)
LIMIT = 400

with SRC.open(encoding="utf-8", errors="replace") as f:
    for line in f:
        p = line.rstrip("\n").split("\t")
        if len(p) < 18:
            continue
        code = p[11]
        if code not in CODES or seen[code] >= LIMIT:
            continue
        seen[code] += 1
        body = p[17]
        for a, b in RANGE_PAT.findall(body):
            stats[code][f"{a}-{b}"] += 1
        for v in ANY_PAT.findall(body):
            any_stats[code][f"{v}"] += 1

out = {}
for c in CODES:
    out[c] = {
        "sampled": seen[c],
        "range_pattern_top": stats[c].most_common(5),
        "single_year_top": any_stats[c].most_common(6),
    }
OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(out, ensure_ascii=False, indent=2))
