# -*- coding: utf-8 -*-
"""港股 supplement：披露易年报原文读数，权责发生制口径，单列不与 A 股混算。

每家都必须通过「分项相加 = 合计」自校；任一不通过即整行作废，不写半截数。
腾讯、金蝶为本轮新采；网龙转引 R3 材料，标 verified=false。
"""
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT_CSV = ROOT / "data" / "processed" / "r3_companies_hk_supplement.csv"
OUT_JSON = ROOT / "data" / "processed" / "r3_hk_evidence.json"

# 原文读数（单位：百万 / 千，见 evidence 页码）
ROWS = [
    {
        "company_id": "c01", "name": "腾讯控股", "stock_code": "0700.HK", "year": 2025,
        "currency": "RMB", "unit": "million",
        "revenue": 751766, "employees": 115849, "eb": 130699,
        "eb_parts": [82101, 31859, 8319, 8295, 125],
        "eb_items": "工资薪金及奖金 82,101 + 股份支付 31,859 + 退休金 8,319 + 福利医疗 8,295 + 培训 125",
        "pages": {"revenue": "p8", "employees": "p81", "eb": "p209"},
        "url": "https://www1.hkexnews.hk/listedco/listconews/sehk/2026/0409/2026040901231.pdf",
        "verified": True,
        "note": "含股份支付 31,859（占 24%）；剔除股份支付后 98,840 → 85.32 万元/人",
        "alt_calibers": "剔除股份支付 98,840 百万 → 85.32 万/人",
    },
    {
        "company_id": "c03", "name": "金蝶国际", "stock_code": "0268.HK", "year": 2025,
        "currency": "RMB", "unit": "thousand",
        "revenue": 7006036, "employees": 11294, "eb": 4273774,
        "eb_parts": [3566614, 51895, 550144, 105121],
        "eb_items": "工资津贴奖金 3,566,614 + 职工福利 51,895 + 退休金供款 550,144 + 股份支付 105,121",
        "pages": {"revenue": "p18", "employees": "p28/p73", "eb": "p179"},
        "url": "https://www1.hkexnews.hk/listedco/listconews/sehk/2026/0423/2026042300338.pdf",
        "verified": True,
        "note": "年报为中英双语，单位人民币千元",
    },
    {
        "company_id": "c09", "name": "网龙", "stock_code": "0777.HK", "year": 2025,
        "currency": "RMB", "unit": "million",
        "revenue": 4475, "employees": 3994, "eb": 1885,
        "eb_parts": [38, 1428, 177, 21, 221],
        "eb_items": "董事酬金 38 + 工资及其他福利 1,428 + 退休金供款 177 + 股份支付 21 + 遣散费 221",
        "pages": {"revenue": "p175", "employees": "p120", "eb": "p219"},
        "url": "https://www1.hkexnews.hk/listedco/listconews/sehk/2026/0428/2026042800524.pdf",
        "verified": True,
        "note": "员工 3,994 含兼职，全职 3,061（按全职算人均 61.58 万）；遣散费 221 属一次性，剔除后 1,664 → 41.66 万/人；R3 转引的 4,593 人 / 131.66 万对应 2024 年报（收入 6,047），非本年度",
        "alt_calibers": "全职 3,061 人 → 61.58 万/人；剔遣散费 1,664 百万 → 41.66 万/人；再剔股份支付 1,643 百万 → 41.13 万/人",
    },
]

out = []
for r in ROWS:
    if r["verified"]:
        s = sum(r["eb_parts"])
        assert s == r["eb"], f"{r['name']} 分项相加 {s} ≠ 合计 {r['eb']}"
        scale = 1e6 if r["unit"] == "million" else 1e3
        rev_yuan, eb_yuan = r["revenue"] * scale, r["eb"] * scale
        avg_eb = round(eb_yuan / r["employees"] / 10000, 2)
        rev_head = round(rev_yuan / r["employees"] / 10000, 2)
        check = "分项相加=合计 ✓"
    else:
        avg_eb = rev_head = ""
        check = "未复核"
    out.append({
        "company_id": r["company_id"], "name": r["name"], "stock_code": r["stock_code"],
        "year": r["year"], "currency": r["currency"],
        "revenue_yuan": r["revenue"] * (1e6 if r["unit"] == "million" else 1e3) if r["revenue"] else "",
        "employees": r["employees"],
        "employee_benefits_yuan": r["eb"] * (1e6 if r["unit"] == "million" else 1e3) if r["eb"] else "",
        "avg_benefits_wan": avg_eb, "rev_per_head_wan": rev_head,
        "caliber": "IFRS 权责发生制「雇员福利开支」，非现金口径",
        "eb_items": r["eb_items"], "self_check": check,
        "pages": "; ".join(f"{k}:{v}" for k, v in r["pages"].items()),
        "source_url": r["url"], "verified": r["verified"], "note": r["note"],
        "alt_calibers": r.get("alt_calibers", ""),
    })

FIELDS = list(out[0].keys())
with OUT_CSV.open("w", encoding="utf-8-sig", newline="") as f:
    w = csv.DictWriter(f, fieldnames=FIELDS)
    w.writeheader()
    w.writerows(out)

OUT_JSON.write_text(json.dumps({
    "meta": {
        "caliber_warning": "港股「雇员福利开支」为权责发生制，A 股「支付给职工以及为职工支付的现金」为收付实现制，"
                           "两者不可同表比较；因此本表单独存放，companies.csv 的 avg_pay 对港股保持空值。",
        "collected_at": "2026-11-26",
        "companies": len(out), "verified": sum(1 for r in out if r["verified"]),
    },
    "companies": out}, ensure_ascii=False, indent=1), encoding="utf-8")

for r in out:
    print(f"{r['name']:<6} {r['stock_code']:<9} 收入 {str(r['revenue_yuan'])[:12]:>12} 人 {r['employees']:>7} "
          f"人均福利 {str(r['avg_benefits_wan']):>7} 万 人均创收 {str(r['rev_per_head_wan']):>7} 万 {r['self_check']}")
print(f"\n写出 {OUT_CSV}")
