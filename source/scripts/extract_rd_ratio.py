# -*- coding: utf-8 -*-
"""补 9 家研发人员占比：双路取证 + 互校。

路径 A：直接读年报披露的「研发人员数量占公司总人数的比例」
路径 B：研发人员数量 ÷ 在职员工数量合计（我们人均薪酬用的同一分母）
两者差 > 0.5 个百分点判分母冲突，如实记录，不取平均。

输出：data/processed/r3_rd_ratio.json，并回填 r3_companies_ashare.csv 的 rd_ratio
"""
import csv
import json
import re
from pathlib import Path

import pdfplumber

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw" / "r3_annual"
ASHARE = ROOT / "data" / "processed" / "r3_companies_ashare.csv"
OUT = ROOT / "data" / "processed" / "r3_rd_ratio.json"

NAMES = {"600588": "用友", "600718": "东软", "603927": "中科软", "603039": "泛微",
         "002230": "科大讯飞", "301236": "软通", "000997": "新大陆",
         "002396": "星网锐捷", "603383": "顶点"}

INT = r"(\d{1,3}(?:,\d{3})*|\d+)"
PAT_PEOPLE = [
    r"公司研发人员的数量" + INT,
    r"研发人员数量(?:（人）|\(人\))" + INT,
    r"研发人员(?:数量|人数)合计" + INT,
]
PAT_PCT = [
    r"研发人员数量占(?:公司)?(?:总人数|职工总数|员工总数)?的?比例(?:（%）|\(%\))?\s*([\d.]+)",
    r"研发人员数量占比\s*([\d.]+)",
    r"研发人员占(?:公司)?(?:总人数|员工总数|职工总数)的?比例(?:（%）)?\s*([\d.]+)",
]


def flat(t):
    return re.sub(r"[ \t]+", "", t or "")


emp = {}
with ASHARE.open(encoding="utf-8-sig") as f:
    for r in csv.DictReader(f):
        emp[r["stock_code"]] = int(r["employees"]) if r["employees"] else None

res = {}
for code, nm in NAMES.items():
    pdfs = sorted(RAW.glob(f"{code}_*.pdf"))
    if not pdfs:
        continue
    p = pdfs[-1]
    people = pct_direct = None
    pg_people = pg_pct = None
    with pdfplumber.open(p) as doc:
        for i, page in enumerate(doc.pages):
            t = flat(page.extract_text() or "")
            if "研发人员" not in t:
                continue
            if people is None:
                for pat in PAT_PEOPLE:
                    m = re.search(pat, t)
                    if m:
                        people, pg_people = int(m.group(1).replace(",", "")), i + 1
                        break
            if pct_direct is None:
                for pat in PAT_PCT:
                    m = re.search(pat, t)
                    if m:
                        v = float(m.group(1))
                        pct_direct, pg_pct = (v / 100 if v > 1 else v), i + 1
                        break
            if people is not None and pct_direct is not None:
                break

    e = emp.get(code)
    pct_calc = round(people / e, 4) if people and e else None
    item = {"name": nm, "pdf": p.name, "rd_people": people,
            "rd_pct_disclosed": pct_direct, "employees_used": e,
            "rd_pct_calc": pct_calc,
            "locator_people": f"p{pg_people}" if pg_people else None,
            "locator_pct": f"p{pg_pct}" if pg_pct else None}
    if pct_direct is not None and pct_calc is not None:
        diff_pp = abs(pct_direct - pct_calc) * 100
        item["diff_pp"] = round(diff_pp, 2)
        item["conflict"] = diff_pp > 0.5
        if item["conflict"]:
            implied = round(people / pct_direct) if pct_direct else None
            item["implied_denominator"] = implied
            item["note"] = (f"披露比例 {pct_direct:.2%} 反推分母 {implied} 人，"
                            f"与在职员工合计 {e} 人不同；两个分母并存，人均薪酬仍用 {e}（合并报表口径）")
    res[code] = item
    print(f"{nm:<5} 研发人数 {str(people):>6} | 披露 {pct_direct if pct_direct is None else f'{pct_direct:.2%}':>7} "
          f"| 复算 {pct_calc if pct_calc is None else f'{pct_calc:.2%}':>7} | "
          f"差 {item.get('diff_pp', '-')} pp {'⚠冲突' if item.get('conflict') else ''}")

OUT.write_text(json.dumps({"meta": {"method": "披露比例 vs 人数/员工数 双路互校",
                                    "caliber": "rd_ratio = 研发人员数量 ÷ 在职员工数量合计（与人均薪酬同分母）"},
                           "companies": res}, ensure_ascii=False, indent=1), encoding="utf-8")

# 回填 CSV：优先用披露比例（若与复算一致），冲突时用复算并留冲突标记
rows = list(csv.DictReader(open(ASHARE, encoding="utf-8-sig")))
fields = list(rows[0].keys())
for r in rows:
    it = res.get(r["stock_code"])
    if not it:
        continue
    r["rd_ratio"] = it["rd_pct_calc"] if it.get("conflict") or it["rd_pct_calc"] is not None else it["rd_pct_disclosed"]
with open(ASHARE, "w", encoding="utf-8-sig", newline="") as f:
    w = csv.DictWriter(f, fieldnames=fields)
    w.writeheader()
    w.writerows(rows)
print(f"\n已回填 {ASHARE}")
