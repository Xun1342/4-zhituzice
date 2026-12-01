# -*- coding: utf-8 -*-
"""R3-3：从福建省统计局官网年度页面采集分行业、分登记注册类别、分岗位的平均工资。

数据源（A 级，官方）：
  2024 页 https://tjj.fujian.gov.cn/xxgk/tjxx/gzqk/202506/t20250612_6924342.htm
  2025 页 https://tjj.fujian.gov.cn/xxgk/tjxx/gzqk/202606/t20260617_7164491.htm

校验方法：页面同时给出「本年值 / 上年值 / 名义增长率」，用 (本年/上年-1)*100 复算增长率，
与页面公布的增长率比对，容差 0.15 个百分点。这一步替代「分项相加等于合计」——
统计局的门类合计含本表未列的行业，分项相加本就不等于合计，硬加会误判。
输出：data/processed/r3_industry_wage.csv（utf-8-sig）、data/real/industry_wage.json
"""
import io
import json
import re

import pandas as pd
import requests

ROOT = None
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT_CSV = ROOT / "data" / "processed" / "r3_industry_wage.csv"
OUT_JSON = ROOT / "data" / "real" / "industry_wage.json"

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"}
REGION = "福建省"
PAGES = [
    ("2024", "https://tjj.fujian.gov.cn/xxgk/tjxx/gzqk/202506/t20250612_6924342.htm"),
    ("2025", "https://tjj.fujian.gov.cn/xxgk/tjxx/gzqk/202606/t20260617_7164491.htm"),
]
# 4 张表的位置：0=非私营分门类 2=私营分门类 3=规模以上分门类分岗位 4=规模以上分登记注册
TABLE_SPEC = {
    0: ("城镇非私营单位", None),
    2: ("城镇私营单位", None),
    3: ("规模以上企业", "岗位"),
    4: ("规模以上企业·分登记注册", "岗位"),
}
POSTS = ["规模以上企业就业人员", "中层及以上管理人员", "专业技术人员",
         "办事人员和有关人员", "社会生产服务和生活服务人员", "生产制造及有关人员"]


def num(x):
    s = str(x).replace(",", "").replace(" ", "").replace("\u00a0", "").strip()
    s = s.replace("－", "-").replace("—", "-")
    if not re.fullmatch(r"-?\d+(\.\d+)?", s):
        return None
    return float(s)


def tidy(s):
    return re.sub(r"\s+", "", str(s)).replace("**", "").replace("<br>", "")


def extract(tbl, unit_type, has_post):
    """逐行启发式识别数据行：第 0 列是行业名，第 1 列可转数字。"""
    rows = []
    for _, r in tbl.iterrows():
        vals = [tidy(v) for v in r.tolist()]
        if not vals or not vals[0]:
            continue
        name = vals[0]
        if name in ("行业", "登记注册统计类别", "单位：元，%", "单位：元") or name.startswith("单位"):
            continue
        if has_post:
            total = num(vals[1]) if len(vals) > 1 else None
            if total is None:
                continue
            rows.append({"industry": name, "post_category": POSTS[0], "avg_wage": total, None: None})
            for k, post in enumerate(POSTS[1:], start=2):
                v = num(vals[k]) if len(vals) > k else None
                if v is not None:
                    rows.append({"industry": name, "post_category": post, "avg_wage": v})
        else:
            cur = num(vals[1]) if len(vals) > 1 else None
            prev = num(vals[2]) if len(vals) > 2 else None
            gr = num(vals[3]) if len(vals) > 3 else None
            if cur is None:
                continue
            rows.append({"industry": name, "post_category": "", "avg_wage": cur,
                         "prev_year_wage": prev, "growth_rate_pub": gr})
    return rows


records = []
for year, url in PAGES:
    r = requests.get(url, headers=UA, timeout=30)
    r.encoding = "utf-8"
    if r.status_code != 200:
        print(f"[跳过] {year} 页返回 {r.status_code}")
        continue
    tables = pd.read_html(io.StringIO(r.text))
    for idx, (unit_type, mode) in TABLE_SPEC.items():
        rows = extract(tables[idx], unit_type, has_post=(mode == "岗位"))
        for x in rows:
            rec = {
                "year": int(year), "region": REGION, "unit_type": unit_type,
                "industry": x["industry"], "post_category": x["post_category"],
                "avg_wage": x["avg_wage"],
                "prev_year_wage": x.get("prev_year_wage"),
                "growth_rate_pub": x.get("growth_rate_pub"),
                "source_url": url,
            }
            # 交叉校验：用本年/上年复算增长率
            if rec["prev_year_wage"] and rec["growth_rate_pub"] is not None:
                calc = (rec["avg_wage"] / rec["prev_year_wage"] - 1) * 100
                rec["growth_rate_calc"] = round(calc, 2)
                rec["check_pass"] = abs(calc - rec["growth_rate_pub"]) <= 0.15
            else:
                rec["growth_rate_calc"] = None
                rec["check_pass"] = None
            records.append(rec)
        print(f"[{year}] {unit_type:<14} 解析 {len(rows):>3} 行")

df = pd.DataFrame(records)
df = df.drop_duplicates(subset=["year", "unit_type", "industry", "post_category"])
df["gap_to_calc"] = (df["growth_rate_calc"] - df["growth_rate_pub"]).round(2)
cols = ["year", "region", "unit_type", "industry", "post_category", "avg_wage",
        "prev_year_wage", "growth_rate_pub", "growth_rate_calc", "gap_to_calc", "check_pass", "source_url"]
df = df[cols]
df.to_csv(OUT_CSV, index=False, encoding="utf-8-sig")

checked = df[df["check_pass"].notna()]
fails = checked[~checked["check_pass"].astype(bool)]
print(f"\n总条数 {len(df)}｜可校验 {len(checked)}｜通过 {len(checked) - len(fails)}｜不通过 {len(fails)}")
if len(fails):
    print(fails[["year", "unit_type", "industry", "avg_wage", "prev_year_wage",
                 "growth_rate_pub", "growth_rate_calc"]].to_string(index=False))

# 兼容旧格式：抽 IT 门类写入 real/industry_wage.json
it = df[(df["industry"].str.contains("信息传输")) & (df["post_category"] == "")]
json_rows = [{"region": REGION, "industry": "信息传输、软件和信息技术服务业",
              "unit_type": r.unit_type, "year": int(r.year), "avg_wage": int(r.avg_wage),
              "growth_rate": (None if pd.isna(r.growth_rate_pub) else r.growth_rate_pub),
              "source_url": r.source_url, "source_grade": "A/官方"} for r in it.itertuples()]
OUT_JSON.write_text(json.dumps({"meta": {"updated_at": "2026-11-26", "unit": "元/年",
                                          "caliber": "城镇单位就业人员年平均工资（税前工资总额/平均人数）",
                                          "note": "国家统计局 data.stats.gov.cn easyquery 接口返回 403，"
                                                  "改由省统计局年度公告页逐表解析，来源仍为 A 级官方"},
                                "rows": json_rows}, ensure_ascii=False, indent=1), encoding="utf-8")
print(f"\n写出 {OUT_CSV.name}（{len(df)} 条）与 {OUT_JSON.name}（{len(json_rows)} 条 IT 门类）")
