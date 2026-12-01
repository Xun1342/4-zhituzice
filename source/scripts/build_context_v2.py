# -*- coding: utf-8 -*-
"""R3-6：三源融合上下文包（企业可比 + 岗位分位 + 行业工资趋势）。

调用方式：build(city, employees, job_family)
规模带：优先取员工数在本企业的 0.5–2.0 倍区间；同城同规模不足 2 家时放宽到同城全部并在 relaxed 里标注。
输出：data/processed/context_package_v2.json（含默认示例：福州 / 120 人 / 后端）
"""
import json
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REAL = ROOT / "data" / "real"
OUT = ROOT / "data" / "processed" / "context_package_v2.json"


def load(name):
    return json.loads((REAL / name).read_text(encoding="utf-8"))


COMPANIES = load("companies_full.json")["companies"]  # 已复核版（含 provenance）；旧的 companies.json 是 R3 转引口径
PROFILES = load("profiles.json")
WAGE = load("industry_wage.json")["rows"]


def comparable(city: str, employees: float | None):
    same_city = [c for c in COMPANIES if c.get("city_hq") == city]
    relaxed = False
    if employees:
        lo, hi = employees * 0.5, employees * 2.0
        banded = [c for c in same_city if c.get("employees") and lo <= c["employees"] <= hi]
        if len(banded) >= 2:
            return banded, False, f"同城同规模（{employees:.0f} 人的 0.5–2.0 倍：{lo:.0f}–{hi:.0f} 人）"
        relaxed = True
        return same_city, True, (f"同城同规模区间 {lo:.0f}–{hi:.0f} 人内可比公司不足 2 家，"
                                 f"已放宽到同城全部（{len(same_city)} 家），规模差异需在结论里说明")
    return same_city, True, "未提供员工数，按同城全部可比公司"


def benchmark(city: str, family: str):
    cands = [r for r in PROFILES
             if r["city"] == city and r["job_family"] == family and r.get("level") == "CURRENT"]
    if not cands:
        return {"found": False, "reason": f"{city}·{family} 无当期同城同族格"}
    r = cands[0]
    return {
        "found": True, "city": city, "job_family": family,
        "p25": r["p25"], "p50": r["p50"], "p75": r["p75"],
        "sample_size": r["sample_size"], "n_eff": r.get("n_eff"),
        "fallback_level": r["fallback_level"], "era": r.get("era", "current"),
        "basis": r.get("basis"), "method": r.get("method"), "note": r.get("note"),
        "updated_at": r.get("updated_at"),
    }


def build(city: str, employees: float | None, family: str) -> dict:
    comps, relaxed, why = comparable(city, employees)
    bm = benchmark(city, family)
    trend = [w for w in WAGE if "福建" in str(w.get("region", ""))]
    return {
        "meta": {
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "as_of_data": "2026-11-24",
            "salary_unit": "万元/年（中位月薪 × 发薪月数 ÷ 10000，含年终）",
            "input": {"city": city, "employees": employees, "job_family": family},
            "sources": ["companies.json（年报 R3）", "profiles.json（平台实采 v5）",
                        "industry_wage.json（统计局 R3）"],
            "gaps": ["companies 仅 4 家（c09–c12），c01–c08 未随包",
                     "industry_wage 仅福建省 IT 门类 4 条，其余 116 条未随包"],
        },
        "comparable_companies": {
            "city": city, "scale_rule": why, "relaxed": relaxed,
            "count": len(comps),
            "companies": [{k: c.get(k) for k in
                           ("company_id", "name", "stock_code", "industry", "employees",
                            "avg_pay", "rev_per_head", "rd_ratio", "year", "comparable_for_avg_pay")}
                          for c in comps],
            "note": "人均薪酬口径为「支付给职工以及为职工支付的现金 ÷ 期末员工数」；港股按权责发生制留空，不参与比较",
        },
        "salary_benchmark": bm,
        "industry_wage_trend": {
            "industry": "信息传输、软件和信息技术服务业", "region": "福建省",
            "rows": trend,
            "note": "单位为元/年，仅作基准尺子；非私营与私营分列，不得混求均值",
        },
    }


if __name__ == "__main__":
    pkg = build("福州", 120, "后端")
    OUT.write_text(json.dumps(pkg, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"写出 {OUT}")
    print("可比公司:", [(c["name"], c["employees"], c["avg_pay"]) for c in pkg["comparable_companies"]["companies"]])
    print("规模口径:", pkg["comparable_companies"]["scale_rule"], "| relaxed:", pkg["comparable_companies"]["relaxed"])
    print("分位:", {k: pkg["salary_benchmark"].get(k) for k in ("p25", "p50", "p75", "n_eff", "fallback_level", "era")})
    print("行业工资条数:", len(pkg["industry_wage_trend"]["rows"]))
