# -*- coding: utf-8 -*-
"""对王昊(R2)、崔佳静(R1)原始交付做交接前结构校验"""
import csv
import hashlib
import json
import pathlib
from _paths import DELIV, ROOT

D = DELIV
WANG = D / "王昊"
CUI = D / "崔佳静"
MINE_PARSE = ROOT / "src" / "parse_salary.py"

CONTRACT = ["job_id", "source", "company", "job_title", "job_family", "city",
            "salary_min", "salary_max", "salary_months", "salary_raw", "salary_year",
            "work_year", "education", "skills", "jd_text", "company_size",
            "publish_time", "url", "crawl_time"]


def md5(p):
    return hashlib.md5(p.read_bytes()).hexdigest() if p.exists() else ""


def inspect_csv(p, name):
    if not p.exists():
        return {"file": name, "exists": False}
    with p.open(encoding="utf-8-sig") as f:
        rd = csv.DictReader(f)
        header = rd.fieldnames or []
        rows = list(rd)
    nonempty = {}
    for c in header:
        nonempty[c] = round(sum(1 for r in rows if (r.get(c) or "").strip()) / len(rows), 4) if rows else 0
    return {
        "file": name, "exists": True, "rows": len(rows), "columns": len(header),
        "header": header,
        "missing_contract_fields": [c for c in CONTRACT if c not in header],
        "extra_fields": [c for c in header if c not in CONTRACT],
        "nonempty_rate": nonempty,
    }


out = {}

# ---- 王昊 ----
out["wang"] = {
    "jobs_csv": inspect_csv(WANG / "jobs.csv", "jobs.csv"),
    "sources_csv": inspect_csv(WANG / "sources.csv", "sources.csv"),
    "parse_salary_md5": md5(WANG / "parse_salary.py"),
    "parse_salary_md5_mine": md5(MINE_PARSE) if MINE_PARSE.exists() else "N/A",
    "parse_salary_identical": md5(WANG / "parse_salary.py") == md5(MINE_PARSE) if MINE_PARSE.exists() else None,
    "dup_files": sorted([p.name for p in WANG.iterdir() if "(" in p.name and ")" in p.name]),
    "checkpoint_kb": round((WANG / "checkpoint.json").stat().st_size / 1024, 2) if (WANG / "checkpoint.json").exists() else None,
    "benchmark_rows": None,
}
bp = WANG / "benchmark_mohrss_2025.csv"
if bp.exists():
    with bp.open(encoding="utf-8-sig") as f:
        out["wang"]["benchmark_rows"] = len(list(csv.DictReader(f)))

# ---- 崔佳静 ----
out["cui"] = {
    "official_jobs_csv": inspect_csv(CUI / "official_jobs.csv", "official_jobs.csv"),
    "skill_dict_csv": inspect_csv(CUI / "skill_dict.csv", "skill_dict.csv"),
    "failures_json_size": (CUI / "official_jobs_failures.json").stat().st_size if (CUI / "official_jobs_failures.json").exists() else None,
}
# manifest 引用完整性
mp = CUI / "manifest.json"
if mp.exists():
    man = json.loads(mp.read_text(encoding="utf-8"))
    out["cui"]["manifest_keys"] = list(man.keys())[:12] if isinstance(man, dict) else f"list/{len(man)}"
    refs = []
    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                if isinstance(v, str) and ("." in v) and len(v) < 120 and not v.startswith("http"):
                    refs.append(v)
                else:
                    walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(man)
    uniq = sorted(set(refs))
    missing = [r for r in uniq if not (CUI / r).exists() and not (CUI / "scenarios" / "scenarios" / r).exists()]
    out["cui"]["manifest_refs"] = len(uniq)
    out["cui"]["manifest_missing_refs"] = missing[:20]

# scenarios 结构
sc = CUI / "scenarios" / "scenarios"
out["cui"]["scenarios_flat_dir_exists"] = (CUI / "scenarios" / "scenarios").exists()
out["cui"]["scenarios_docx_count"] = len(list(sc.glob("*.docx")) if sc.exists() else [])
out["cui"]["scenarios_nested_duplicate"] = (CUI / "scenarios" / "scenarios" / "scenarios").exists()

P = D / "R2_智联扩充"
out["final_assets"] = {
    "r2_merged": inspect_csv(P / "r2_jobs_merged_v2.csv", "r2_jobs_merged_v2.csv")["rows"] if (P / "r2_jobs_merged_v2.csv").exists() else None,
    "r1_merged": inspect_csv(D / "R1_官网扩充" / "official_jobs_merged_v2.csv", "official_jobs_merged_v2.csv")["rows"],
}

RP = ROOT / "data" / "processed" / "handover_check.json"
RP.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(out, ensure_ascii=False, indent=2)[:2600])
