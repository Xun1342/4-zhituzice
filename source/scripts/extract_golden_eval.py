"""抽取黄金用例：生成 10 份 docx 并逐字段比对，算出真实命中率。

不预设结论——跑出来是多少就写多少；命中率不达标就改抽取规则，不改期望值。
"""
import json
from pathlib import Path

from docx import Document

ROOT = Path(__file__).resolve().parents[1]
GOLD = ROOT / "data" / "test" / "golden"
OUT = ROOT / "data" / "processed" / "extract_eval"

CASES = [
    {
        "id": "c01_标准企业文档",
        "paras": ["福州某软件公司基本情况说明",
                  "公司现有员工 120 人，其中研发 80 人，主要做企业级 SaaS。",
                  "本季度招聘预算 90 万元。",
                  "计划招聘后端开发 3 名，要求 Java 与 MySQL。",
                  "现有后端薪酬带宽 15k-22k，按 13 薪发放。",
                  "近 12 个月离职 18 人。"],
        "expect": {"employees": 120, "city": "福州", "budget": 900000,
                   "positions": [("后端开发", 3)], "salary_band": (195000, 286000),
                   "turnover_count": 18},
    },
    {
        "id": "c02_表格承载字段",
        "paras": ["公司基本信息如下表。"],
        "tables": [[["员工总数", "86 人"], ["所在城市", "厦门"],
                    ["本季度预算", "45 万元"], ["招聘岗位", "前端开发 2 名"]]],
        "expect": {"employees": 86, "city": "厦门", "budget": 450000,
                   "positions": [("前端开发", 2)]},
    },
    {
        "id": "c03_多岗位并发",
        "paras": ["现有员工 210 人，位于福州。",
                  "本季度预算 120 万元。",
                  "计划招聘后端开发 4 名，软件测试 2 名。",
                  "薪酬带宽 12k-20k。"],
        "expect": {"employees": 210, "city": "福州", "budget": 1200000,
                   "positions": [("后端开发", 4), ("软件测试", 2)],
                   "salary_band": (144000, 240000)},
    },
    {
        "id": "c04_缺预算应追问",
        "paras": ["公司现有员工 45 人，位于泉州。",
                  "计划招聘算法工程师 2 名。",
                  "薪酬带宽 25k-40k。"],
        "expect": {"employees": 45, "city": "泉州", "positions": [("算法工程师", 2)]},
        "expect_missing": ["budget"],
    },
    {
        "id": "c05_年薪口径",
        "paras": ["公司员工 320 人，位于深圳。",
                  "本季度可投入 200 万元。",
                  "现有薪酬带宽 30万-45万。",
                  "计划招聘数据开发 3 人。"],
        "expect": {"employees": 320, "city": "深圳", "budget": 2000000,
                   "salary_band": (300000, 450000)},
    },
    {
        "id": "c06_城市冲突",
        "paras": ["总部在福州，研发中心在厦门。",
                  "公司现有员工 150 人。",
                  "本季度预算 80 万元。",
                  "计划招聘后端开发 2 名。"],
        "expect": {"employees": 150, "budget": 800000},
    },
    {
        "id": "c07_分部门加总不符",
        "paras": ["公司员工总数 200 人。",
                  "研发部 120 人，市场部 50 人，职能部 20 人。",
                  "本季度预算 100 万元。",
                  "计划招聘后端开发 5 名。",
                  "薪酬带宽 18k-26k。"],
        "expect": {"employees": 200, "budget": 1000000},
        "expect_conflicts": ["分部门相加与总数不符"],
    },
    {
        "id": "c08_年度季度矛盾",
        "paras": ["公司现有员工 90 人，位于广州。",
                  "年度预算 120 万元。",
                  "本季度额度 20 万元。",
                  "计划招聘软件测试 3 名。",
                  "薪酬带宽 10k-15k。"],
        "expect": {"employees": 90, "city": "广州", "budget": 1200000},
        "expect_conflicts": ["年度与季度额度矛盾"],
    },
    {
        "id": "c09_缺城市应追问",
        "paras": ["公司现有员工 60 人。",
                  "本季度预算 50 万元。",
                  "计划招聘前端开发 2 名。",
                  "薪酬带宽 9k-14k。"],
        "expect": {"employees": 60, "budget": 500000, "positions": [("前端开发", 2)]},
        "expect_missing": ["city"],
    },
    {
        "id": "c10_含离职率与在职",
        "paras": ["公司现有员工 260 人，位于福州。",
                  "本季度预算 110 万元。",
                  "计划招聘算法工程师 3 名。",
                  "薪酬带宽 28k-42k。",
                  "近 12 个月离职率 14.5%，平均在职 2.3 年。"],
        "expect": {"employees": 260, "city": "福州", "budget": 1100000,
                   "positions": [("算法工程师", 3)], "salary_band": (336000, 504000)},
    },
]


def build_docx(case: dict) -> Path:
    doc = Document()
    doc.add_heading(case["id"], level=1)
    for p in case["paras"]:
        doc.add_paragraph(p)
    for ti, rows in enumerate(case.get("tables") or [], start=1):
        t = doc.add_table(rows=len(rows), cols=len(rows[0]))
        for ri, row in enumerate(rows):
            for ci, cell in enumerate(row):
                t.cell(ri, ci).text = cell
    path = GOLD / f"{case['id']}.docx"
    doc.save(str(path))
    return path


def _equal(field: str, got, want) -> bool:
    if field == "positions":
        if not isinstance(got, list):
            return False
        g = {(x.get("job_family"), x.get("headcount")) for x in got if isinstance(x, dict)}
        return set(want).issubset(g)
    if field == "salary_band":
        if not isinstance(got, dict):
            return False
        return all(abs(float(got.get(k) or 0) - v) <= max(10, v * 0.01) for k, v in (("min", want[0]), ("max", want[1])))
    if isinstance(want, (int, float)) and isinstance(got, (int, float)):
        return abs(float(got) - float(want)) <= max(1, float(want) * 0.01)
    return str(got) == str(want)


def run():
    import sys
    sys.path.insert(0, str(ROOT))
    from src.agent.extract import extract

    GOLD.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)
    rows, hits, misses, wrongs = [], 0, 0, 0

    for case in CASES:
        path = build_docx(case)
        r = extract(path)
        data = (r.get("data") or {}) if r.get("ok") else {}
        fields = data.get("fields") or {}
        missing = data.get("missing") or []
        conflicts = [c.get("type") for c in (data.get("conflicts") or [])]

        per = {"id": case["id"], "ok": bool(r.get("ok")), "detail": []}
        for f, want in case["expect"].items():
            if f not in fields:
                misses += 1
                per["detail"].append({"field": f, "status": "miss", "got": None, "want": want})
            elif _equal(f, fields[f].get("value"), want):
                hits += 1
                per["detail"].append({"field": f, "status": "hit", "got": fields[f].get("value"), "want": want})
            else:
                wrongs += 1
                per["detail"].append({"field": f, "status": "wrong", "got": fields[f].get("value"), "want": want})
        for f in case.get("expect_missing", []):
            if f in missing:
                hits += 1
                per["detail"].append({"field": f, "status": "missed_as_expected", "got": None, "want": "应追问"})
            else:
                wrongs += 1
                per["detail"].append({"field": f, "status": "over_extracted", "got": fields.get(f, {}).get("value"),
                                      "want": "应追问"})
        for c in case.get("expect_conflicts", []):
            if c in conflicts:
                hits += 1
                per["detail"].append({"field": "conflict", "status": "conflict_hit", "got": c, "want": c})
            else:
                wrongs += 1
                per["detail"].append({"field": "conflict", "status": "conflict_miss", "got": conflicts, "want": c})
        rows.append(per)

    total = hits + misses + wrongs
    rate = round(hits / total, 4) if total else 0.0
    rep = {"generated_at": "2026-11-25", "cases": len(CASES), "checks": total,
           "hit": hits, "miss": misses, "wrong": wrongs, "hit_rate": rate, "rows": rows}
    (OUT / "extract_eval.json").write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")

    md = ["# 文档字段抽取黄金用例结果", "",
          f"用例 {len(CASES)} 份　检查点 {total} 个　命中 **{hits}**　缺失 {misses}　错抽 {wrongs}　"
          f"命中率 **{rate:.1%}**（计划书门槛 90%）", "",
          "| 用例 | 检查点 | 结果 | 期望 | 实际 |", "|---|---|---|---|---|"]
    label = {"hit": "✓", "miss": "缺", "wrong": "错", "missed_as_expected": "✓ 按预期追问",
             "over_extracted": "错（不该抽到）", "conflict_hit": "✓ 冲突识别",
             "conflict_miss": "冲突未识别"}
    for r in rows:
        if not r["ok"]:
            md.append(f"| {r['id']} | — | 文档解析失败 | — | — |")
            continue
        for d in r["detail"]:
            got = json.dumps(d["got"], ensure_ascii=False) if not isinstance(d["got"], str) else d["got"]
            want = json.dumps(d["want"], ensure_ascii=False) if not isinstance(d["want"], str) else d["want"]
            md.append(f"| {r['id']} | {d['field']} | {label.get(d['status'], d['status'])} | {want} | {got} |")
    (OUT / "extract_eval.md").write_text("\n".join(md), encoding="utf-8")
    print(json.dumps({k: rep[k] for k in ("cases", "checks", "hit", "miss", "wrong", "hit_rate")}, ensure_ascii=False))


if __name__ == "__main__":
    run()
