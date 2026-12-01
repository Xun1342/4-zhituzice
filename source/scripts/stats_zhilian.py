# -*- coding: utf-8 -*-
"""统计 table2_jd 各关键字段取值分布，为字段映射定规则"""
import json
import pathlib
from _paths import ROOT, TABLE2
from collections import Counter

SRC = TABLE2
OUT = ROOT / "data" / "processed" / "r2" / "zhilian_field_stats.json"

years = Counter()
edu = Counter()
subtype = Counter()
start_year = Counter()
sal_zero = 0
sal_missing = 0
sal_big = 0
sal_ok = 0
company_dash = 0
total = 0
jd_len_sum = 0
date_zero = 0

with SRC.open(encoding="utf-8", errors="replace") as f:
    for line in f:
        p = line.rstrip("\n").split("\t")
        if len(p) < 18:
            continue
        total += 1
        years[p[11]] += 1
        edu[p[13]] += 1
        subtype[p[4]] += 1
        company_dash += 1 if p[2].strip() in ("-", "", "\\N") else 0
        jd_len_sum += len(p[17])
        d = p[8].strip()
        if d and d.isdigit() and len(d) == 8:
            start_year[d[:4]] += 1
        else:
            date_zero += 1
        try:
            mn = int(p[7])
            mx = int(p[6])
        except ValueError:
            sal_missing += 1
            continue
        if mn == 0 and mx == 0:
            sal_zero += 1
        elif mx > 200000:
            sal_big += 1
        else:
            sal_ok += 1

report = {
    "total": total,
    "salary": {"ok": sal_ok, "both_zero": sal_zero, "missing_or_nonnum": sal_missing, "over_200k": sal_big},
    "company_missing": company_dash,
    "company_missing_ratio": round(company_dash / total, 4) if total else 0,
    "avg_jd_len": round(jd_len_sum / total, 1) if total else 0,
    "date_unparsable": date_zero,
    "start_year": dict(start_year.most_common(10)),
    "min_years_top": years.most_common(15),
    "min_edu_top": edu.most_common(15),
    "jd_sub_type_top": subtype.most_common(40),
    "jd_sub_type_unique": len(subtype),
}
OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(report, ensure_ascii=False, indent=2)[:3000])
