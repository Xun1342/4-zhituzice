"""R3 交付清单校验：文件存在 / 行数 / 字段名 三项逐条比对。

目的不是"跑通就行"，而是让下一个人（或下一轮的我）在交接时能一眼看到
哪一项数据变了形状（行数漂移、字段缺失），而不是靠记忆断言"都对"。

用法：python scripts/check_r3_manifest.py
输出：data/processed/r3_manifest.json、data/processed/r3_manifest.md
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROC = ROOT / "data" / "processed"
REAL = ROOT / "data" / "real"


def jload(p: Path):
    return json.loads(p.read_text(encoding="utf-8-sig"))


def rows_of_csv(p: Path) -> list[dict]:
    with p.open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def check_json_obj(path: Path, key: str, want_min: int | None = None) -> dict:
    d = jload(path)
    obj = d.get(key)
    n = len(obj) if hasattr(obj, "__len__") else 0
    return {"rows": n, "fields": sorted(obj[0].keys()) if isinstance(obj, list) and obj else
            (sorted(obj.keys()) if isinstance(obj, dict) else []),
            "pass": n >= (want_min or 0)}


def check_list(path: Path, want_min: int | None = None) -> dict:
    d = jload(path)
    lst = d if isinstance(d, list) else d.get("profiles") or d.get("rows") or []
    return {"rows": len(lst), "fields": sorted(lst[0].keys()) if lst else [], "pass": len(lst) >= (want_min or 0)}


def check_csv(path: Path, want_min: int | None = None) -> dict:
    rs = rows_of_csv(path)
    return {"rows": len(rs), "fields": list(rs[0].keys()) if rs else [], "pass": len(rs) >= (want_min or 0)}


def check_jsonl(path: Path, want_min: int | None = None) -> dict:
    lines = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
    return {"rows": len(lines), "fields": sorted(lines[0].keys()) if lines else [], "pass": len(lines) >= (want_min or 0)}


ITEMS = [
    ("profiles 真实画像", REAL / "profiles.json", "list", 200,
     ["city", "job_family", "p25", "p50", "p75", "sample_size", "fallback_level"]),
    ("kb 知识库", REAL / "kb.jsonl", "jsonl", 180,
     ["kb_id", "text", "source"]),
    ("公司对标表", PROC / "companies.csv", "csv", 12,
     ["company_id", "name", "employees", "avg_pay", "rev_per_head", "rd_ratio"]),
    ("公司全量(含溯源)", REAL / "companies_full.json", "obj:companies", 12, []),
    ("行业工资", PROC / "r3_industry_wage.csv", "csv", 300,
     ["year", "region", "industry", "unit_type", "avg_wage"]),
    ("24 格定档", PROC / "r3_24cells.csv", "csv", 24,
     ["city", "job_family", "p25", "p50", "p75", "n_eff", "fallback_level", "fallback_path"]),
    ("异常清单", PROC / "r3_anomalies.csv", "csv", 0, []),
    ("OCR 比对", PROC / "r3_stats_ocr_compare.json", "ocr", 80, []),
    ("研发占比", PROC / "r3_rd_ratio.json", "rd", 9, []),
    ("港股 supplement", PROC / "r3_companies_hk_supplement.csv", "csv", 2, []),
    ("上下文包 v2", PROC / "context_package_v2.json", "dict", 3, []),
    ("质量报告", PROC / "quality_report.json", "obj:scopes", 3, []),
]

# 硬约束：形状一旦变了就是真问题，不是"数字变了而已"
HARD = {
    "公司对标表": {"exact_fields": 13},
    "24 格定档": {"exact_rows": 24, "exact_fields": 12},
    "OCR 比对": {"exact_rows": 80},
}

report = {"items": [], "pass": True}
for name, path, kind, want_min, key_fields in ITEMS:
    r = {"name": name, "path": str(path.relative_to(ROOT)), "exists": path.exists()}
    if not path.exists():
        r.update({"rows": 0, "fields": [], "pass": False})
        report["items"].append(r)
        report["pass"] = False
        continue
    try:
        if kind == "csv":
            r |= check_csv(path, want_min)
        elif kind == "jsonl":
            r |= check_jsonl(path, want_min)
        elif kind == "list":
            r |= check_list(path, want_min)
        elif kind == "ocr":
            d = jload(path)
            s = d.get("summary") or {}
            r |= {"rows": int(s.get("total_fields") or 0),
                  "fields": sorted(d.get("pages", [{}])[0].keys()) if d.get("pages") else [],
                  "pass": int(s.get("total_fields") or 0) == (want_min or 80)
                          and len(d.get("pages") or []) == 2
                          and int(s.get("correct_strict") or 0) == 77}
        elif kind == "rd":
            d = jload(path)
            comp = d.get("companies") or {}
            r |= {"rows": len(comp), "fields": sorted(comp.keys())[:6] if comp else [],
                  "pass": len(comp) == (want_min or 9)}
        elif kind.startswith("obj:"):
            r |= check_json_obj(path, kind.split(":", 1)[1], want_min)
        elif kind == "dict":
            d = jload(path)
            r |= {"rows": len(d), "fields": sorted(d.keys()), "pass": len(d) > 0}
        missing = [k for k in key_fields if k not in r["fields"]]
        if missing:
            r["missing_fields"] = missing
            r["pass"] = False
    except Exception as exc:  # noqa: BLE001
        r |= {"rows": 0, "fields": [], "pass": False, "error": str(exc)}
    h = HARD.get(name, {})
    if h.get("exact_rows") is not None and r["rows"] != h["exact_rows"]:
        r["pass"] = False
        r["shape_note"] = f"行数应为 {h['exact_rows']}，实际 {r['rows']}"
    if h.get("exact_fields") is not None and len(r["fields"]) != h["exact_fields"]:
        r["pass"] = False
        r["shape_note"] = f"字段数应为 {h['exact_fields']}，实际 {len(r['fields'])}"
    report["pass"] = report["pass"] and r["pass"]
    report["items"].append(r)

out = PROC / "r3_manifest.json"
out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

md = ["# R3 交付清单校验", "",
      f"总判定：**{'全部通过' if report['pass'] else '存在不合格项'}**", "",
      "| 项 | 文件 | 行数 | 字段数 | 结论 |", "|---|---|---|---|---|"]
for r in report["items"]:
    md.append(f"| {r['name']} | `{r['path']}` | {r['rows']} | {len(r['fields'])} | "
              f"{'✅' if r['pass'] else '❌ ' + str(r.get('shape_note') or r.get('missing_fields') or r.get('error') or '缺失')} |")
(PROC / "r3_manifest.md").write_text("\n".join(md) + "\n", encoding="utf-8")

print("总判定:", "PASS" if report["pass"] else "FAIL")
for r in report["items"]:
    print(f"  {'OK ' if r['pass'] else 'BAD'} {r['name']:<16} rows={r['rows']:<5} fields={len(r['fields'])}"
          + ("" if r["pass"] else f"  <<{r.get('shape_note') or r.get('missing_fields') or r.get('error')}"))
