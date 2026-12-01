# -*- coding: utf-8 -*-
"""把 9 家 A 股真采结果 + R3 的网龙合成契约版 companies.csv（c01–c12，严格 13 字段）。

行业口径统一按《国民经济行业分类》(GB/T 4754-2017) 门类，不用营销式标签。
未取得的公司保留空值，source_url 填官方检索入口，绝不填估算数字。
"""
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASHARE = ROOT / "data" / "processed" / "r3_companies_ashare.csv"
R3CTX = Path(r"C:\Users\Wu\Desktop\职途智策_交付物\韩尔洋\context_package.json")
OUT = ROOT / "data" / "processed" / "companies.csv"
OUT_JSON = ROOT / "data" / "real" / "companies_full.json"

FIELDS = ["company_id", "name", "stock_code", "industry", "city_hq", "employees", "revenue",
          "cash_to_employees", "avg_pay", "rev_per_head", "rd_ratio", "year", "source_url"]

SLOTS = [
    ("c01", "腾讯控股", "0700.HK", "软件和信息技术服务业", "深圳"),
    ("c02", "用友网络", "600588.SH", "软件和信息技术服务业", "北京"),
    ("c03", "金蝶国际", "0268.HK", "软件和信息技术服务业", "深圳"),
    ("c04", "科大讯飞", "002230.SZ", "软件和信息技术服务业", "合肥"),
    ("c05", "东软集团", "600718.SH", "软件和信息技术服务业", "沈阳"),
    ("c06", "中科软", "603927.SH", "软件和信息技术服务业", "北京"),
    ("c07", "软通动力", "301236.SZ", "软件和信息技术服务业", "北京"),
    ("c08", "泛微网络", "603039.SH", "软件和信息技术服务业", "上海"),
    ("c09", "网龙", "0777.HK", "软件和信息技术服务业", "福州"),
    ("c10", "新大陆", "000997.SZ", "计算机、通信和其他电子设备制造业", "福州"),
    ("c11", "星网锐捷", "002396.SZ", "计算机、通信和其他电子设备制造业", "福州"),
    ("c12", "顶点软件", "603383.SH", "软件和信息技术服务业", "福州"),
]

GAPS = {
    "0700.HK": "年报已取（披露易 2026-04-09 公告），雇员福利开支 130,699 百万元、员工 115,849 人；"
               "但港股为权责发生制「雇员福利开支」，与 A 股「支付给职工…现金」非同一口径，"
               "混用会系统性高估，故 avg_pay 留空，读数见 r3_companies_hk_supplement.csv",
    "0268.HK": "年报已取（披露易 2026-04-23 公告），职工福利开支 4,273,774 千元、员工 11,294 人；"
               "口径同上不可比，avg_pay 留空，读数见 r3_companies_hk_supplement.csv",
}

HK_URL = {
    "0700.HK": "https://www1.hkexnews.hk/listedco/listconews/sehk/2026/0409/2026040901231.pdf",
    "0268.HK": "https://www1.hkexnews.hk/listedco/listconews/sehk/2026/0423/2026042300338.pdf",
    "0777.HK": "https://www1.hkexnews.hk/listedco/listconews/sehk/2026/0428/2026042800524.pdf",
}

# 派生字段溯源：区分「年报原文读出」与「由两量算出」，避免下次换口径时整表连锁失真
PROV_PDF = {
    "employees": "annual_report_pdf", "revenue": "annual_report_pdf",
    "cash_to_employees": "annual_report_pdf", "rd_ratio": "annual_report_pdf",
    "avg_pay": "computed(cash_to_employees/employees)",
    "rev_per_head": "computed(revenue/employees)",
}
PROV_NETDRAGON = {
    "employees": "annual_report_pdf(p120)", "revenue": "annual_report_pdf(p175)",
    "cash_to_employees": "missing(港股无此科目)", "rd_ratio": "missing",
    "avg_pay": "missing(口径不可比)", "rev_per_head": "computed(revenue/employees)",
}

rows = {}
with ASHARE.open(encoding="utf-8-sig") as f:
    for r in csv.DictReader(f):
        rows[r["stock_code"]] = r

netdragon = None
# 优先读自家已复核的 supplement（网龙 2025 年报 p175/p120/p219 原文，分项相加=1,885 已自校）
SUPP = ROOT / "data" / "processed" / "r3_companies_hk_supplement.csv"
if SUPP.exists():
    with SUPP.open(encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if r["stock_code"].startswith("0777"):
                netdragon = {
                    "employees": r.get("employees") or "",
                    "revenue": r.get("revenue_yuan") or "",
                    "rev_per_head_wan": r.get("rev_per_head_wan") or "",
                    "year": r.get("year") or "",
                    "source_url": r.get("source_url") or "",
                }
                break
if netdragon is None and R3CTX.exists():
    js = json.loads(R3CTX.read_text(encoding="utf-8"))
    for c in js["comparable_companies"]["companies"]:
        if c["stock_code"].startswith("0777"):
            netdragon = c

out = []
for cid, name, code, industry, city in SLOTS:
    base = {"company_id": cid, "name": name, "stock_code": code, "industry": industry,
            "city_hq": city, "employees": "", "revenue": "", "cash_to_employees": "",
            "avg_pay": "", "rev_per_head": "", "rd_ratio": "", "year": "", "source_url": ""}
    key = code.split(".")[0]
    if key in rows:
        r = rows[key]
        for k in ("employees", "revenue", "cash_to_employees", "avg_pay", "rev_per_head", "rd_ratio", "year", "source_url"):
            base[k] = r.get(k, "")
        base["provenance"] = dict(PROV_PDF)
    elif code.startswith("0777") and netdragon:
        base["employees"] = int(float(netdragon["employees"])) if netdragon.get("employees") else ""
        base["revenue"] = int(float(netdragon["revenue"])) if netdragon.get("revenue") else ""
        base["avg_pay"] = ""          # 港股口径不可比，留空不猜
        base["rev_per_head"] = netdragon.get("rev_per_head_wan") or ""
        base["rd_ratio"] = netdragon.get("rd_ratio") or ""
        base["year"] = netdragon.get("year") or ""
        base["source_url"] = netdragon.get("source_url") or ""
        base["provenance"] = dict(PROV_NETDRAGON)
    else:
        base["source_url"] = HK_URL.get(code, "https://www.hkexnews.hk")
        base["provenance"] = {"employees": "annual_report_pdf(港交所)", "revenue": "annual_report_pdf(港交所)",
                         "cash_to_employees": "missing(港股无此科目)", "rd_ratio": "missing",
                         "avg_pay": "missing(口径不可比)", "rev_per_head": "missing"}
    out.append(base)

with OUT.open("w", encoding="utf-8-sig", newline="") as f:
    w = csv.DictWriter(f, fieldnames=FIELDS)
    w.writeheader()
    for r in out:
        w.writerow({k: r.get(k, "") for k in FIELDS})

filled = [r for r in out if r["avg_pay"] != ""]

# JSON 里做数值化：CSV 是纯文本，若原样写进 JSON，下游（context 包、Agent 工具）
# 拿到的 employees 会是 "19055" 这种字符串，比较大小会直接抛 TypeError。
def _num(v, as_int=False):
    if v in ("", None):
        return ""
    try:
        return int(float(v)) if as_int else float(v)
    except (TypeError, ValueError):
        return v


for r in out:
    r["employees"] = _num(r["employees"], as_int=True)
    r["revenue"] = _num(r["revenue"], as_int=True)
    r["cash_to_employees"] = _num(r["cash_to_employees"], as_int=True)
    r["year"] = _num(r["year"], as_int=True)   # 年度也统一成整数，避免 "2025" 参与比较
    for k in ("avg_pay", "rev_per_head", "rd_ratio"):
        r[k] = _num(r[k])

OUT_JSON.write_text(json.dumps({
    "meta": {"updated_at": "2026-11-26",
             "caliber": "人均薪酬 = 支付给职工以及为职工支付的现金（合并现金流量表）÷ 期末在职员工数量合计",
             "unit": "employees=人；revenue/cash=元；avg_pay/rev_per_head=万元；rd_ratio=小数",
             "company_count": 12, "with_avg_pay": len(filled),
             "gaps": GAPS},
    "companies": out}, ensure_ascii=False, indent=1), encoding="utf-8")

print(f"写出 {OUT}：{len(out)} 行，其中人均薪酬可算 {len(filled)} 家")
for r in out:
    print(f"  {r['company_id']} {r['name']:<6} {str(r['employees']):>7} 人  "
          f"人均薪酬 {str(r['avg_pay'] or '-'):>6} 万  人均创收 {str(r['rev_per_head'] or '-'):>7} 万  {r['year']}")
