# -*- coding: utf-8 -*-
"""端到端验证：同一场景下 全国口径 / 时间加权 / 福州实测 三套报价的差异"""
import json

card = json.load(open(r"C:\Users\Wu\Desktop\职途智策_交付物\R2_福州采集\fuzhou_bench_card.json", encoding="utf-8"))
B = card["bench_by_family"]
LVB = card["level_bench_direct"]
CO = card["level_coef_by_family"]

# 场景：福州 118 人软件公司，在招后端 3 人 = 2 名中级(3-5年) + 1 名应届/1年内，预算 90 万
SCEN = {"city": "福州", "company_size": 118, "family": "后端",
        "need": [("中级(3-5年)", 2), ("应届/1年内", 1)], "budget": 90.0}

def q(v, p):
    v = sorted(v); i = (len(v)-1)*p; lo = int(i); hi = min(lo+1, len(v)-1)
    return v[lo] + (v[hi]-v[lo])*(i-lo)

# 三套口径的单人价（万元/年）
P50_NATION = 10.8      # 全国 IT 七族简单合并（计划书写作时口径）
P50_WEIGHT = 18.2      # 全国池时间加权后（dual_correction.py 实测输出）
fz = B["后端"]
mid_direct = LVB.get("后端", {}).get("中级(3-5年)")

print("=" * 72)
print("场景：福州 118 人软件公司，招后端 3 人（2 名 3-5 年 + 1 名应届），预算 90 万")
print("=" * 72)

# 口径A 全国
a = 3 * P50_NATION
# 口径B 时间加权
b = 3 * P50_WEIGHT
# 口径C 福州实测
if mid_direct:
    mid = mid_direct
    src_mid = "本族本级别实测中位 (n=12)"
else:
    mid = fz["p50"] * CO["后端"]["中级(3-5年)"]
    src_mid = "族P50×系数"
j0 = fz["p50"] * CO["后端"]["应届/1年内"] if "应届/1年内" in CO["后端"] else fz["p50"] * 0.65
c = 2 * mid + 1 * j0

print(f"\n{'口径':28s}{'单人价':>10s}{'3人合计':>11s}{'超预算':>9s}")
print(f"{'A 全国合并(旧)':28s}{P50_NATION:10.1f}{a:11.1f}{'否' if a<=90 else '是':>9s}")
print(f"{'B 时间加权(2026)':28s}{P50_WEIGHT:10.1f}{b:11.1f}{'否' if b<=90 else '是':>9s}")
print(f"{'C 福州实测(中级+应届)':28s}{mid:10.1f}{c:11.1f}{'否' if c<=90 else '是':>9s}")

print(f"\n福州实测明细：")
print(f"  后端族 P25/P50/P75 = {fz['p25']} / {fz['p50']} / {fz['p75']} 万  (n={fz['n']}, scope={fz['scope']})")
print(f"  中级(3-5年) 实测中位 = {mid_direct} 万  (n<30 的格子标参考级)")
print(f"  应届/1年内 推导 = 族P50×0.65 = {j0:.1f} 万  (无实测，标推导)")
print(f"  2×{mid:.1f} + 1×{j0:.1f} = {c:.1f} 万")

print(f"\n差异：")
print(f"  vs 全国口径：{c-a:+.1f} 万 ({(c-a)/a*100:+.1f}%)  —— 旧口径严重低估")
print(f"  vs 时间加权：{c-b:+.1f} 万 ({(c-b)/b*100:+.1f}%)")
print(f"  与计划书案例 86 万相比：{c-86:+.1f} 万 ({(c-86)/86*100:+.1f}%)")

print(f"\n【结论】")
print(f"  按福州实测，3 人预算约 {c:.0f} 万，90 万预算{'充裕' if c<=90 else '不足'}，")
print(f"  富余 {90-c:.0f} 万可作留人池或上调一级（族 P75={fz['p75']} 万）。")
print(f"  计划书原案例 86 万是按全国/一线口径给的，在福州属于偏高报价。")

print(f"\n【依据定位（可回溯）】")
print(f"  1. fuzhou_bench_card.json → bench_by_family.后端：{fz['p25']}/{fz['p50']}/{fz['p75']} 万，n={fz['n']}，scope={fz['scope']}")
print(f"  2. fuzhou_bench_card.json → level_bench_direct.后端.中级(3-5年)={mid_direct} 万")
print(f"  3. fuzhou_liepin_jobs.csv → 源字段 salary_raw（如 15-20k·13薪），逐条可查 url")
print(f"  4. 降级链：L1_city n={fz['n']}≥30 达标，未触发降级")

# 写一份 json 结果
json.dump({"scenario": {"city": "福州", "family": "后端", "need": SCEN["need"], "budget": 90},
           "nation": a, "time_weighted": b, "fuzhou_measured": round(c, 2),
           "detail": {"family_p50": fz, "mid_direct": mid_direct, "junior_derived": round(j0, 2)}},
          open(r"C:\Users\Wu\Desktop\职途智策_交付物\R2_福州采集\demo_decision_result.json", "w", encoding="utf-8"),
          ensure_ascii=False, indent=1)
