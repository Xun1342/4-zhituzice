# -*- coding: utf-8 -*-
"""港股年报：港交所披露易 PDF → 提取收入、员工福利开支、员工数。

口径警示：IFRS 的 Employee benefits expense 是权责发生制，与 A 股
「支付给职工以及为职工支付的现金」（收付实现制）不是同一口径，
两者不能同表比较，因此只进 supplement 表，不写进 companies.csv 的 avg_pay。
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
OUT = ROOT / "data" / "processed" / "r3_companies_hk_supplement.csv"

HOST = "https://www1.hkexnews.hk"
LINKS = {
    "腾讯控股": ("0700.HK", "/listedco/listconews/sehk/2026/0409/2026040901231.pdf", 2025),
    "金蝶国际": ("0268.HK", "/listedco/listconews/sehk/2026/0423/2026042300338.pdf", 2025),
    "网龙": ("0777.HK", "/listedco/listconews/sehk/2026/0428/2026042800524.pdf", 2025),
}
S = requests.Session()
S.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
                  "Referer": "https://www.hkexnews.hk/"})

MONEY = r"(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"

only = sys.argv[1] if len(sys.argv) > 1 else None
res = {}
for nm, (code, path, fy) in LINKS.items():
    if only and only not in nm:
        continue
    pdf = RAW / f"{code.replace('.', '_')}_hk_{fy}.pdf"
    if not pdf.exists():
        print(f"下载 {nm} ...")
        try:
            r = S.get(HOST + path, timeout=300, stream=True)
            r.raise_for_status()
            with pdf.open("wb") as f:
                for chunk in r.iter_content(1 << 16):
                    f.write(chunk)
            print(f"  {pdf.stat().st_size // 1024} KB")
        except Exception as e:
            print(f"  下载失败 {type(e).__name__} {e}")
            continue
    else:
        print(f"缓存 {pdf.name} {pdf.stat().st_size // 1024} KB")

    ev = {}
    with pdfplumber.open(pdf) as doc:
        n = len(doc.pages)
        print(f"  页数 {n}")
        for i, page in enumerate(doc.pages):
            t = page.extract_text() or ""
            if not t:
                continue
            f = re.sub(r"\s+", " ", t)
            if "employees" not in ev:
                for pat in (r"Employee benefits expenses?\s+(?:\(note[^)]*\)\s*)?([\d,]+)",
                            r"Employee benefit expenses?\s+([\d,]+)",
                            r"员工福利开支\s*([\d,]+)", r"僱員福利開支\s*([\d,]+)"):
                    m = re.search(pat, f, re.I)
                    if m and int(m.group(1).replace(",", "")) > 1000:
                        ev["employee_benefits"] = (m.group(1), f"p{i+1}")
                        break
            if "employees" not in ev:
                for pat in (r"(?:number of|total)\s+employees?\s*(?:was|were|:)?\s*([\d,]{3,})",
                            r"employees?\s+as at\s+\w+ \d+, \d{4}\s*([\d,]{3,})",
                            r"雇员总数?\s*([\d,]{3,})", r"僱員總數?\s*([\d,]{3,})"):
                    m = re.search(pat, f, re.I)
                    if m:
                        v = int(m.group(1).replace(",", ""))
                        if 1000 < v < 500000:
                            ev["employees"] = (v, f"p{i+1}")
                            break
            if "revenue" not in ev:
                for pat in (r"(?:Revenues?|Revenue)\s+([\d,]{6,})", r"收入总额?\s*([\d,]{3,})",
                            r"營業額\s*([\d,]{3,})"):
                    m = re.search(pat, f)
                    if m:
                        try:
                            v = int(m.group(1).replace(",", ""))
                        except ValueError:
                            continue
                        if v > 1_000_000:
                            ev["revenue"] = (v, f"p{i+1}")
                            break
            if len(ev) >= 3:
                break
    print("  提取:", {k: v for k, v in ev.items()})
    res[nm] = {"name": nm, "stock_code": code, "year": fy, "pdf": pdf.name, "pages": n,
               "evidence": {k: {"value": v[0], "locator": v[1]} for k, v in ev.items()},
               "url": HOST + path, "collected_at": datetime.now().strftime("%Y-%m-%d")}

(ROOT / "data" / "processed" / "r3_hk_evidence.json").write_text(
    json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
print("\n写出 r3_hk_evidence.json")
