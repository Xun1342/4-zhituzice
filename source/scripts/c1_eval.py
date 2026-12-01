# -*- coding: utf-8 -*-
"""C1 回测：对 20 份真实企业逐一跑决策链路，只用公开代理评估。

输出：
  data/processsed/eval/c1_result.csv   逐份结果（给报告引用）
  data/processsed/eval/c1_summary.json 汇总（可跑率、口径覆盖率、法务条数分布）
"""
from __future__ import annotations

import csv
import json
import os
import statistics
import sys

ROOT = r"C:\Users\Wu\Desktop\zhitu-zhice"
sys.path.insert(0, ROOT)
os.environ.setdefault("ZHITU_DATASET", "real")
os.chdir(ROOT)

from src.agent import orchestrator  # noqa: E402

OUT = os.path.join(ROOT, "data", "processed", "eval")
os.makedirs(OUT, exist_ok=True)


def verdict(gap, offer):
    if offer is None:
        return "缺该城市场样本，报价未出（正确降级）"
    if gap is None:
        return "只验链路（年报无人均薪酬）"
    if gap <= -5:
        return "报价低于该企业全员人均 5 万以上，需复核岗位带宽"
    if gap < 5:
        return "与全员人均同量级"
    return "报价高于全员人均，注意成本"


def main():
    ds = json.load(open(os.path.join(ROOT, "data", "real", "c1_companies_20.json"), encoding="utf-8"))
    rows = []
    for it in ds["items"]:
        res = orchestrator.run(dict(it["context"]))
        b = (res.get("data") or {}).get("blocks") or {}
        sa = b.get("salary_advice") or []
        offers = [x.get("recommend") for x in sa if isinstance(x.get("recommend"), (int, float))]
        offer_wan = round(statistics.mean(offers) / 10000, 2) if offers else None
        annual = it.get("annual_avg_pay_wan")
        gap = round(annual - offer_wan, 2) if (annual and offer_wan) else None
        cnt = (b.get("compliance") or {}).get("counts") or {}
        exp = ((b.get("risks") or {}).get("exposure") or {})
        sig = (it.get("result") or {}).get("signals") or {}
        row = {
            "id": it["id"], "company": it["name"], "city": it["city"],
            "employees": it.get("employees") or "",
            "annual_avg_pay_wan": annual or "",
            "ok": bool(res.get("data") and b),
            "steps": (res.get("data") or {}).get("steps_used"),
            "degraded_n": len((res.get("data") or {}).get("degraded") or []),
            "total_wan": round(((b.get("budget") or {}).get("total") or 0) / 10000, 2),
            "offer_wan": offer_wan if offer_wan is not None else "",
            "gap_vs_annual_wan": gap if gap is not None else "",
            "legal": cnt.get("legal", ""), "todo": cnt.get("todo", ""),
            "competitor_available": bool((b.get("competitor") or {}).get("available")),
            "risk_basis": exp.get("basis") or "",
            "still_hiring": (sig.get("still_hiring") or {}).get("state") or "",
            "proxy_layers": len((it.get("result") or {}).get("available") or []),
            "verdict": verdict(gap, offer_wan),
        }
        rows.append(row)
        print(f"{row['id']} {row['company']:>6} ok={row['ok']} total={row['total_wan']:>7} "
              f"offer={row['offer_wan']} gap={row['gap_vs_annual_wan']} "
              f"legal={row['legal']} comp={row['competitor_available']} {row['verdict']}")

    csv_path = os.path.join(OUT, "c1_result.csv")
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    ok_n = sum(1 for r in rows if r["ok"])
    gaps = [r["gap_vs_annual_wan"] for r in rows if isinstance(r["gap_vs_annual_wan"], (int, float))]
    legal = [r["legal"] for r in rows if isinstance(r["legal"], int)]
    summary = {
        "dataset": ds["dataset"], "rows": len(rows), "runnable": ok_n,
        "runnable_rate": round(ok_n / len(rows), 3),
        "annual_pay_rows": len(gaps),
        "gap_mean_wan": round(statistics.mean(gaps), 2) if gaps else None,
        "gap_median_wan": round(statistics.median(gaps), 2) if gaps else None,
        "legal_per_case_mean": round(statistics.mean(legal), 2) if legal else None,
        "competitor_available_rate": round(sum(1 for r in rows if r["competitor_available"]) / len(rows), 3),
        "risk_basis_company_actual": sum(1 for r in rows if r["risk_basis"] == "company_actual"),
        "risk_basis_industry": sum(1 for r in rows if r["risk_basis"] == "industry_baseline"),
        "risk_skipped_no_headcount": sum(1 for r in rows if not r["risk_basis"]),
        "offer_missing": sum(1 for r in rows if r["offer_wan"] == ""),
        "budget_provided": 0,
        "still_hiring_states": {s: sum(1 for r in rows if r["still_hiring"] == s)
                                for s in sorted({r["still_hiring"] for r in rows})},
        "caveats": ds["caveats"],
    }
    with open(os.path.join(OUT, "c1_summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=1)
    print("\nSUMMARY", json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
