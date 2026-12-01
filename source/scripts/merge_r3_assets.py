# -*- coding: utf-8 -*-
"""把韩尔洋 R3 材料并入本项目数据层。

三件事：
1. kb.jsonl 63 条 → 转成项目 kb 结构（kind/source/section/text/origin/is_mock），去重后追加
2. context_package.json 里的 4 家福州可比公司 → data/real/companies.json（13 字段契约）
3. industry_wage_trend → data/real/industry_wage.json（6 字段契约）

缺件如实记录：companies 12 家里 8 家、industry_wage 120 条里 116 条未随包提供。
"""
import json
import shutil
from pathlib import Path

ROOT = Path(r"C:\Users\Wu\Desktop\zhitu-zhice")
R3 = Path(r"C:\Users\Wu\Desktop\职途智策_交付物\韩尔洋")
OUT = ROOT / "data" / "processed" / "r3_merge_report.json"

KIND_MAP = {
    "统计局口径": ("caliber", "统计局口径"),
    "年报研发人员": ("market_fact", "年报研发人员"),
    "官网用人要求": ("market_fact", "官网用人要求"),
}


def norm(t: str) -> str:
    return "".join(ch for ch in str(t) if ch.isalnum())[:60]


def load_jsonl(p):
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def main():
    report = {}

    # ---------- 1. kb ----------
    ours = load_jsonl(ROOT / "data" / "real" / "kb.jsonl")
    ours_mock = load_jsonl(ROOT / "data" / "mock" / "kb.jsonl")
    r3 = load_jsonl(R3 / "kb.jsonl")

    seen = {norm(i.get("text")) for i in ours}
    added, skipped = [], 0
    next_no = len(ours) + 1
    for item in r3:
        key = norm(item.get("text"))
        if not key or key in seen:
            skipped += 1
            continue
        seen.add(key)
        kind, section = KIND_MAP.get(item.get("source_type"), ("market_fact", item.get("source_type") or "其他"))
        added.append({
            "kb_id": f"K{next_no:03d}",
            "kind": kind,
            "source": f"R3·{item.get('source_type')}",
            "section": section,
            "text": item.get("text"),
            "origin": "韩尔洋/R3 kb.jsonl",
            "is_mock": False,
            "tags": item.get("tags") or [],
            "source_locator": item.get("source_locator"),
            "added_at": item.get("added_at"),
        })
        next_no += 1

    # ---------- 2/3. 可比公司与行业工资 ----------
    ctx = json.loads((R3 / "context_package.json").read_text(encoding="utf-8"))
    comps, wage_rows, facts = [], [], []

    for c in ctx["comparable_companies"]["companies"]:
        emp = c.get("employees")
        pay = c.get("avg_pay_wan")
        rev_head = c.get("rev_per_head_wan")
        rec = {
            "company_id": c.get("company_id"), "name": c.get("name"),
            "stock_code": c.get("stock_code"), "industry": c.get("industry"),
            "city_hq": c.get("city_hq"), "employees": emp,
            "revenue": round(emp * rev_head, 2) if emp and rev_head else None,
            "cash_to_employees": round(emp * pay, 2) if emp and pay else None,
            "avg_pay": pay,
            "rev_per_head": rev_head, "rd_ratio": c.get("rd_ratio"),
            "year": c.get("year"), "source_url": c.get("source_url"),
            "comparable_for_avg_pay": bool(c.get("comparable_for_avg_pay")),
            "derived": "revenue/cash_to_employees 由 员工数×人均指标 反算，不是年报原值",
        }
        comps.append(rec)
        if pay:
            facts.append(f"福州可比公司 {c.get('name')}（{c.get('year')} 年报）：人均薪酬 {pay} 万元/年，"
                         f"人均创收 {rev_head} 万元/年，研发人员占比 {round((c.get('rd_ratio') or 0)*100,1)}%。"
                         f"口径为「支付给职工以及为职工支付的现金 ÷ 期末员工数」。")

    trend = ctx["industry_wage_trend"]
    for unit, series in trend["trend"].items():
        for s in series:
            wage_rows.append({
                "year": int(s["year"]), "unit_type": unit,
                "industry": trend["industry"], "region": trend["region"],
                "avg_wage": s["avg_wage_yuan"], "growth": s["growth"],
            })
            facts.append(f"{trend['region']}·{trend['industry']}·{unit} {s['year']} 年："
                         f"年平均工资 {s['avg_wage_yuan']:,.0f} 元，同比 {s['growth']*100:+.2f}%。"
                         f"按单位类型分列，不得与非私营/私营混求均值。")

    # 事实型条目也进 kb，让依据链能直接引用
    for f in facts:
        key = norm(f)
        if key in seen:
            continue
        seen.add(key)
        added.append({
            "kb_id": f"K{next_no:03d}", "kind": "market_fact", "source": "R3·context_package",
            "section": "可比公司与行业工资", "text": f, "origin": "韩尔洋/context_package.json",
            "is_mock": False, "tags": ["可比公司", "行业工资"],
        })
        next_no += 1

    # ---------- 落盘 ----------
    for target, base in ((ROOT / "data" / "real" / "kb.jsonl", ours),
                         (ROOT / "data" / "mock" / "kb.jsonl", ours_mock)):
        shutil.copy2(target, target.with_suffix(".jsonl.bak"))
        with target.open("w", encoding="utf-8") as f:
            for it in base + added:
                f.write(json.dumps(it, ensure_ascii=False) + "\n")

    (ROOT / "data" / "real" / "companies.json").write_text(
        json.dumps({"as_of": "2026-11-26", "note": "R3 companies.csv 12 家中 8 家（c01–c08）未随包提供，此处仅 c09–c12 福州 4 家",
                    "companies": comps}, ensure_ascii=False, indent=1), encoding="utf-8")
    (ROOT / "data" / "real" / "industry_wage.json").write_text(
        json.dumps({"as_of": "2026-11-26", "note": "R3 industry_wage.csv 120 条中仅福建省 IT 门类 4 条随包可见",
                    "rows": wage_rows}, ensure_ascii=False, indent=1), encoding="utf-8")

    report = {
        "kb": {"before": len(ours), "r3_total": len(r3), "added": len(added),
               "skipped_dup": skipped, "after": len(ours) + len(added)},
        "companies": {"added": len(comps), "expected": 12, "missing": "c01–c08 未随包"},
        "industry_wage": {"added": len(wage_rows), "expected": 120, "missing": "仅福建省 IT 门类 4 条"},
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
