"""R3 交付核查：工程内产物 vs 交付副本逐文件比对 + 关键数字复算。"""
import hashlib
import json
import csv
from pathlib import Path

ROOT = Path(r"C:\Users\Wu\Desktop\zhitu-zhice")
DELIV = Path(r"C:\Users\Wu\Desktop\职途智策_交付物\R3_优化版_2026-11-26")

PAIRS = [
    ("data/processed/companies.csv", "data/companies.csv"),
    ("data/real/companies_full.json", "data/companies_full.json"),
    ("data/processed/context_package_v2.json", "data/context_package_v2.json"),
    ("data/real/kb.jsonl", "data/kb.jsonl"),
    ("data/processed/profiles.json", "data/profiles.json"),
    ("data/processed/quality_report.json", "data/quality_report.json"),
    ("data/processed/quality_report.md", "data/quality_report.md"),
    ("data/processed/r3_24cells.csv", "data/r3_24cells.csv"),
    ("data/processed/r3_24cells.md", "data/r3_24cells.md"),
    ("data/processed/r3_anomalies.csv", "data/r3_anomalies.csv"),
    ("data/processed/r3_companies_hk_supplement.csv", "data/r3_companies_hk_supplement.csv"),
    ("data/processed/r3_hk_evidence.json", "data/r3_hk_evidence.json"),
    ("data/processed/r3_industry_wage.csv", "data/r3_industry_wage.csv"),
    ("data/processed/r3_manifest.json", "data/r3_manifest.json"),
    ("data/processed/r3_manifest.md", "data/r3_manifest.md"),
    ("data/processed/r3_rd_ratio.json", "data/r3_rd_ratio.json"),
    ("data/processed/r3_stats_ocr_compare.json", "data/r3_stats_ocr_compare.json"),
    ("data/processed/r3_stats_ocr_compare.md", "data/r3_stats_ocr_compare.md"),
    ("docs/data_dict.md", "data/data_dict.md"),
    ("src/agent/tools.py", "source/tools.py"),
    ("src/agent/orchestrator.py", "source/orchestrator.py"),
    ("src/web/api/routes.py", "source/routes.py"),
    ("src/web/templates/market.html", "source/market.html"),
    ("src/web/templates/workbench.html", "source/workbench.html"),
]


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()[:12]


print("== 1. 交付副本与工程内是否同源 ==")
bad = []
for src_name, dst_name in PAIRS:
    s, d = ROOT / src_name, DELIV / dst_name
    if not s.exists():
        print(f"  MISSING(工程) {src_name}")
        bad.append(src_name)
        continue
    if not d.exists():
        print(f"  MISSING(交付) {dst_name}")
        bad.append(dst_name)
        continue
    ok = sha(s) == sha(d)
    if not ok:
        bad.append(dst_name)
    print(f"  {'OK ' if ok else 'DIFF'} {dst_name:46s} {sha(d)}")
print("  不一致/缺失:", bad or "无")

print("\n== 2. 关键数字复算 ==")
kb = [json.loads(l) for l in (DELIV / "data/kb.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
kinds = {}
for r in kb:
    kinds[r["kind"]] = kinds.get(r["kind"], 0) + 1
print("  kb 条数:", len(kb), "| kind:", kinds, "| is_mock=true:", sum(1 for r in kb if r.get("is_mock")))
print("  policy 来源:", sorted({r["source"][:18] for r in kb if r["kind"] == "policy"}))

for name in ("companies.csv", "r3_24cells.csv", "r3_anomalies.csv", "r3_companies_hk_supplement.csv", "r3_industry_wage.csv"):
    with open(DELIV / "data" / name, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    print(f"  {name:36s} rows={len(rows):4d} cols={len(rows[0]) if rows else 0}")

prof = json.loads((DELIV / "data/profiles.json").read_text(encoding="utf-8"))
print("  profiles:", len(prof), "行 | 首行字段:", len(prof[0]) if isinstance(prof, list) else "dict")

ctx = json.loads((DELIV / "data/context_package_v2.json").read_text(encoding="utf-8"))
print("  context_package_v2 段数:", len(ctx) if isinstance(ctx, dict) else len(ctx))

rd = json.loads((DELIV / "data/r3_rd_ratio.json").read_text(encoding="utf-8"))
core = rd.get("companies", rd) if isinstance(rd, dict) else rd
print("  rd_ratio 公司数:", len(core) if hasattr(core, "__len__") else "?")

hk = json.loads((DELIV / "data/r3_hk_evidence.json").read_text(encoding="utf-8"))
print("  hk_evidence 键:", list(hk)[:6] if isinstance(hk, dict) else f"list {len(hk)}")

oc = json.loads((DELIV / "data/r3_stats_ocr_compare.json").read_text(encoding="utf-8"))
fields = oc.get("fields") or oc.get("rows") or []
print("  OCR 条数:", len(fields))

mani = json.loads((DELIV / "data/r3_manifest.json").read_text(encoding="utf-8"))
items = mani.get("items") or mani.get("checks") or []
for it in items:
    if any(str(x).lower().find("kb") >= 0 for x in (it.get("name"), it.get("file"), it.get("path"))):
        print("  manifest kb 项:", json.dumps(it, ensure_ascii=False))

qual = json.loads((DELIV / "data/quality_report.json").read_text(encoding="utf-8"))
scopes = qual.get("scopes") or {}
print("  quality scopes:", {k: (v.get("rows") or v.get("n")) for k, v in scopes.items()} if isinstance(scopes, dict) else scopes)
