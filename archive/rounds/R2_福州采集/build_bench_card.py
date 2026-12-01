# -*- coding: utf-8 -*-
"""福州口径卡 v2：数据源改为去重后的主表 v3，与 dual_correction.py 完全同源"""
import csv, json, collections
from pathlib import Path

HERE = Path(__file__).resolve().parent
MAIN = HERE / "r2_jobs_merged_v3.csv"
ENR = HERE / "fuzhou_liepin_enriched.csv"
OUT = HERE / "fuzhou_bench_card.json"

IT_KW = ("计算机软件", "互联网", "IT服务", "计算机硬件", "电子商务", "电子/半导体",
         "通信设备", "科技金融", "人工智能", "大数据", "云计算", "信息安全")

# 行业映射（仅猎聘有 industry）
ind = {}
for r in csv.DictReader(open(ENR, encoding="utf-8-sig")):
    ind[r["job_id"]] = r.get("industry", "")

# 主表福州样本
rows = []
for r in csv.DictReader(open(MAIN, encoding="utf-8-sig")):
    if r["city"] != "福州":
        continue
    v = (r["salary_year"] or "").strip()
    if not v:
        continue
    f = float(v)
    if f <= 0 or f > 200:
        continue
    rows.append({"job_id": r["job_id"], "family": r["job_family"], "value": f,
                 "level": "", "industry": ind.get(r["job_id"], ""),
                 "work_year": r.get("work_year", ""), "source": r["source"]})

# 职级归一（与 dual 同规则）
def norm_level(wy):
    wy = (wy or "").strip()
    if not wy: return "未知"
    if "不限" in wy: return "不限"
    if "1年以下" in wy or "应届" in wy: return "应届/1年内"
    if "1-3" in wy or "1~3" in wy: return "初级(1-3年)"
    if "3-5" in wy or "3~5" in wy: return "中级(3-5年)"
    if "5-10" in wy or "5~10" in wy or "5-8" in wy: return "高级(5-10年)"
    if "10年" in wy: return "专家(10年+)"
    if "2-5" in wy or "2-4" in wy: return "初级(1-3年)"
    if "3年以上" in wy or "3-7" in wy: return "中级(3-5年)"
    if "5年以上" in wy or "6年以上" in wy or "7年以上" in wy or "8年以上" in wy: return "高级(5-10年)"
    if "1年以上" in wy or "2年以上" in wy: return "初级(1-3年)"
    if "5年以下" in wy: return "中级(3-5年)"
    return "未知"

for r in rows:
    r["level"] = norm_level(r["work_year"])

def is_it(r):
    if r["industry"]:
        return any(k in r["industry"] for k in IT_KW)
    return True   # 非猎聘记录（球招/深开）已在职能层判定为 IT

fz_it = [r for r in rows if is_it(r)]

def q(v, p):
    v = sorted(v)
    if not v: return None
    i = (len(v) - 1) * p; lo = int(i); hi = min(lo + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (i - lo)

FAMS = ["后端", "前端", "算法", "数据", "测试运维", "产品运营", "设计"]
LV = ["应届/1年内", "初级(1-3年)", "中级(3-5年)", "高级(5-10年)", "专家(10年+)"]

bench = {}
for fam in FAMS:
    v = [r["value"] for r in fz_it if r["family"] == fam]
    if len(v) >= 30:
        scope, note = "fuzhou_it", "同城+同族+IT行业，达标"
    else:
        scope, note = "insufficient", "样本<30，仅供参考不参与评分"
    bench[fam] = {"n": len(v), "p25": round(q(v, .25), 2), "p50": round(q(v, .5), 2),
                  "p75": round(q(v, .75), 2), "scope": scope, "note": note}

# 职级实测中位（n>=10）
lv_base = {}
for fam in FAMS:
    d = {}
    for lv in LV:
        v = [r["value"] for r in fz_it if r["family"] == fam and r["level"] == lv]
        if len(v) >= 10:
            d[lv] = round(q(v, .5), 2)
    lv_base[fam] = d

checks = {}
for fam in ["前端", "算法", "数据", "产品运营", "测试运维"]:
    v = lv_base.get(fam, {})
    if v.get("中级(3-5年)") and v.get("高级(5-10年)"):
        checks.setdefault(fam, {})["高级/中级(实测)"] = round(v["高级(5-10年)"] / v["中级(3-5年)"], 2)
    if v.get("中级(3-5年)") and v.get("初级(1-3年)"):
        checks.setdefault(fam, {})["初级/中级(实测)"] = round(v["初级(1-3年)"] / v["中级(3-5年)"], 2)

TECH = {"算法", "数据", "后端"}
level_coef_by_family, coef_source = {}, {}
for fam in FAMS:
    v = lv_base.get(fam, {})
    mid = v.get("中级(3-5年)")
    if mid:
        d = {"中级(3-5年)": 1.0}
        d["初级(1-3年)"] = round(v["初级(1-3年)"] / mid, 2) if v.get("初级(1-3年)") else 0.75
        d["高级(5-10年)"] = round(v["高级(5-10年)"] / mid, 2) if v.get("高级(5-10年)") else (1.75 if fam in TECH else 1.32)
        full = v.get("初级(1-3年)") and v.get("高级(5-10年)")
        coef_source[fam] = "本族实测" + ("（完整）" if full else "（部分借用）")
    else:
        d = {"中级(3-5年)": 1.0, "初级(1-3年)": 0.75,
             "高级(5-10年)": 1.75 if fam in TECH else 1.32}
        coef_source[fam] = "全借用"
    level_coef_by_family[fam] = d

card = {
    "as_of_date": "2026-11-24",
    "city": "福州",
    "source": "liepin_fuzhou (SRC-010)，数据源为去重后的 r2_jobs_merged_v3.csv",
    "n_total_city": len(rows),
    "n_total_it": len(fz_it),
    "bench_by_family": bench,
    "level_bench_direct": {f: lv_base[f] for f in FAMS if lv_base[f]},
    "level_coef": {"初级(1-3年)": 0.75, "中级(3-5年)": 1.0, "高级(5-10年)": 1.32},
    "level_coef_by_family": level_coef_by_family,
    "level_coef_source": coef_source,
    "level_coef_crosscheck": checks,
    "pricing_priority": [
        "1. 本族本级别有实测中位（n>=10）→ 直接用 level_bench_direct",
        "2. 无实测 → 族P50 × level_coef_by_family[族][级别]",
        "3. 族样本<30 → 标 insufficient，仅供参照，不参与 1.3 评分",
        "4. 任何一步降级都要把 scope 一路标到前端与导出文档",
    ],
    "rules": {"min_n_for_quantile": 30,
              "degrade_order": ["L1_city", "L2_province", "L3_peer_city", "L4_nation"],
              "must_label_scope": True, "never_silent_fallback": True},
    "sync_with": "zhitu-zhice/scripts/dual_correction.py（两处数字必须一致）",
}
json.dump(card, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

print(f"福州可算 {len(rows)} 条 | IT 行业 {len(fz_it)} 条")
print(f"{'族':8s}{'n':>5s}{'P25':>7s}{'P50':>7s}{'P75':>7s}  scope")
for fam in FAMS:
    b = bench[fam]
    print(f"{fam:8s}{b['n']:5d}{b['p25']:7.2f}{b['p50']:7.2f}{b['p75']:7.2f}  {b['scope']}")
print("\n职级实测中位:")
for f in FAMS:
    if lv_base[f]:
        print(f"  {f:6s} " + " | ".join(f"{k.split('(')[0]}={v}" for k, v in lv_base[f].items()))
print("\n分族系数:")
for f in FAMS:
    print(f"  {f:6s} {level_coef_by_family[f]}  [{coef_source[f]}]")
print(f"\n跨族校验: {json.dumps(checks, ensure_ascii=False)}")
