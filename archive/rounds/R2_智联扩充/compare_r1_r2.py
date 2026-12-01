# -*- coding: utf-8 -*-
"""R1（企业官网）与 R2（招聘平台）跨模块对比分析"""
import csv
import json
import pathlib
from collections import Counter
from statistics import median, mean

ROOT = pathlib.Path(r"C:\Users\Wu\Desktop\zhitu-zhice")
R1 = ROOT / "data" / "raw" / "r1_web" / "official_jobs_merged_v2.csv"
R2 = ROOT / "data" / "raw" / "r2" / "r2_jobs_merged_v2.csv"
OUT = ROOT / "data" / "processed" / "compare_r1_r2.json"


def load(p):
    with p.open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def profile(rows, label):
    n = len(rows)
    fams = Counter(r["job_family"] for r in rows)
    cities = Counter(r["city"] for r in rows)
    comps = Counter(r["company"] for r in rows)
    jd = [len(r.get("jd_text") or "") for r in rows if (r.get("jd_text") or "").strip()]
    sal = [r for r in rows if (r.get("salary_year") or "").strip()]
    skills = [r for r in rows if (r.get("skills") or "").strip()]
    wy = [r for r in rows if (r.get("work_year") or "").strip()]
    edu = [r for r in rows if (r.get("education") or "").strip()]
    return {
        "label": label,
        "rows": n,
        "company_count": len(comps),
        "top_companies": comps.most_common(5),
        "city_count": len(cities),
        "top_cities": cities.most_common(6),
        "families": dict(fams.most_common()),
        "jd_len_median": median(jd) if jd else 0,
        "jd_len_mean": round(mean(jd), 1) if jd else 0,
        "jd_missing": n - len(jd),
        "salary_disclosure_rate": round(len(sal) / n, 4) if n else 0,
        "skill_coverage": round(len(skills) / n, 4) if n else 0,
        "avg_skills_per_row": round(sum(len((r.get("skills") or "").split("|")) for r in skills) / len(skills), 2) if skills else 0,
        "work_year_coverage": round(len(wy) / n, 4) if n else 0,
        "education_coverage": round(len(edu) / n, 4) if n else 0,
    }


def main():
    r1 = load(R1)
    r2 = load(R2)
    a = profile(r1, "R1 企业官网（含崔佳静 200 + 网易 2591）")
    b = profile(r2, "R2 招聘平台（牛客 + 深圳开放 + 智联IT）")

    # 重叠度：同城市标题交集
    def norm(t):
        return "".join(t.lower().split())
    r1set = {(r["city"], norm(r["job_title"])) for r in r1}
    r2set = {(r["city"], norm(r["job_title"])) for r in r2}
    inter = r1set & r2set

    fam_r1 = a["families"]
    fam_r2 = b["families"]
    allfams = sorted(set(fam_r1) | set(fam_r2))
    fam_table = []
    for f in allfams:
        c1, c2 = fam_r1.get(f, 0), fam_r2.get(f, 0)
        fam_table.append({
            "family": f,
            "r1": c1, "r1_share": round(c1 / len(r1), 4) if r1 else 0,
            "r2": c2, "r2_share": round(c2 / len(r2), 4) if r2 else 0,
        })

    out = {
        "r1": a, "r2": b,
        "title_city_overlap": {
            "r1_pairs": len(r1set), "r2_pairs": len(r2set),
            "intersection": len(inter),
            "overlap_rate_vs_r1": round(len(inter) / len(r1set), 4) if r1set else 0,
        },
        "family_comparison": fam_table,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2)[:2200])


if __name__ == "__main__":
    main()
