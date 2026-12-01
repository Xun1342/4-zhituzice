"""R2 自检：解析器用例、薪资区间、去重、城市规范、字段完整度。
输出 data/processed/r2/check_r2.json 并在控制台打印结论。
"""
from __future__ import annotations

import csv
import hashlib
import json
import random
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSV_PATH = ROOT / "data" / "raw" / "r2" / "nowcoder_jobs.csv"
OUT = ROOT / "data" / "processed" / "r2" / "check_r2.json"
OUT.parent.mkdir(parents=True, exist_ok=True)

CONTRACT = ["job_id", "source", "company", "job_title", "job_family", "city",
            "salary_min", "salary_max", "salary_months", "salary_raw", "salary_year",
            "work_year", "education", "skills", "jd_text", "company_size",
            "publish_time", "url", "crawl_time"]

res: dict = {}

# 1) 解析器 20 条黄金用例
proc = subprocess.run([sys.executable, str(ROOT / "tests" / "test_parse_salary.py")],
                      capture_output=True, text=True, encoding="utf-8")
tail = (proc.stdout or "").strip().splitlines()
res["parser_tests"] = {
    "returncode": proc.returncode,
    "passed": "20/20" if "20/20" in (proc.stdout or "") or "OK" in (proc.stdout or "") else "见输出",
    "tail": tail[-3:] if tail else [],
}
print(f"[1] 解析器用例 rc={proc.returncode} {res['parser_tests']['passed']}")

if not CSV_PATH.exists():
    print("没有采集文件，跳过数据自检")
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    raise SystemExit

with CSV_PATH.open(encoding="utf-8-sig", newline="") as f:
    rows = list(csv.DictReader(f))

res["rows"] = len(rows)
print(f"[2] 采集条数 {len(rows)}")

# 2) 字段齐备性
missing_cols = [c for c in CONTRACT if c not in rows[0]]
res["contract_missing_cols"] = missing_cols
empty = {c: sum(1 for r in rows if not str(r.get(c, "")).strip()) for c in CONTRACT}
res["empty_field_count"] = empty

# 3) 主键去重（应无重复）
def key_of(r: dict) -> str:
    s = f"{r['company']}{r['job_title']}{r['city']}{r['salary_raw']}"
    return hashlib.md5(s.encode()).hexdigest()


keys = Counter(key_of(r) for r in rows)
dup_groups = [k for k, v in keys.items() if v > 1]
res["dup_groups_after_write"] = len(dup_groups)
res["unique_records"] = len(keys)
res["dedupe_rate_on_file"] = round(1 - len(dup_groups) / max(1, len(rows)), 4)

# 4) 城市规范
bad_city = [r["city"] for r in rows if r["city"].endswith("市")]
res["city_with_shi"] = len(bad_city)
res["city_set"] = sorted({r["city"] for r in rows})
print(f"[3] 城市 {len(res['city_set'])} 个，带“市” {len(bad_city)} 条")

# 5) 薪资区间抽样 30
vals = []
for r in rows:
    v = str(r.get("salary_year", "")).strip()
    if v:
        try:
            vals.append((float(v), r))
        except ValueError:
            pass
res["salary_year_filled"] = len(vals)
res["salary_raw_unparsed"] = sum(1 for r in rows if str(r.get("salary_raw", "")).strip()
                                 in ("薪资面议", "面议", "薪资面谈"))
res["unparsed_rate"] = round(res["salary_raw_unparsed"] / max(1, len(rows)), 4)

random.seed(42)
sample = random.sample(vals, min(30, len(vals)))
out_of_range = [x for x in sample if not (3 <= x[0] <= 300)]
res["sample_n"] = len(sample)
res["sample_out_of_range"] = len(out_of_range)
res["sample_outliers"] = [
    {"title": x[1]["job_title"], "city": x[1]["city"], "raw": x[1]["salary_raw"],
     "year": x[0]} for x in out_of_range
]
print(f"[4] 抽样 {len(sample)} 条，越界 {len(out_of_range)} 条")

# 6) 分布
res["by_city"] = dict(Counter(r["city"] for r in rows).most_common())
res["by_family"] = dict(Counter(r["job_family"] for r in rows).most_common())
res["by_source"] = dict(Counter(r["source"] for r in rows).most_common())

# 7) jd/skills 覆盖
res["jd_filled"] = sum(1 for r in rows if r.get("jd_text", "").strip())
res["skills_filled"] = sum(1 for r in rows if r.get("skills", "").strip())

OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
print("\n=== 自检结论 ===")
print(f"条数 {res['rows']} / 去重后 {res['unique_records']}")
print(f"城市带“市” {res['city_with_shi']} 条；薪资填值 {res['salary_year_filled']} 条，"
      f"面议 {res['unparsed_rate']*100:.1f}%")
print(f"抽样越界 {res['sample_out_of_range']}/{res['sample_n']}")
print(f"JD 覆盖 {res['jd_filled']}，技能命中 {res['skills_filled']}")
print(f"报告 -> {OUT}")
