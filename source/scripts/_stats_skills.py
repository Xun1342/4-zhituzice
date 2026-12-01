"""统计 639 条里的 skills 词频，给 R1-4 词表定条目用。
"""
from __future__ import annotations

import csv
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OFF = ROOT / "data" / "raw" / "official"


def load(p: Path) -> list[dict]:
    with p.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


rows = load(OFF / "official_jobs.csv") + load(OFF / "zhiye_jobs.csv")
allc = Counter()
by_fam: dict[str, Counter] = defaultdict(Counter)
for r in rows:
    for s in (r["skills"] or "").split("|"):
        s = s.strip()
        if not s:
            continue
        allc[s] += 1
        by_fam[r["job_family"]][s] += 1

print("总条数", len(rows), "| 不同技能词", len(allc))
print("\n=== 全局 Top 80 ===")
for s, c in allc.most_common(80):
    print(f"{s}\t{c}")
for fam in ("后端", "前端", "算法", "数据", "测试", "运维", "产品", "UI"):
    print(f"\n=== {fam} Top 25（族内 {sum(by_fam[fam].values())} 词次）===")
    for s, c in by_fam[fam].most_common(25):
        print(f"{s}\t{c}")
