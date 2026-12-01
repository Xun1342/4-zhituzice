# -*- coding: utf-8 -*-
"""双维修正取数模块（时间维 × 空间维）

核心约定：
  1. 空间维负责"选哪些样本"（同城 → 同省 → 同档城市 → 全国，四级降级）
  2. 时间维负责"这些样本各值多少权重"（当期高、旧数据低）
  3. 顺序不可颠倒：先按空间筛出样本集，再在样本集内做时间加权
     （反过来做会让一线城市样本先获得高权重，再把福州样本稀释掉）

输出：每格给出 P25/P50/P75 + scope 链 + 加权有效样本量 n_eff + 是否达标
"""
import csv, json, math, collections, os
from _paths import DELIV, ROOT, require

MAIN = require(DELIV / "R2_福州采集" / "r2_jobs_merged_v3.csv", "R2 主表 v3")
ENRICH = require(DELIV / "R2_福州采集" / "fuzhou_liepin_enriched.csv", "福州扩展表")
OUT_DIR = ROOT / "data" / "processed"
os.makedirs(OUT_DIR, exist_ok=True)

AS_OF = "2026-11-24"
AS_OF_YEAR = 2026

# ---------- 时间维配置 ----------
TIME_W = {2026: 1.00, 2025: 0.90, 2024: 0.75, 2023: 0.60,
          2022: 0.50, 2021: 0.35, 2020: 0.35}
TIME_W_OLD = 0.25      # <= 2019
TIME_W_UNKNOWN = 0.50  # 无发布时间
MIN_N_EFF = 30         # 加权后有效样本量门槛（Kish）

# 数据集级别的推定更新时间（仅用于 publish_time 缺失时，标记 inferred）
SOURCE_ASOF = {"sz_opendata": 2025, "liepin_fuzhou": 2026}

# ---------- 空间维配置 ----------
FUJIAN = {"福州", "厦门", "泉州", "漳州", "莆田", "宁德", "龙岩", "三明", "南平"}
TIER1 = {"北京", "上海", "广州", "深圳"}
# 新一线（与福州这类二线省会不可比，不进同档）
NEW_TIER1 = {"杭州", "成都", "南京", "武汉", "西安", "苏州", "天津", "长沙", "郑州",
             "东莞", "青岛", "沈阳", "宁波", "昆明", "合肥", "佛山"}
# 同档城市：非一线、非新一线的省会与沿海地级市（人工设定，可改）
PEER_CITY = {"福州", "厦门", "南昌", "南宁", "贵阳", "太原", "石家庄", "长春", "哈尔滨",
             "兰州", "乌鲁木齐", "呼和浩特", "银川", "西宁", "海口", "温州", "无锡",
             "常州", "南通", "徐州", "嘉兴", "绍兴", "台州", "金华", "烟台", "潍坊",
             "临沂", "洛阳", "襄阳", "宜昌", "芜湖", "赣州", "汕头", "湛江", "珠海",
             "中山", "惠州", "泉州", "漳州", "莆田", "宁德", "龙岩", "三明", "南平"}

IT_WORDS = ("计算机软件", "互联网", "IT服务", "计算机硬件", "电子商务", "电子/半导体",
            "通信设备", "科技金融", "人工智能", "大数据", "云计算", "信息安全")

FAMS = ["后端", "前端", "算法", "数据", "测试运维", "产品运营", "设计"]
LEVELS = ["应届/1年内", "初级(1-3年)", "中级(3-5年)", "高级(5-10年)", "专家(10年+)"]


def year_of(pub, source, job_id):
    """返回 (年份, 时间标记)。标记为 actual / inferred / unknown"""
    p = (pub or "").strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y-%m-%d %H:%M:%S", "%Y%m%d"):
        try:
            import datetime
            dt = datetime.datetime.strptime(p[:len("2026-11-24")] if "-" in p else p[:8], fmt)
            return dt.year, "actual"
        except Exception:
            continue
    if p[:4].isdigit() and 1990 <= int(p[:4]) <= 2030:
        return int(p[:4]), "actual"
    src = (source or "").strip()
    if src in SOURCE_ASOF:
        return SOURCE_ASOF[src], "inferred"
    return None, "unknown"


def weight_of(year, flag):
    if year is None:
        return TIME_W_UNKNOWN, flag
    if year >= 2026:
        return TIME_W[2026], flag
    if year <= 2019:
        return TIME_W_OLD, flag
    return TIME_W.get(year, 0.35), flag


def weighted_quantile(pairs, q):
    if not pairs:
        return None
    order = sorted(pairs)
    total = sum(w for _, w in order)
    if total <= 0:
        return None
    target = q * total
    acc = 0.0
    for i, (v, w) in enumerate(order):
        prev = acc
        acc += w
        if acc >= target:
            if i == 0 or acc == prev:
                return v
            frac = (target - prev) / (acc - prev)
            return order[i - 1][0] + frac * (v - order[i - 1][0])
    return order[-1][0]


def kish_n(pairs):
    """Kish 有效样本量 = (Σw)² / Σw²"""
    sw = sum(w for _, w in pairs)
    sw2 = sum(w * w for _, w in pairs)
    return (sw * sw / sw2) if sw2 > 0 else 0


def load():
    rows = []
    with open(MAIN, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            v = (r.get("salary_year") or "").strip()
            if not v:
                continue
            try:
                val = float(v)
            except ValueError:
                continue
            if val <= 0 or val > 200:   # 已判异常
                continue
            y, flag = year_of(r.get("publish_time"), r.get("source"), r.get("job_id"))
            w, flag = weight_of(y, flag)
            rows.append({"job_id": r.get("job_id", ""), "city": r.get("city", ""),
                         "family": r.get("job_family", ""), "value": val,
                         "year": y, "time_flag": flag, "weight": w,
                         "source": r.get("source", "")})
    # 行业补充（仅猎聘福州有）
    ind = {}
    if os.path.exists(ENRICH):
        with open(ENRICH, encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                ind[r["job_id"]] = r.get("industry", "")
    for r in rows:
        r["industry"] = ind.get(r["job_id"], "")
    return rows


def is_it(r):
    """IT 行业判定：有行业字段则按行业；主表其它源无行业字段，按其源属性视为 IT/非 IT"""
    if r["industry"]:
        return any(k in r["industry"] for k in IT_WORDS)
    # 主表其它源的 job_family 已是 IT 职能，视为 IT 相关
    return r["family"] in FAMS


def scope_layers(target_city):
    """返回有序的降级层列表"""
    layers = [("L1_city", lambda r: r["city"] == target_city)]
    if target_city in FUJIAN:
        prov = sorted((c for c in FUJIAN if c != target_city))
        layers.append((f"L2_province({target_city}外+{len(prov)}市)",
                       lambda r: r["city"] in FUJIAN))
    layers.append(("L3_peer_city", lambda r: r["city"] in PEER_CITY))
    layers.append(("L4_nation", lambda r: True))
    return layers


def resolve(rows, city, family, it_only=True, use_time=True, min_n=MIN_N_EFF):
    """逐级尝试，返回第一条达标的层"""
    trace = []
    for name, predicate in scope_layers(city):
        base = [r for r in rows if predicate(r) and r["family"] == family]
        if it_only:
            base = [r for r in base if is_it(r)]
        if not base:
            trace.append({"layer": name, "n": 0, "n_eff": 0, "pass": False})
            continue
        pairs_all = [(r["value"], 1.0) for r in base]
        pairs_w = [(r["value"], r["weight"] if use_time else 1.0) for r in base]
        n_eff_all = kish_n(pairs_all)
        n_eff_w = kish_n(pairs_w)
        pass_all = n_eff_all >= min_n
        pass_w = n_eff_w >= min_n
        trace.append({"layer": name, "n": len(base), "n_eff_unweighted": round(n_eff_all, 1),
                      "n_eff_weighted": round(n_eff_w, 1), "pass": pass_all and pass_w})
        if pass_all and pass_w:
            weighted = use_time
            use = pairs_w if weighted else pairs_all
            return {
                "city": city, "family": family, "layer": name,
                "n": len(base), "n_eff": round(n_eff_w if weighted else n_eff_all, 1),
                "weighted": weighted,
                "p25": round(weighted_quantile(use, .25), 2),
                "p50": round(weighted_quantile(use, .5), 2),
                "p75": round(weighted_quantile(use, .75), 2),
                "p25_unweighted": round(weighted_quantile(pairs_all, .25), 2),
                "p50_unweighted": round(weighted_quantile(pairs_all, .5), 2),
                "p75_unweighted": round(weighted_quantile(pairs_all, .75), 2),
                "time_mix": dict(collections.Counter(r["time_flag"] for r in base)),
                "year_mix": {str(k): v for k, v in sorted(
                    collections.Counter(r["year"] for r in base).items(), key=lambda x: (x[0] is None, x[0]))},
                "pass": True, "trace": trace,
            }, trace
    return {"city": city, "family": family, "layer": "none", "pass": False,
            "n": 0, "n_eff": 0, "trace": trace}, trace


def main():
    rows = load()
    print(f"载入可算样本 {len(rows)} 条")
    print("时间标记分布:", dict(collections.Counter(r["time_flag"] for r in rows)))
    print("年份分布:", {str(k): v for k, v in sorted(
        collections.Counter(r["year"] for r in rows).items(), key=lambda x: (x[0] is None, x[0]))})

    # 时间权重的实际影响：全国 IT
    nation = [r for r in rows if r["family"] in FAMS]
    pa = [(r["value"], 1.0) for r in nation]
    pw = [(r["value"], r["weight"]) for r in nation]
    print(f"\n[全国 IT n={len(nation)}] 不加权 P25/P50/P75 = "
          f"{weighted_quantile(pa,.25):.1f}/{weighted_quantile(pa,.5):.1f}/{weighted_quantile(pa,.75):.1f}")
    print(f"  加权后 = {weighted_quantile(pw,.25):.1f}/{weighted_quantile(pw,.5):.1f}/{weighted_quantile(pw,.75):.1f}"
          f"  n_eff={kish_n(pw):.1f}（不加权 {kish_n(pa):.1f}）")

    # 福州七族双维修正
    print(f"\n{'='*92}")
    print("福州七族：双维修正结果（IT 行业优先）")
    print(f"{'族':8s}{'层':22s}{'n':>4s}{'n_eff':>7s}{'P25':>7s}{'P50':>7s}{'P75':>7s}{'不加权P50':>10s}")
    results = {}
    for fam in FAMS:
        res, trace = resolve(rows, "福州", fam, it_only=True, use_time=True)
        results[fam] = res
        if res["pass"]:
            print(f"{fam:8s}{res['layer'][:22]:22s}{res['n']:4d}{res['n_eff']:7.1f}"
                  f"{res['p25']:7.2f}{res['p50']:7.2f}{res['p75']:7.2f}{res['p50_unweighted']:10.2f}")
        else:
            print(f"{fam:8s}{'未达标(需人工补数)':22s}{res['n']:4d}{'—':>7s}")

    # 降级链轨迹：福州后端的四级
    print(f"\n{'='*92}")
    print("降级链轨迹（福州·后端）")
    _, trace = resolve(rows, "福州", "后端", it_only=True)
    for t in trace:
        print(f"  {t['layer']:34s} n={t['n']:5d} n_eff(不加权)={t.get('n_eff_unweighted',0):7.1f}"
              f" n_eff(加权)={t.get('n_eff_weighted',0):7.1f} 通过={t['pass']}")

    # 对照：若关掉时间维（只做空间维）
    print(f"\n{'='*92}")
    print("消融：关掉时间维（只按空间选样本，等权计算）")
    print(f"{'族':8s}{'P50(双维)':>11s}{'P50(仅空间)':>12s}{'差异':>9s}")
    for fam in FAMS:
        r1, _ = resolve(rows, "福州", fam, it_only=True, use_time=True)
        r0, _ = resolve(rows, "福州", fam, it_only=True, use_time=False)
        if r1["pass"] and r0["pass"]:
            print(f"{fam:8s}{r1['p50']:11.2f}{r0['p50']:12.2f}{r1['p50']-r0['p50']:+9.2f}")

    card = {"as_of_date": AS_OF, "time_weight_config": {str(k): v for k, v in TIME_W.items()},
            "time_weight_old": TIME_W_OLD, "time_weight_unknown": TIME_W_UNKNOWN,
            "min_n_eff": MIN_N_EFF, "fu_jian_cities": sorted(FUJIAN),
            "peer_cities": sorted(PEER_CITY), "results": results,
            "nation_it": {"n": len(nation),
                          "unweighted": {"p25": round(weighted_quantile(pa, .25), 2),
                                         "p50": round(weighted_quantile(pa, .5), 2),
                                         "p75": round(weighted_quantile(pa, .75), 2), "n_eff": round(kish_n(pa), 1)},
                          "weighted": {"p25": round(weighted_quantile(pw, .25), 2),
                                       "p50": round(weighted_quantile(pw, .5), 2),
                                       "p75": round(weighted_quantile(pw, .75), 2), "n_eff": round(kish_n(pw), 1)}}}
    out = os.path.join(OUT_DIR, "dual_correction_result.json")
    json.dump(card, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"\n已写入 {out}")


if __name__ == "__main__":
    main()
