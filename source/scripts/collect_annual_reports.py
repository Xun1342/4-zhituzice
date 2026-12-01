# -*- coding: utf-8 -*-
"""R3-2：从巨潮资讯抓取 A 股年报 PDF，按契约口径提取四项指标。

口径（硬约束）：
  人均薪酬 = 支付给职工以及为职工支付的现金（合并现金流量表）÷ 期末员工总数
  —— 不使用「应付职工薪酬附注本期增加值」。
  人均创收 = 营业收入 ÷ 员工总数；研发人员占比取年报研发人员情况章节。

用法：python scripts/collect_annual_reports.py 600588 600718 ...
输出：data/raw/r3_annual/<code>.pdf、data/processed/r3_companies_ashare.csv、r3_annual_evidence.json
"""
import json
import re
import sys
from datetime import datetime
from pathlib import Path

import pdfplumber
import requests

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw" / "r3_annual"
RAW.mkdir(parents=True, exist_ok=True)
OUT_CSV = ROOT / "data" / "processed" / "r3_companies_ashare.csv"
OUT_EVID = ROOT / "data" / "processed" / "r3_annual_evidence.json"

META = {
    "600588": ("用友网络", "北京", "软件和信息技术服务业", "sh"),
    "600718": ("东软集团", "沈阳", "软件和信息技术服务业", "sh"),
    "603927": ("中科软", "北京", "软件和信息技术服务业", "sh"),
    "603039": ("泛微网络", "上海", "软件和信息技术服务业", "sh"),
    "002230": ("科大讯飞", "合肥", "软件和信息技术服务业", "sz"),
    "301236": ("软通动力", "北京", "软件和信息技术服务业", "sz"),
    "000997": ("新大陆", "福州", "计算机、通信和其他电子设备制造业", "sz"),
    "002396": ("星网锐捷", "福州", "计算机、通信和其他电子设备制造业", "sz"),
    "603383": ("顶点软件", "福州", "软件和信息技术服务业", "sh"),
}

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
      "Referer": "http://www.cninfo.com.cn/"}
S = requests.Session()
S.headers.update(UA)
S.get("http://www.cninfo.com.cn/", timeout=20)


def find_report(name, code):
    for kw in ("年度报告", "年报"):
        r = S.get("http://www.cninfo.com.cn/new/fulltextSearch/full",
                  params={"searchkey": f"{name} {kw}", "sdate": "", "edate": "", "isfulltext": "false",
                          "sortName": "", "sortType": "", "pageNum": "1"}, timeout=30)
        try:
            anns = r.json().get("announcements") or []
        except Exception:
            anns = []
        items = []
        for a in anns:
            t = re.sub(r"<[^>]+>", "", a.get("announcementTitle") or "").strip()
            if a.get("secCode") != code or "年度报告" not in t:
                continue
            if any(k in t for k in ("摘要", "英文", "半年度", "问询", "回复", "更正", "取消", "已作废")):
                continue
            items.append((t, a.get("adjunctUrl"), a.get("announcementTime") or 0))
        if items:
            for y in ("2025年年度报告", "2024年年度报告"):
                for it in items:
                    if y in it[0]:
                        return it
            return sorted(items, key=lambda x: x[2], reverse=True)[0]
    return None


def flat(t):
    return re.sub(r"\s+", "", t or "")


# 严格千分位：只吃「1,234,567」这样的完整数字，避免把 2025 列和 2024 列连成一个巨型整数
MONEY = r"(\d{1,3}(?:,\d{3})+)"
INT = r"(\d{1,3}(?:,\d{3})*|\d+)"


def parse(pdf_path):
    with pdfplumber.open(pdf_path) as doc:
        texts = [(i, p.extract_text() or "") for i, p in enumerate(doc.pages)]
    fl = [(i, flat(t)) for i, t in texts]
    ev = {}

    # 员工总数
    emp_pat = (r"(?:在职员工的数量合计|在职员工人数合计|在职员工总数|在职员工人数|"
               r"员工总计|员工总数|员工合计)")
    for i, f in fl:
        m = re.search(emp_pat + r"(?:（人）|\(人\))?(?:为|共)?(?:数)?[:：]?" + INT, f)
        if m:
            ev["employees"] = (int(m.group(1).replace(",", "")), f"p{i+1}")
            break
    if "employees" not in ev:
        # 兜底：员工情况页的表格里，「在职员工的数量合计」独占一行、下一行是数字
        for i, t in texts:
            if "在职员工的数量合计" not in t:
                continue
            lines = [x.strip() for x in t.split("\n") if x.strip()]
            for k, ln in enumerate(lines):
                if "在职员工的数量合计" in ln:
                    for nxt in lines[k:k + 3] + [ln]:
                        mm = re.fullmatch(INT.strip("()"), nxt.replace("人", "").strip())
                        if mm:
                            ev["employees"] = (int(nxt.replace(",", "").replace("人", "")), f"p{i+1}（同行/下一行）")
                            break
                    break
            if "employees" in ev:
                break

    # 合并现金流量表区间：优先取「正文里同时含经营活动现金流量」的页，避开目录页
    cands = [i for i, t in texts if "合并现金流量表" in t]
    i_cf = None
    for i in cands:
        if "经营活动产生的现金流量" in texts[i][1]:
            i_cf = i
            break
    if i_cf is None and cands:
        i_cf = cands[-1]
    i_par = next((i for i, t in texts if "母公司现金流量表" in t and i_cf is not None and i > i_cf), None)
    # 现金项：全表取最大值 = 合并口径（母公司必然小于合并；附注里的小额不会胜出）
    vals = []
    for i, f in fl:
        for m in re.finditer(r"支付给职工(?:以及|及)为职工支付的(?:现金)?" + MONEY, f):
            vals.append((int(m.group(1).replace(",", "")), i))
    if vals:
        vals.sort(reverse=True)
        v, i = vals[0]
        ev["cash_to_employees"] = (v, f"p{i+1}（全表最大值=合并口径）")

    # 营业收入：先按「合并利润表」页定位；标题不带“合并”的，再用「营业总收入」全局兜底
    cands = [i for i, t in texts if "合并利润表" in t]
    i_is = next((i for i in cands if "营业收入" in texts[i][1]), cands[-1] if cands else None)
    if i_is is not None:
        for i in range(i_is, min(i_is + 3, len(texts))):
            f = dict(fl)[i]
            m = (re.search(r"营业总收入" + MONEY, f)
                 or re.search(r"其中[：:]?营业收入" + MONEY, f)
                 or re.search(r"营业收入" + MONEY, f))
            if m:
                ev["revenue"] = (int(m.group(1).replace(",", "")), f"p{i+1}（合并利润表）")
                break
    if "revenue" not in ev:
        for i, f in fl:
            m = re.search(r"营业总收入(?:[一二三四五六七八九十]+、\d{1,2})?" + MONEY, f)
            if m and int(m.group(1).replace(",", "")) > 10_000_000:
                ev["revenue"] = (int(m.group(1).replace(",", "")), f"p{i+1}（营业总收入，合并口径）")
                break

    # 研发人员占比
    for i, f in fl:
        m = re.search(r"研发人员数量占(?:公司)?总?(?:人数|职工)的?比例([\d.]+)%", f)
        if m:
            ev["rd_ratio"] = (round(float(m.group(1)) / 100, 6), f"p{i+1}（直接读出）")
            break
    if "rd_ratio" not in ev:
        rd_n = None
        for i, f in fl:
            m = re.search(r"研发人员数量" + INT, f)
            if m:
                rd_n, pg = int(m.group(1).replace(",", "")), i + 1
                break
        if rd_n and "employees" in ev:
            ev["rd_ratio"] = (round(rd_n / ev["employees"][0], 6), f"p{pg}（研发人数/员工数计算）")
            ev["rd_people"] = (rd_n, f"p{pg}")
    return ev


rows, evidence = [], {}
codes = [c for c in sys.argv[1:] if c in META] or list(META)

for code in codes:
    name, city, industry, mkt = META[code]
    print(f"\n=== {name} {code} ===")
    hit = find_report(name, code)
    if not hit:
        print("  未找到年报公告"); continue
    title, adj, _ = hit
    m_fy = re.search(r"(20\d{2})年年度报告", title)
    fy = int(m_fy.group(1)) if m_fy else 2025
    pdf = RAW / f"{code}_{fy}.pdf"
    if not pdf.exists():
        r = S.get("http://static.cninfo.com.cn/" + adj, timeout=180)
        pdf.write_bytes(r.content)
        print(f"  下载 {len(r.content)//1024} KB -> {pdf.name}")
    else:
        print(f"  使用缓存 PDF {pdf.name}")
    print("  年报:", title)
    ev = parse(pdf)
    src = "http://static.cninfo.com.cn/" + adj
    evidence[code] = {"name": name, "title": title, "source_url": src,
                      "evidence": {k: {"value": v[0], "locator": v[1]} for k, v in ev.items()},
                      "parsing": "pdfplumber 文本层 + 合并报表区间限定",
                      "collected_at": datetime.now().strftime("%Y-%m-%d")}
    for k, v in ev.items():
        print(f"    {k:<18} {v[0]:>16}  ({v[1]})")

    emp = ev.get("employees", (None,))[0]
    cash = ev.get("cash_to_employees", (None,))[0]
    rev = ev.get("revenue", (None,))[0]
    rd = ev.get("rd_ratio", (None,))[0]
    rows.append({
        "company_id": "", "name": name, "stock_code": code,
        "industry": industry, "city_hq": city,
        "employees": emp, "revenue": rev, "cash_to_employees": cash,
        "avg_pay": (round(cash / emp / 10000, 2) if cash and emp else None),
        "rev_per_head": (round(rev / emp / 10000, 2) if rev and emp else None),
        "rd_ratio": rd, "year": fy, "source_url": src,
        "caliber": "现金口径：支付给职工以及为职工支付的现金÷期末员工数",
    })

if rows:
    import csv
    keys = ["company_id", "name", "stock_code", "industry", "city_hq", "employees", "revenue",
            "cash_to_employees", "avg_pay", "rev_per_head", "rd_ratio", "year", "source_url", "caliber"]
    merged = {}
    if OUT_CSV.exists():
        with OUT_CSV.open(encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                merged[r.get("stock_code")] = r
    for r in rows:
        merged[r["stock_code"]] = r
    with OUT_CSV.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        for k in sorted(merged, key=lambda x: list(META).index(x) if x in META else 99):
            w.writerow({kk: merged[k].get(kk, "") for kk in keys})
    print(f"\n写出 {OUT_CSV}（累计 {len(merged)} 行）")

if evidence:
    old = json.loads(OUT_EVID.read_text(encoding="utf-8")) if OUT_EVID.exists() else {}
    old.update(evidence)
    OUT_EVID.write_text(json.dumps(old, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"写出 {OUT_EVID}（{len(old)} 家）")
