"""R1 崔佳静版与助手版对比合并：
1) official_jobs：验证她的 200 条是否被 590 条覆盖（按 job_id / url）
2) skill_dict：以助手 137 标准词为主表，并入她的 532 别名
3) scenarios：S1–S10 docx 正文对比，给出保留建议
输出：data/processed/r1_merge/ 下的合并词典与对比报告
"""
from __future__ import annotations
from _paths import DELIV

import csv
import json
from difflib import SequenceMatcher
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HER = DELIV / "崔佳静"
MINE = DELIV / "R1_优化"
OUT = ROOT / "data" / "processed" / "r1_merge"
OUT.mkdir(parents=True, exist_ok=True)


def read_csv(p: Path) -> list[dict]:
    with p.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


report: dict = {}

# ---------------------------------------------------------- 1) 岗位表覆盖度
her_jobs = read_csv(HER / "official_jobs.csv")
my_jobs = read_csv(MINE / "official_jobs.csv")
her_ids = {r["job_id"] for r in her_jobs if r.get("job_id")}
my_ids = {r["job_id"] for r in my_jobs if r.get("job_id")}
her_urls = {r.get("url", "").strip() for r in her_jobs if r.get("url")}
my_urls = {r.get("url", "").strip() for r in my_jobs if r.get("url")}
url_cover = len(her_urls & my_urls) / max(1, len(her_urls))
cover = len(her_ids & my_ids) / max(1, len(her_ids))
report["official_jobs"] = {
    "her_rows": len(her_jobs),
    "my_rows": len(my_jobs),
    "her_companies": sorted({r["company"] for r in her_jobs}),
    "my_companies": sorted({r["company"] for r in my_jobs}),
    "job_id_overlap": round(cover, 4),
    "url_overlap": round(url_cover, 4),
    "her_only_ids": len(her_ids - my_ids),
    "her_only_urls": len(her_urls - my_urls),
    "her_requirement_empty": sum(1 for r in her_jobs if not r.get("requirement")),
    "my_requirement_empty": sum(1 for r in my_jobs if not r.get("requirement")),
    "verdict": ("她的 200 条按 url 已被 590 条覆盖，保留助手版"
                if url_cover >= 0.95 else
                f"按 url 仍有 {len(her_urls - my_urls)} 条她独有，需并表"),
}
print("[岗位表]", json.dumps(report["official_jobs"], ensure_ascii=False))

# ---------------------------------------------------------- 2) 技能词典合并
her_sk = read_csv(HER / "skill_dict.csv")
my_sk = read_csv(MINE / "R1-4_技能词典.csv")
print(f"[词典] 她 {len(her_sk)} 别名对 / 助手 {len(my_sk)} 标准词")

my_index = {r["skill_std"].lower(): r for r in my_sk}
merged = {r["skill_std"].lower(): dict(r) for r in my_sk}
added_alias = added_skill = 0

for row in her_sk:
    std = (row.get("标准词") or "").strip()
    alias = (row.get("别名") or "").strip()
    if not std or not alias:
        continue
    key = std.lower()
    if key in merged:
        cur = merged[key]["aliases"].strip()
        parts = [x for x in cur.replace("、", "|").split("|") if x.strip()]
        if alias.lower() not in {p.lower() for p in parts} and alias.lower() != key:
            parts.append(alias)
            merged[key]["aliases"] = "|".join(parts)
            added_alias += 1
    else:
        merged[key] = {
            "skill_id": "", "skill_std": std, "aliases": alias,
            "job_families": "", "primary_family": "", "skill_type": "",
            "corpus_freq": "",
        }
        added_skill += 1

# 补 skill_id
rows = list(merged.values())
existing = [r for r in rows if r["skill_id"]]
next_id = max(int(r["skill_id"].replace("SK", "")) for r in existing) + 1
for r in rows:
    if not r["skill_id"]:
        r["skill_id"] = f"SK{next_id:03d}"
        next_id += 1

fields = ["skill_id", "skill_std", "aliases", "job_families",
          "primary_family", "skill_type", "corpus_freq"]
with (OUT / "skill_dict_merged.csv").open("w", newline="", encoding="utf-8-sig") as f:
    w = csv.DictWriter(f, fieldnames=fields)
    w.writeheader()
    w.writerows(sorted(rows, key=lambda r: r["skill_id"]))

report["skill_dict"] = {
    "her_pairs": len(her_sk),
    "my_std_words": len(my_sk),
    "merged_rows": len(rows),
    "aliases_absorbed": added_alias,
    "her_only_std_added": added_skill,
}
print("[词典]", json.dumps(report["skill_dict"], ensure_ascii=False))

# ---------------------------------------------------------- 3) 场景 docx 对比
def docx_text(p: Path) -> str:
    from docx import Document
    d = Document(str(p))
    parts = [x.text.strip() for x in d.paragraphs if x.text.strip()]
    for t in d.tables:                      # 模拟企业文档正文多在表格里
        for row in t.rows:
            for cell in row.cells:
                txt = cell.text.strip()
                if txt:
                    parts.append(txt)
    return "\n".join(parts)


scen = []
for i in range(1, 11):
    hp = HER / "scenarios" / "scenarios" / f"S{i}_模拟企业文档.docx"
    mp = MINE / "tests" / "scenarios" / f"S{i}.docx"
    if not (hp.exists() and mp.exists()):
        scen.append({"case": f"S{i}", "error": "缺文件"})
        continue
    ht, mt = docx_text(hp), docx_text(mp)
    ratio = SequenceMatcher(None, ht, mt).ratio()
    scen.append({
        "case": f"S{i}",
        "her_chars": len(ht), "my_chars": len(mt),
        "similarity": round(ratio, 3),
        "keep": "助手版" if len(mt) >= len(ht) else "她的版",
    })

report["scenarios"] = scen
print("[场景]")
for s in scen:
    print("  ", s)

(OUT / "r1_merge_report.json").write_text(
    json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")

# ---------------------------------------------------------- 4) 岗位并表
if report["official_jobs"]["verdict"].startswith("按 url"):
    fields_j = list(my_jobs[0].keys())
    merged_jobs = [{k: r.get(k, "") for k in fields_j} for r in my_jobs]
    have = {r.get("url", "").strip() for r in my_jobs}
    for r in her_jobs:
        u = r.get("url", "").strip()
        if u and u not in have:
            merged_jobs.append({k: r.get(k, "") for k in fields_j})
            have.add(u)
    with (OUT / "official_jobs_merged.csv").open(
            "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fields_j)
        w.writeheader()
        w.writerows(merged_jobs)
    report["official_jobs"]["merged_rows"] = len(merged_jobs)
    print(f"[并表] 助手 {len(my_jobs)} + 她独有 "
          f"{len(merged_jobs)-len(my_jobs)} = {len(merged_jobs)} 条")

print(f"\n合并词典 -> {OUT / 'skill_dict_merged.csv'}")
