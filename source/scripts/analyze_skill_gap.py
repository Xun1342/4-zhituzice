# -*- coding: utf-8 -*-
"""从智联 key 字段挖掘高频技能词，与现有 200 标准词比对，输出扩充候选"""
import csv
import json
import pathlib
from _paths import DELIV, ROOT, TABLE2
from collections import Counter

SRC = TABLE2
DICT = DELIV / "R1_合并" / "skill_dict_merged.csv"
OUT = ROOT / "data" / "processed" / "r1_merge" / "skill_gap_candidates.json"
OUT_CSV = ROOT / "data" / "processed" / "r1_merge" / "skill_gap_candidates.csv"

std = set()
if DICT.exists():
    with DICT.open(encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            v = (r.get("skill_std") or "").strip()
            if v:
                std.add(v.lower())

cnt = Counter()
with SRC.open(encoding="utf-8", errors="replace") as f:
    for line in f:
        p = line.rstrip("\n").split("\t")
        if len(p) < 18:
            continue
        k = p[12].strip()
        if not k or k == "null":
            continue
        for w in k.split("|"):
            w = w.strip()
            if 2 <= len(w) <= 12:
                cnt[w] += 1

cand = [(w, c) for w, c in cnt.items() if w.lower() not in std and c >= 300]
cand.sort(key=lambda x: -x[1])

out = {
    "existing_std_words": len(std),
    "total_skill_tokens": len(cnt),
    "candidates": len(cand),
    "top100": cand[:100],
}
OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
with OUT_CSV.open("w", encoding="utf-8-sig", newline="") as f:
    w = csv.writer(f)
    w.writerow(["candidate_word", "freq", "source"])
    for word, c in cand[:300]:
        w.writerow([word, c, "zhilian_tianchi_key"])

print(json.dumps({"existing": len(std), "tokens": len(cnt), "candidates": len(cand),
                  "top30": cand[:30]}, ensure_ascii=False, indent=2))
