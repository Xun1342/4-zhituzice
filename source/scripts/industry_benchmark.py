# -*- coding: utf-8 -*-
"""从智联全量生成分岗位族的全行业薪资基准表（供 R3 建模对照）"""
import csv
import pathlib
from _paths import DELIV
from collections import defaultdict

SRC = DELIV / "R2_智联扩充" / "zhilian_jobs.csv"
OUT = DELIV / "R2_智联扩充" / "industry_benchmark_zhilian2019.csv"


def pct(v):
    v = sorted(v)
    if len(v) < 4:
        return ["", "", ""]
    o = []
    for q in (0.25, 0.5, 0.75):
        i = (len(v) - 1) * q
        lo = int(i)
        hi = min(lo + 1, len(v) - 1)
        o.append(round(v[lo] + (v[hi] - v[lo]) * (i - lo), 2))
    return o


vals = defaultdict(list)
with SRC.open(encoding="utf-8-sig") as f:
    for r in csv.DictReader(f):
        y = (r.get("salary_year") or "").strip()
        if not y:
            continue
        try:
            v = float(y)
        except ValueError:
            continue
        vals[r["job_family"]].append(v)

rows = []
total = []
for fam, v in vals.items():
    p = pct(v)
    rows.append([fam, len(v), p[0], p[1], p[2], 2019])
    total.extend(v)
p = pct(total)
rows.append(["全行业合计", len(total), p[0], p[1], p[2], 2019])
rows.sort(key=lambda x: -x[1])

with OUT.open("w", encoding="utf-8-sig", newline="") as f:
    w = csv.writer(f)
    w.writerow(["job_family", "n", "p25_wy", "p50_wy", "p75_wy", "data_vintage"])
    w.writerows(rows)
print(f"written {len(rows)} rows -> {OUT}")
for r in rows:
    print(r)
