"""R2 合并主数据集自检：条数、去重、薪资区间、城市规范、字段完整度。"""
from __future__ import annotations

import csv
import hashlib
import json
import random
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
P = ROOT / "data" / "raw" / "r2" / "r2_jobs_merged.csv"
OUT = ROOT / "data" / "processed" / "r2" / "check_r2_full.json"

rows = list(csv.DictReader(open(P, encoding="utf-8-sig", newline="")))

def key(r):
    return hashlib.md5(f"{r['company']}{r['job_title']}{r['city']}"
                       f"{r['salary_raw']}".encode()).hexdigest()

keys = [key(r) for r in rows]
dup = len(keys) - len(set(keys))
vals = [(float(r["salary_year"]), r) for r in rows if str(r["salary_year"]).strip()]

random.seed(7)
sample = random.sample(vals, min(30, len(vals)))
oob = [x for x in sample if not (3 <= x[0] <= 300)]

res = {
    "rows": len(rows),
    "unique_by_md5": len(set(keys)),
    "dup_rows": dup,
    "salary_filled": len(vals),
    "salary_fill_rate": round(len(vals) / max(1, len(rows)), 4),
    "sample_n": len(sample),
    "sample_out_of_range": len(oob),
    "outliers": [{"title": x[1]["job_title"], "city": x[1]["city"],
                  "raw": x[1]["salary_raw"], "year": x[0]} for x in oob],
    "city_with_shi": sum(1 for r in rows if r["city"].endswith("市")),
    "city_count": len({r["city"] for r in rows}),
    "empty": {c: sum(1 for r in rows if not str(r.get(c, "")).strip())
              for c in rows[0].keys()},
    "by_source": dict(Counter(r["source"].split("_")[0] for r in rows).most_common()),
    "by_family": dict(Counter(r["job_family"] for r in rows).most_common()),
    "salary_median_wan": round(sorted(v[0] for v in vals)[len(vals) // 2], 2),
    "salary_p25_wan": round(sorted(v[0] for v in vals)[len(vals) // 4], 2),
    "salary_p75_wan": round(sorted(v[0] for v in vals)[len(vals) * 3 // 4], 2),
}

OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
print(f"条数 {res['rows']}，唯一 {res['unique_by_md5']}，重复 {res['dup_rows']}")
print(f"薪资可解析 {res['salary_filled']}（{res['salary_fill_rate']*100:.1f}%），"
      f"P25/P50/P75 = {res['salary_p25_wan']}/{res['salary_median_wan']}/{res['salary_p75_wan']} 万/年")
print(f"抽样 {res['sample_n']} 条越界 {res['sample_out_of_range']}，"
      f"城市 {res['city_count']} 个带“市” {res['city_with_shi']}")
print(f"来源 {res['by_source']}")
print(f"报告 -> {OUT}")
