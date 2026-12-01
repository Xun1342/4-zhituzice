# -*- coding: utf-8 -*-
"""R2 主表合并 v2：牛客 + 深圳 + 智联IT；并出智联全行业薪资基准"""
import csv
import hashlib
import json
import pathlib
from _paths import ROOT
from statistics import quantiles

RAW = ROOT / "data" / "raw" / "r2"
PROC = ROOT / "data" / "processed" / "r2"

FIELDS = ["job_id", "source", "company", "job_title", "job_family", "city",
          "salary_min", "salary_max", "salary_months", "salary_raw", "salary_year",
          "work_year", "education", "skills", "jd_text", "company_size",
          "publish_time", "url", "crawl_time"]

SOURCES = [
    ("nowcoder_jobs.csv", "nowcoder"),
    ("shenzhen_jobs.csv", "shenzhen_open"),
    ("zhilian_it_jobs.csv", "zhilian_tianchi"),
]

# 族名归一：早期采集器用"测试/运维/产品"，统一到 7 族口径
FAMILY_ALIAS = {"测试": "测试运维", "运维": "测试运维", "产品": "产品运营"}


def read_csv(p):
    rows = []
    if not p.exists():
        return rows
    with p.open(encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            rows.append({k: (r.get(k) or "").strip() if isinstance(r.get(k), str) else (r.get(k) or "") for k in FIELDS})
    return rows


def dedup_key(r):
    s = f"{r['company']}|{r['job_title']}|{r['city']}|{r['salary_raw']}"
    return hashlib.md5(s.encode("utf-8")).hexdigest()


def pct(values, qs=(0.25, 0.5, 0.75)):
    vals = sorted(v for v in values if v is not None)
    if len(vals) < 4:
        return []
    out = []
    for q in qs:
        idx = (len(vals) - 1) * q
        lo = int(idx)
        hi = min(lo + 1, len(vals) - 1)
        out.append(round(vals[lo] + (vals[hi] - vals[lo]) * (idx - lo), 2))
    return out


def to_float(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def main():
    all_rows = []
    per_source = {}
    for fn, src in SOURCES:
        rows = read_csv(RAW / fn)
        # 统一 source 标签，保持原始来源可辨
        for r in rows:
            r["source"] = r.get("source") or src
            r["job_family"] = FAMILY_ALIAS.get(r["job_family"], r["job_family"])
        all_rows.extend(rows)
        per_source[src] = len(rows)

    seen = {}
    dup = 0
    no_city = 0
    merged = []
    for r in all_rows:
        # 契约：缺城市直接剔除，不做全国默认
        if not r["city"]:
            no_city += 1
            continue
        if r["city"].endswith("市"):
            r["city"] = r["city"][:-1]
        k = dedup_key(r)
        if k in seen:
            dup += 1
            continue
        seen[k] = 1
        merged.append(r)

    # job_id 唯一化：同一岗位挂多城市（牛客典型）时追加城市后缀，保留跨城信息
    id_cnt = {}
    for r in merged:
        id_cnt[r["job_id"]] = id_cnt.get(r["job_id"], 0) + 1
    id_suffixed = 0
    for r in merged:
        if id_cnt.get(r["job_id"], 0) > 1:
            r["job_id"] = f"{r['job_id']}_{r['city']}"
            id_suffixed += 1

    merged.sort(key=lambda r: (r["source"], r["city"], r["job_title"]))
    RAW.mkdir(parents=True, exist_ok=True)
    out = RAW / "r2_jobs_merged_v2.csv"
    with out.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(merged)

    # 统计
    city_bad = [c for c in {r["city"] for r in merged} if c.endswith("市")]
    sal_all = [to_float(r["salary_year"]) for r in merged]
    sal_all = [v for v in sal_all if v is not None]
    sal_current = [to_float(r["salary_year"]) for r in merged if r["source"] != "zhilian_tianchi"]
    sal_current = [v for v in sal_current if v is not None]
    sal_2019 = [to_float(r["salary_year"]) for r in merged if r["source"] == "zhilian_tianchi"]
    sal_2019 = [v for v in sal_2019 if v is not None]

    fam_count = {}
    for r in merged:
        fam_count[r["job_family"]] = fam_count.get(r["job_family"], 0) + 1

    # 智联全行业基准
    all_zl = read_csv(RAW / "zhilian_jobs.csv")
    zl_sal = [to_float(r["salary_year"]) for r in all_zl]
    zl_sal = [v for v in zl_sal if v is not None]
    zl_it = [r for r in all_zl if r["job_family"] != "其他"]
    zl_it_sal = [to_float(r["salary_year"]) for r in zl_it]
    zl_it_sal = [v for v in zl_it_sal if v is not None]

    report = {
        "input_counts": per_source,
        "merged_rows": len(merged),
        "duplicates_removed": dup,
        "dropped_empty_city": no_city,
        "job_id_suffixed": id_suffixed,
        "unique_job_ids": len({r["job_id"] for r in merged}),
        "dedup_rate": round(dup / len(all_rows), 4) if all_rows else 0,
        "city_bad_suffix": city_bad,
        "salary_parse_rate": round(len(sal_all) / len(merged), 4) if merged else 0,
        "quantiles_all": pct(sal_all),
        "quantiles_current_sources": pct(sal_current),
        "quantiles_2019_zhilian_it": pct(sal_2019),
        "family_counts": dict(sorted(fam_count.items(), key=lambda x: -x[1])),
        "zhilian_all_rows": len(all_zl),
        "zhilian_industry_benchmark": pct(zl_sal),
        "zhilian_it_rows": len(zl_it),
        "zhilian_it_benchmark": pct(zl_it_sal),
    }
    PROC.mkdir(parents=True, exist_ok=True)
    (PROC / "r2_merged_v2_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
