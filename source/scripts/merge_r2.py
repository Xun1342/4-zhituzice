"""R2 主数据集合并：牛客采集 + 深圳开放数据，统一 19 字段契约并去重。
输出 data/raw/r2/r2_jobs_merged.csv 与统计报告。
"""
from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
R2 = ROOT / "data" / "raw" / "r2"
OUT = R2 / "r2_jobs_merged.csv"
REPORT = ROOT / "data" / "processed" / "r2" / "r2_merged_report.json"

CONTRACT = ["job_id", "source", "company", "job_title", "job_family", "city",
            "salary_min", "salary_max", "salary_months", "salary_raw", "salary_year",
            "work_year", "education", "skills", "jd_text", "company_size",
            "publish_time", "url", "crawl_time"]


def read(p: Path) -> list[dict]:
    with p.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


sources = [
    ("nowcoder", R2 / "nowcoder_jobs.csv"),
    ("shenzhen", R2 / "shenzhen_jobs.csv"),
]

all_rows, seen = [], set()
stat = Counter()

for name, path in sources:
    if not path.exists():
        print(f"跳过（不存在）{path.name}")
        continue
    rows = read(path)
    stat[f"读入_{name}"] = len(rows)
    for r in rows:
        rec = {k: r.get(k, "") for k in CONTRACT}
        if not str(rec["city"]).strip() or not str(rec["job_title"]).strip():
            stat[f"剔除缺字段_{name}"] += 1
            continue
        h = hashlib.md5(f"{rec['company']}{rec['job_title']}{rec['city']}"
                        f"{rec['salary_raw']}".encode()).hexdigest()
        if h in seen:
            stat[f"重复_{name}"] += 1
            continue
        seen.add(h)
        all_rows.append(rec)

with OUT.open("w", newline="", encoding="utf-8-sig") as f:
    w = csv.DictWriter(f, fieldnames=CONTRACT)
    w.writeheader()
    w.writerows(all_rows)

fam = Counter(r["job_family"] for r in all_rows)
src = Counter(r["source"].split("_")[0] for r in all_rows)
city = Counter(r["city"] for r in all_rows)
filled = sum(1 for r in all_rows if str(r["salary_year"]).strip())
bad_city = sum(1 for r in all_rows if str(r["city"]).strip().endswith("市"))
it_rows = sum(v for k, v in fam.items() if k != "其他")

rep = {
    "total": len(all_rows),
    "by_source": dict(src.most_common()),
    "by_family": dict(fam.most_common()),
    "it_family_total": it_rows,
    "city_count": len(city),
    "top_cities": dict(city.most_common(12)),
    "salary_filled": filled,
    "salary_fill_rate": round(filled / max(1, len(all_rows)), 4),
    "city_with_shi": bad_city,
    "stats": dict(stat.most_common()),
}
REPORT.write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")

print(f"合并结果 {len(all_rows)} 条 → {OUT}")
print(f"来源 {rep['by_source']}")
print(f"7 族合计 {it_rows} 条，族分布 {rep['by_family']}")
print(f"城市 {len(city)} 个，薪资可解析 {filled}（{rep['salary_fill_rate']*100:.1f}%），"
      f"带“市” {bad_city}")
print("处理统计:", rep["stats"])
