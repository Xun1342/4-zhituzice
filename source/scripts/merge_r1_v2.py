# -*- coding: utf-8 -*-
"""R1 官网岗位合并 v2：崔佳静/原 689 条（12 字段）+ 网易 2,591 条 → 统一 19 字段"""
import csv
import hashlib
import json
import pathlib
from _paths import DELIV, ROOT
from statistics import median

BASE = DELIV / "R1_合并" / "official_jobs_merged.csv"
NETEASE = ROOT / "data" / "raw" / "r1_web" / "netease_jobs.csv"
OUT = ROOT / "data" / "raw" / "r1_web" / "official_jobs_merged_v2.csv"
REPORT = ROOT / "data" / "processed" / "r1_merge" / "r1_merge_v2_report.json"

FIELDS = ["job_id", "source", "company", "job_title", "job_family", "city",
          "salary_min", "salary_max", "salary_months", "salary_raw", "salary_year",
          "work_year", "education", "skills", "jd_text", "company_size",
          "publish_time", "url", "crawl_time"]


FAMILY_ALIAS = {"产品": "产品运营", "测试": "测试运维", "运维": "测试运维", "UI": "设计"}


def dedup_key(r):
    # 官方源自带唯一 job_id，用它去重；缺失时才退回粗粒度组合键
    if r.get("job_id"):
        return f"id:{r['job_id']}"
    return hashlib.md5(f"{r['company']}|{r['job_title']}|{r['city']}|{r['salary_raw']}".encode()).hexdigest()


def main():
    rows = []

    # 689：12 字段 -> 19 字段
    if BASE.exists():
        with BASE.open(encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                jd = "\n".join(x for x in [(r.get("duty") or "").strip(),
                                           (r.get("requirement") or "").strip()] if x)
                rows.append({
                    "job_id": r.get("job_id", ""), "source": "company_official",
                    "company": (r.get("company") or "").strip(),
                    "job_title": (r.get("job_title") or "").strip(),
                    "job_family": (r.get("job_family") or "").strip() or "其他",
                    "city": (r.get("city") or "").strip(),
                    "salary_min": "", "salary_max": "", "salary_months": "",
                    "salary_raw": "", "salary_year": "", "work_year": "", "education": "",
                    "skills": (r.get("skills") or "").strip(),
                    "jd_text": jd, "company_size": "",
                    "publish_time": (r.get("publish_time") or "").strip(),
                    "url": (r.get("url") or "").strip(),
                    "crawl_time": (r.get("crawl_time") or "").strip(),
                })

    # 网易：19 字段直读
    if NETEASE.exists():
        with NETEASE.open(encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                rows.append({k: (r.get(k) or "").strip() for k in FIELDS})

    seen, merged, dup, no_city = {}, [], 0, 0
    for r in rows:
        r["job_family"] = FAMILY_ALIAS.get(r["job_family"], r["job_family"]) or "其他"
        # 契约：缺城市直接剔除，不做全国默认
        if not r["city"]:
            no_city += 1
            continue
        r["city"] = r["city"][:-1] if r["city"].endswith("市") else r["city"]
        k = dedup_key(r)
        if k in seen:
            dup += 1
            continue
        seen[k] = 1
        merged.append(r)

    merged.sort(key=lambda r: (r["company"], r["job_family"], r["job_title"]))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(merged)

    comps = {}
    fams = {}
    for r in merged:
        comps[r["company"]] = comps.get(r["company"], 0) + 1
        fams[r["job_family"]] = fams.get(r["job_family"], 0) + 1

    report = {
        "base_rows": sum(1 for r in rows if r["source"] == "company_official"),
        "netease_rows": sum(1 for r in rows if r["source"] == "netease_official"),
        "merged_rows": len(merged),
        "duplicates_removed": dup,
        "dropped_empty_city": no_city,
        "companies": dict(sorted(comps.items(), key=lambda x: -x[1])),
        "company_count": len(comps),
        "families": dict(sorted(fams.items(), key=lambda x: -x[1])),
        "skill_coverage": round(sum(1 for r in merged if r["skills"]) / len(merged), 4) if merged else 0,
        "jd_len_median": median([len(r["jd_text"]) for r in merged]) if merged else 0,
        "city_count": len({r["city"] for r in merged}),
    }
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2)[:1600])


if __name__ == "__main__":
    main()
