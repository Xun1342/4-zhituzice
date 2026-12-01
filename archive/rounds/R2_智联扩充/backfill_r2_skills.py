# -*- coding: utf-8 -*-
"""对 R2 主表中 skills 为空的行，用 200 标准词词典从 jd_text 回填"""
import csv
import json
import pathlib

ROOT = pathlib.Path(r"C:\Users\Wu\Desktop\zhitu-zhice")
DICT = pathlib.Path(r"C:\Users\Wu\Desktop\职途智策_交付物\R1_合并\skill_dict_merged.csv")
CSV = ROOT / "data" / "raw" / "r2" / "r2_jobs_merged_v2.csv"
REPORT = ROOT / "data" / "processed" / "r2" / "skill_backfill_report.json"

FIELDS = ["job_id", "source", "company", "job_title", "job_family", "city",
          "salary_min", "salary_max", "salary_months", "salary_raw", "salary_year",
          "work_year", "education", "skills", "jd_text", "company_size",
          "publish_time", "url", "crawl_time"]


def load_words():
    words = []
    with DICT.open(encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            v = (r.get("skill_std") or "").strip()
            if v and len(v) >= 2:
                words.append(v)
    return sorted(set(words), key=len, reverse=True)


def main():
    words = load_words()
    low = [(w, w.lower()) for w in words]
    rows = []
    with CSV.open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))

    filled = 0
    by_source = {}
    for r in rows:
        if (r.get("skills") or "").strip():
            continue
        text = (r.get("jd_text") or "").lower()
        if not text:
            continue
        hit = [w for w, lw in low if lw in text]
        if hit:
            r["skills"] = "|".join(dict.fromkeys(hit[:15]))
            filled += 1
            by_source[r["source"]] = by_source.get(r["source"], 0) + 1

    with CSV.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)

    total = len(rows)
    with_skill = sum(1 for r in rows if (r.get("skills") or "").strip())
    report = {
        "total": total,
        "backfilled": filled,
        "with_skill_after": with_skill,
        "coverage_after": round(with_skill / total, 4) if total else 0,
        "backfill_by_source": by_source,
        "dict_words": len(words),
    }
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
