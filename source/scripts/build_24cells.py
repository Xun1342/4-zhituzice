# -*- coding: utf-8 -*-
"""R3-4：六城 × 四族 = 24 格分位，样本不足按四级降级并如实记录。

六城：福州、厦门、北京、上海、深圳、杭州
四族：后端、前端、算法、测试运维（对应契约旧四族）
降级链：L1 同城同族 → L2 同城全族 → L3 区域全族 → L4 全国该族（仅参考）
口径：v5 主表，当期域（剔除智联 2017–2019 历史批），年包 0<x≤200 万，IT 行业过滤，Kish 时间加权。
输出：data/processed/r3_24cells.csv（utf-8-sig）+ r3_24cells.md（自检与降级清单）
"""
import csv
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
MAIN = ROOT / "data" / "raw" / "r2" / "r2_jobs_merged_v5.csv"
ENR = ROOT / "data" / "raw" / "r2" / "r2_enriched_v5.csv"
OUT_CSV = ROOT / "data" / "processed" / "r3_24cells.csv"
OUT_MD = ROOT / "data" / "processed" / "r3_24cells.md"

CITIES = ["福州", "厦门", "北京", "上海", "深圳", "杭州"]
FAMS = ["后端", "前端", "算法", "测试运维"]          # 矩阵展示的四列
# 降级池必须是全部七个岗位族：L2"同城全族"若只留四族，等于把数据/产品/设计这些
# 相对低薪的族剔出去，同城中位会被系统性抬高（上海 36.0→37.95、杭州 32.36→33.75），
# 并与 profiles.json 的 ALL 行对不上。展示四列 ≠ 降级池四族。
POOL_FAMS = ["后端", "前端", "算法", "数据", "测试运维", "产品运营", "设计"]
IT = ("计算机软件", "互联网", "IT服务", "计算机硬件", "电子商务", "电子/半导体",
      "通信设备", "科技金融", "人工智能", "大数据", "云计算", "信息安全")
HIST = "zhilian_tianchi"
TIME_W = {2026: 1.0, 2025: 0.9, 2024: 0.75, 2023: 0.6, 2022: 0.5, 2021: 0.35, 2020: 0.35}
SRC_ASOF = {"sz_opendata": 2025, "liepin_fuzhou": 2026}
MIN_EFF = 30

REGION_OF = {}
for c in ("福州", "厦门", "泉州", "漳州", "莆田", "宁德", "龙岩", "三明", "南平"):
    REGION_OF[c] = "REGION:福建"
for c in ("上海", "杭州", "南京", "苏州", "无锡", "宁波", "合肥", "济南", "青岛"):
    REGION_OF[c] = "REGION:华东"
for c in ("北京", "天津", "石家庄", "太原", "呼和浩特"):
    REGION_OF[c] = "REGION:华北"
for c in ("深圳", "广州", "东莞", "佛山", "珠海", "南宁", "海口"):
    REGION_OF[c] = "REGION:华南"
for c in ("武汉", "长沙", "郑州"):
    REGION_OF[c] = "REGION:华中"
for c in ("成都", "重庆", "昆明", "贵阳"):
    REGION_OF[c] = "REGION:西南"
for c in ("西安", "兰州", "银川", "西宁", "乌鲁木齐"):
    REGION_OF[c] = "REGION:西北"
for c in ("沈阳", "大连", "长春", "哈尔滨"):
    REGION_OF[c] = "REGION:东北"


def year_of(pub, source):
    p = (pub or "").strip()
    if p[:4].isdigit() and 1990 <= int(p[:4]) <= 2030:
        return int(p[:4])
    return SRC_ASOF.get((source or "").strip())


def weight(pub, source):
    y = year_of(pub, source)
    if y is None:
        return 0.5
    if y >= 2026:
        return 1.0
    if y <= 2019:
        return 0.25
    return TIME_W.get(y, 0.35)


def wq(pairs, q):
    order = sorted(pairs)
    tot = sum(w for _, w in order)
    if tot <= 0:
        return None
    t = q * tot
    acc = 0.0
    for i, (v, w) in enumerate(order):
        prev = acc
        acc += w
        if acc >= t:
            if i == 0 or acc == prev:
                return v
            return order[i - 1][0] + (t - prev) / (acc - prev) * (v - order[i - 1][0])
    return order[-1][0]


def kish(pairs):
    sw = sum(w for _, w in pairs)
    sw2 = sum(w * w for _, w in pairs)
    return (sw * sw / sw2) if sw2 > 0 else 0.0


ind = {r["job_id"]: r.get("industry", "") for r in csv.DictReader(open(ENR, encoding="utf-8-sig"))}
rows = []
for r in csv.DictReader(open(MAIN, encoding="utf-8-sig")):
    v = (r["salary_year"] or "").strip()
    if not v:
        continue
    f = float(v)
    if f <= 0 or f > 200:
        continue
    k = ind.get(r["job_id"], "")
    if not (any(w in k for w in IT) if k else r["job_family"] in POOL_FAMS):
        continue
    if r["source"] == HIST:
        continue                      # 当期域：历史批一律不进
    rows.append({"city": r["city"], "family": r["job_family"], "v": f,
                 "w": weight(r.get("publish_time"), r["source"])})


def cell(pair_list):
    if not pair_list:
        return None
    p = [(x["v"], x["w"]) for x in pair_list]
    return {"n": len(pair_list), "n_eff": round(kish(p), 1),
            "p25": round(wq(p, .25), 2), "p50": round(wq(p, .5), 2), "p75": round(wq(p, .75), 2)}


def sel(city=None, family=None, region=None, all_city=False):
    d = rows
    if city:
        d = [x for x in d if x["city"] == city]
    if region:
        d = [x for x in d if REGION_OF.get(x["city"]) == region]
    if family:
        d = [x for x in d if x["family"] == family]
    return d


records, downgraded = [], []
for city in CITIES:
    for fam in FAMS:
        l1 = cell(sel(city=city, family=fam))
        if l1 and l1["n_eff"] >= MIN_EFF:
            records.append({**l1, "city": city, "job_family": fam, "fallback_level": 1,
                            "fallback_path": "L1", "raw_n": l1["n"], "raw_n_eff": l1["n_eff"],
                            "downgrade_reason": "同城同族当期实测，n_eff 达标"})
            continue

        l2 = cell(sel(city=city))
        if l2 and l2["n_eff"] >= MIN_EFF:
            records.append({**l2, "city": city, "job_family": fam, "fallback_level": 2,
                            "fallback_path": "L1→L2",
                            "raw_n": (l1 or {}).get("n", 0), "raw_n_eff": (l1 or {}).get("n_eff", 0.0),
                            "downgrade_reason": f"本格 n_eff={(l1 or {}).get('n_eff', 0)} < 30，降为同城全族"})
            downgraded.append((city, fam, 2, (l1 or {}).get("n_eff", 0)))
            continue

        region = REGION_OF.get(city)
        l3 = cell(sel(region=region, family=fam))
        if l3 and l3["n_eff"] >= MIN_EFF:
            records.append({**l3, "city": f"{city}({region})", "job_family": fam, "fallback_level": 3,
                            "fallback_path": "L1→L2→L3",
                            "raw_n": (l1 or {}).get("n", 0), "raw_n_eff": (l1 or {}).get("n_eff", 0.0),
                            "downgrade_reason": f"同城全族 n_eff={(l2 or {}).get('n_eff', 0)} 仍不足，降为区域全族 {region}"})
            downgraded.append((city, fam, 3, (l2 or {}).get("n_eff", 0)))
            continue

        l4 = cell(sel(family=fam))
        records.append({**l4, "city": f"NATIONAL({city})", "job_family": fam, "fallback_level": 4,
                        "fallback_path": "L1→L2→L3→L4",
                        "raw_n": (l1 or {}).get("n", 0), "raw_n_eff": (l1 or {}).get("n_eff", 0.0),
                        "downgrade_reason": f"区域 {region} 也不足，降为全国该族，仅作参考"})
        downgraded.append((city, fam, 4, (l3 or {}).get("n_eff", 0)))

OUT_CSV.parent.mkdir(parents=True, exist_ok=True)
FIELDS = ["city", "job_family", "p25", "p50", "p75", "n", "n_eff", "fallback_level",
          "fallback_path", "raw_n", "raw_n_eff", "downgrade_reason"]
with OUT_CSV.open("w", encoding="utf-8-sig", newline="") as f:
    w = csv.DictWriter(f, fieldnames=FIELDS)
    w.writeheader()
    for r in records:
        w.writerow({k: r[k] for k in FIELDS})

by_level = {}
for r in records:
    by_level.setdefault(r["fallback_level"], []).append(f"{r['city']}·{r['job_family']}")

md = ["# R3-4 24 格分位与降级记录", "",
      "六城 × 四族 = 24 格；当期域口径（剔除智联 2017–2019 历史批、年包 0<x≤200 万、IT 行业过滤、Kish 时间加权）。",
      "**降级池 = 全部七个岗位族**（后端/前端/算法/数据/测试运维/产品运营/设计），不是矩阵展示的四族；"
      "若只留四族，会把数据、产品运营、设计这些相对低薪的族剔出去，同城中位被系统性抬高（上海 36.0→37.95、杭州 32.36→33.75）。",
      f"达标线：n_eff ≥ {MIN_EFF}。", "",
      "## 一、降级总览", "",
      "| fallback_level | 格数 | 明细 |", "|---|---|---|"]
for lv in (1, 2, 3, 4):
    items = by_level.get(lv, [])
    md.append(f"| L{lv} | {len(items)} | {'、'.join(items) if items else '—'} |")
md += ["", f"**24 格中 {len(downgraded)} 格用了降级**，其中 L2 {len(by_level.get(2, []))} 格、"
           f"L3 {len(by_level.get(3, []))} 格、L4 {len(by_level.get(4, []))} 格；"
           f"L1 实测达标 {len(by_level.get(1, []))} 格。", "",
           "## 二、逐格明细", "",
           "| 城市 | 族 | n | n_eff | P25 | P50 | P75 | 层级 | 降级路径 | 说明 |",
           "|---|---|---|---|---|---|---|---|---|---|"]
for r in records:
    md.append(f"| {r['city']} | {r['job_family']} | {r['n']} | {r['n_eff']} | "
              f"{r['p25']} | {r['p50']} | {r['p75']} | L{r['fallback_level']} | {r['fallback_path']} | {r['downgrade_reason']} |")
OUT_MD.write_text("\n".join(md), encoding="utf-8")

print(f"24 格已写出：{OUT_CSV}")
print("层级分布:", {f"L{k}": len(v) for k, v in sorted(by_level.items())})
print(f"降级格数：{len(downgraded)} / 24")
for d in downgraded:
    print("  ", d)
