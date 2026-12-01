"""把港股三家 supplement 的已校验读数并回 companies_full.json / companies.csv。

背景：merge_companies.py 只给网龙打了真值，腾讯与金蝶在 companies_full.json 里
employees/revenue 仍是空串；company_benchmark 过滤 `c.get("employees")`，于是
深圳任何规模都返回空池。本脚本按 stock_code 匹配 supplement 三行回填，幂等可重跑。

口径：只填 employees / revenue / rev_per_head / year；avg_pay 保持空
（IFRS 雇员福利 vs A 股现金口径不可比，页面按空值打"IFRS 不可比"徽标）。
"""
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUP = ROOT / "data/processed/r3_companies_hk_supplement.csv"
FULL = ROOT / "data/real/companies_full.json"
CSV = ROOT / "data/processed/companies.csv"


def main() -> None:
    with SUP.open(encoding="utf-8-sig") as f:
        sup = {r["stock_code"]: r for r in csv.DictReader(f)}
    print("supplement:", list(sup))

    d = json.loads(FULL.read_text(encoding="utf-8"))
    touched = []
    for c in d["companies"]:
        s = sup.get(c.get("stock_code"))
        if not s:
            continue
        pages = s.get("pages") or ""
        c["employees"] = int(s["employees"])
        c["revenue"] = float(s["revenue_yuan"])
        c["rev_per_head"] = float(s["rev_per_head_wan"])
        c["year"] = int(s["year"])   # 与 merge_companies 的类型契约一致，不回落成字符串
        prov = c.setdefault("provenance", {})
        prov["employees"] = f"annual_report_pdf({pages})"
        prov["revenue"] = f"annual_report_pdf({pages})"
        prov["rev_per_head"] = f"computed(revenue/employees, from supplement {pages})"
        touched.append((c["name"], c["employees"], c["rev_per_head"]))
    FULL.write_text(json.dumps(d, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    with CSV.open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
        fields = list(rows[0].keys())
    for r in rows:
        s = sup.get(r["stock_code"])
        if not s:
            continue
        r["employees"] = s["employees"]
        r["revenue"] = s["revenue_yuan"]
        r["rev_per_head"] = s["rev_per_head_wan"]
        r["year"] = s["year"]
    with CSV.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)

    print("回填:", touched)
    print("companies_full 12 行中仍有空 employees 的:",
          [c["name"] for c in d["companies"] if not c.get("employees")])
    print("companies.csv avg_pay 为空的（应为 3 家港股）:",
          [r["name"] for r in rows if not r.get("avg_pay")])


if __name__ == "__main__":
    main()
