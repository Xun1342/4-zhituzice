# -*- coding: utf-8 -*-
"""R4 自检：118 人 / 福州 / 招 3 个后端 / 预算 90 万 / 缺薪酬带宽。

四项：
1 抽取后追问不超过 3 个，且已读到的字段不重复问；
2 补全带宽后方案必须变，且变化能说出理由（报价从带宽折变成市场分位）；
3 故意让 salary_percentile 返回 error，流程仍要出八块并写降级；
4 岗位族过多时前置拦 1005，不跑到第 6 步才给残缺方案。

跑法：python scripts/selftest_r4.py
"""
from __future__ import annotations

import io
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["ZHITU_DATASET"] = "real"

from src.agent import orchestrator, tools  # noqa: E402
from src.common.response import tool_err  # noqa: E402
from src.web.app import create_app  # noqa: E402

results: list[tuple[str, str]] = []

# R9 起 blocks 从 8 块扩到 15 块（memo / roster / script / compliance / competitor / survey…），
# 自检要守的是"核心八块一块不少"，不是"总数恰好 8 块"，否则每加一块都得改测试。
CORE8 = {"summary", "hiring_plan", "salary_advice", "retention",
         "budget", "risks", "execution", "evidence"}


def eight_ok(blocks) -> bool:
    return bool(blocks) and CORE8.issubset(set(blocks))


def check(name: str, cond: bool, detail: str = "") -> None:
    results.append(("PASS" if cond else "FAIL", name if not cond else name, detail))


def main() -> int:
    app = create_app()
    app.config["TESTING"] = True
    c = app.test_client()

    doc = os.path.join(ROOT, "tests", "scenarios", "S1.docx")
    with open(doc, "rb") as f:
        up = (c.post("/api/upload", data={"file": (io.BytesIO(f.read()), "S1.docx")},
                     content_type="multipart/form-data").get_json() or {})
    fid = (up.get("data") or {}).get("file_id")
    ex = (c.post("/api/extract", json={"file_id": fid}).get_json() or {})
    d = ex.get("data") or {}
    fields, missing = d.get("fields") or {}, d.get("missing") or []
    questions = d.get("questions") or []
    print(f"抽取字段: {sorted(fields)}")
    print("positions =", fields.get("positions"))
    print(f"缺失: {missing}  冲突: {d.get('conflicts')}  追问 {len(questions)} 个")
    for q in questions:
        print("   -", q.get("field"), "|", q.get("ask"))

    check("1 追问≤3", len(questions) <= 3, f"{len(questions)} 个")
    asked = {q.get("field") for q in questions}
    check("2 已读字段不重复问", not (asked & set(fields)), f"重复={sorted(asked & set(fields))}")

    # 补全：只补带宽，其余用文档已读值
    cp = (c.post("/api/complete", json={
        "fields": fields, "answers": {"salary_band": {"min": 150000, "max": 220000}},
        "rounds_left": 2}).get_json() or {})
    merged = (cp.get("data") or {}).get("merged") or {}
    check("3 补全后可推演", (cp.get("data") or {}).get("can_plan") is True,
          str(cp.get("data") or {})[:80])

    # 路径 A：无带宽（把带宽删掉，用分位算）
    ctx_a = {k: v for k, v in merged.items() if k != "salary_band"}
    r1 = orchestrator.run(ctx_a)
    b1 = (r1.get("data") or {}).get("blocks") or {}
    check("4 缺带宽仍能出八块", eight_ok(b1), f"{sorted(b1)}")
    tr1 = (r1.get("data") or {}).get("trace") or []
    print("路径A trace:", [t["tool"] for t in tr1], f"steps={len(tr1)}")
    check("5 步数≤5", (r1.get("data") or {}).get("steps_used", 99) <= 5,
          f"steps={(r1.get('data') or {}).get('steps_used')}")

    # 路径 B：有带宽
    r2 = orchestrator.run(merged)
    b2 = (r2.get("data") or {}).get("blocks") or {}
    sa_a = (b1.get("salary_advice") or [{}])[0]
    sa_b = (b2.get("salary_advice") or [{}])[0]
    bc_a, bc_b = sa_a.get("band_check"), sa_b.get("band_check")
    check("6 补全带宽后判断有变化",
          bc_a == "企业未提供带宽，无法判断倒挂" and bool(bc_b) and "带宽" in bc_b,
          f"{bc_a} → {bc_b}")
    check("7 有分位时报价不带宽兜底", sa_a.get("recommend") == sa_b.get("recommend"),
          f"{sa_a.get('recommend')} → {sa_b.get('recommend')}")

    # 故障注入：分位工具直接报错
    orig = tools.TOOLS["salary_percentile"]
    tools.TOOLS["salary_percentile"] = lambda **kw: tool_err(1004, "模拟：分位服务不可用")
    try:
        r3 = orchestrator.run({**merged, "salary_band": {"min": 150000, "max": 220000}})
        b3 = (r3.get("data") or {}).get("blocks") or {}
        deg = (r3.get("data") or {}).get("degraded") or []
        check("8 工具报错仍出八块", eight_ok(b3), f"{sorted(b3)} keys")
        check("9 报错写进降级清单", any("分位服务不可用" in x for x in deg),
              f"{deg[:2]}")
        check("10 降级后仍给报价", bool((b3.get("salary_advice") or [{}])[0].get("recommend")),
              str((b3.get("salary_advice") or [{}])[0].get("recommend")))
    finally:
        tools.TOOLS["salary_percentile"] = orig

    # 超步数前置拦截
    over = orchestrator.run({"city": "福州", "budget": 900000,
                             "positions": [{"job_family": f, "headcount": 1} for f in
                                           ["后端开发", "前端开发", "算法工程师", "测试运维"]]})
    check("11 四族前置拦 1005", (over.get("error") or {}).get("code") == 1005,
          str(over.get("error")))

    fails = [x for x in results if x[0] == "FAIL"]
    for s, n, det in results:
        print(f"[{s}] {n}" + (f"  ← {det}" if s == "FAIL" else ""))
    print(f"\n{len(results) - len(fails)}/{len(results)} 通过")
    return 0 if not fails else 1


if __name__ == "__main__":
    raise SystemExit(main())
