# -*- coding: utf-8 -*-
"""生成交给韩尔洋的数据质量报告与分位数基准"""
import csv
import json
import pathlib
from _paths import DELIV, ROOT
from collections import Counter
from statistics import median

D = DELIV
R1 = D / "R1_官网扩充" / "official_jobs_merged_v2.csv"
R2 = D / "R2_智联扩充" / "r2_jobs_merged_v2.csv"
ZL = D / "R2_智联扩充" / "zhilian_it_jobs.csv"
OUT = ROOT / "data" / "processed" / "data_quality_report.json"

CONTRACT = ["job_id", "source", "company", "job_title", "job_family", "city",
            "salary_min", "salary_max", "salary_months", "salary_raw", "salary_year",
            "work_year", "education", "skills", "jd_text", "company_size",
            "publish_time", "url", "crawl_time"]


def load(p):
    with p.open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def fill_rate(rows):
    n = len(rows)
    return {c: round(sum(1 for r in rows if (r.get(c) or "").strip()) / n, 4) for c in CONTRACT}


def pct(vals):
    v = sorted(x for x in vals if x is not None)
    if len(v) < 4:
        return []
    out = []
    for q in (0.25, 0.5, 0.75):
        i = (len(v) - 1) * q
        lo = int(i)
        hi = min(lo + 1, len(v) - 1)
        out.append(round(v[lo] + (v[hi] - v[lo]) * (i - lo), 2))
    return out


def main():
    r1, r2, zl = load(R1), load(R2), load(ZL)

    def sal(rows):
        return [float(r["salary_year"]) for r in rows if (r.get("salary_year") or "").replace(".", "").isdigit()]

    r2_by_src = {}
    for s in {r["source"] for r in r2}:
        sub = [r for r in r2 if r["source"] == s]
        r2_by_src[s] = {"rows": len(sub), "quantiles": pct(sal(sub)),
                        "salary_rate": round(len(sal(sub)) / len(sub), 4) if sub else 0}

    # 公司维度
    comp_count = Counter(r["company"] for r in r2 if r["company"] != "未披露")

    # 只看 IT 七族（剔除深圳全行业带来的“其他”）
    it = [r for r in r2 if r["job_family"] != "其他"]
    it_by_src = {}
    for s in {r["source"] for r in it}:
        sub = [r for r in it if r["source"] == s]
        it_by_src[s] = {"rows": len(sub), "quantiles": pct(sal(sub))}

    report = {
        "generated_for": "R3 韩尔洋 数据工程交接",
        "r1_official": {
            "rows": len(r1), "fill_rate": fill_rate(r1),
            "companies": dict(Counter(r["company"] for r in r1).most_common()),
            "cities": len({r["city"] for r in r1}),
            "families": dict(Counter(r["job_family"] for r in r1).most_common()),
            "jd_len_median": median([len(r["jd_text"]) for r in r1]),
            "salary_available": False,
        },
        "r2_platform": {
            "rows": len(r2), "fill_rate": fill_rate(r2),
            "by_source": r2_by_src,
            "distinct_companies_disclosed": len(comp_count),
            "cities": len({r["city"] for r in r2}),
            "families": dict(Counter(r["job_family"] for r in r2).most_common()),
            "jd_len_median": median([len(r["jd_text"]) for r in r2 if (r.get("jd_text") or "").strip()]),
        },
        "zhilian_it_2019": {
            "rows": len(zl), "quantiles": pct(sal(zl)),
            "note": "2017-2019 历史样本，仅作历史对照",
        },
        "r2_it_only": {
            "rows": len(it),
            "quantiles": pct(sal(it)),
            "by_source": it_by_src,
            "note": "只保留 IT 七族，剔除深圳全行业“其他”岗位后的正确 IT 口径",
        },
        "caveats": [
            "R1 无薪资字段：企业官网按契约全空，做薪资分位只能用 R2",
            "R2 中 zhilian_tianchi 为 2019 年数据，与 2025 年样本必须分层统计",
            "R2 有 1,788 条 company 为“未披露”（智联脱敏），企业维度分析只用 disclosed 部分",
            "R1 只覆盖 3 家企业（网易/腾讯/泛微），企业覆盖面窄",
            "深圳开放数据 5,206 条按国家职业分类大典归类，'其他' 占比高",
        ],
    }
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2)[:2000])


if __name__ == "__main__":
    main()
