# -*- coding: utf-8 -*-
"""生成真实 profiles.json

口径（2026-11-26 修订，吸收 R3 口径卡）：
  · 当期域 = 除智联天池（2017–2019 历史批）以外的全部样本，作主口径。
  · 当期域不足 30 条时，才允许并入历史批，且必须标 mixed_era=True 并写明历史占比，
    不允许静默混算（R3 口径卡第 7 条第 3 项）。
  · 历史批单独导出 profiles_historical.json，只作对照，不进 Agent 主路径。

契约字段：job_family / city / level / p25 / p50 / p75 / sample_size / fallback_level / updated_at
追加字段：n_eff / basis / method / note / era / mixed_era

level 语义（职级）：CURRENT 当期不分级（族级主口径）/ ALL 全族 / L1 应届 / L2 初级 / L3 中级 / L4 高级
fallback_level：1 同城同族 / 2 同城全族 / 3 同区域 / 4 全国（仅参考）
"""
import csv, json, collections, pathlib, datetime

ROOT = pathlib.Path(r"C:\Users\Wu\Desktop\zhitu-zhice")
MAIN = ROOT / "data" / "raw" / "r2" / "r2_jobs_merged_v5.csv"
ENR = ROOT / "data" / "raw" / "r2" / "r2_enriched_v5.csv"
OUT_REAL = ROOT / "data" / "real" / "profiles.json"
OUT_MOCK = ROOT / "data" / "mock" / "profiles.json"
OUT_HIST = ROOT / "data" / "processed" / "profiles_historical.json"

AS_OF = "2026-11-24"
NOW = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
MIN_N = 30
MIN_N_LEVEL = 10
HIST_SRC = "zhilian_tianchi"

FAMS = ["后端", "前端", "算法", "数据", "测试运维", "产品运营", "设计"]
IT = ("计算机软件", "互联网", "IT服务", "计算机硬件", "电子商务", "电子/半导体",
      "通信设备", "科技金融", "人工智能", "大数据", "云计算", "信息安全")
FUJIAN = {"福州", "厦门", "泉州", "漳州", "莆田", "宁德", "龙岩", "三明", "南平"}
KEY_CITIES = {"福州", "厦门", "北京", "上海", "深圳", "杭州", "广州", "成都"}

TIME_W = {2026: 1.0, 2025: 0.9, 2024: 0.75, 2023: 0.6, 2022: 0.5, 2021: 0.35, 2020: 0.35}
SRC_ASOF = {"sz_opendata": 2025, "liepin_fuzhou": 2026}

ind = {r["job_id"]: r.get("industry", "") for r in csv.DictReader(open(ENR, encoding="utf-8-sig"))}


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


def nlevel(w):
    w = w or ""
    if "应届" in w or "1年以下" in w:
        return "L1"
    if "1-3" in w or "1年以上" in w or "2年以上" in w:
        return "L2"
    if "3-5" in w or "3年以上" in w or "5年以下" in w:
        return "L3"
    if "5-10" in w or "5年以上" in w or "10年" in w:
        return "L4"
    return ""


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


rows = []
# 与 build_market_samples 同一口径：占位记录不参与分位（否则会凭空多一格）
PLACEHOLDER = ("测试创建的职位", "线下测试", "测试职位", "职位名称", "暂无职位")
for r in csv.DictReader(open(MAIN, encoding="utf-8-sig")):
    v = (r["salary_year"] or "").strip()
    if not v:
        continue
    f = float(v)
    if f <= 0 or f > 200:          # 硬边界：0 < 年包 ≤ 200 万（R3 口径卡）
        continue
    title = (r.get("job_title") or "").strip()
    if not title or any(w in title for w in PLACEHOLDER):
        continue
    k = ind.get(r["job_id"], "")
    if not (any(w in k for w in IT) if k else r["job_family"] in FAMS):
        continue
    rows.append({
        "city": r["city"], "family": r["job_family"], "v": f,
        "lv": nlevel(r.get("work_year")),
        "w": weight(r.get("publish_time"), r["source"]),
        "src": r["source"],
        "era": "historical" if r["source"] == HIST_SRC else "current",
    })

print(f"可算样本 {len(rows)} 条｜当期 {sum(1 for x in rows if x['era'] == 'current')}"
      f"｜历史 {sum(1 for x in rows if x['era'] == 'historical')}")


def choose(sub_all):
    """返回 (采用子集, era 标记, 当期条数, 历史占比)"""
    cur = [x for x in sub_all if x["era"] == "current"]
    hist = [x for x in sub_all if x["era"] == "historical"]
    if len(cur) >= MIN_N or not hist:
        return cur, "current", len(cur), 0.0
    if len(cur) + len(hist) >= MIN_N:
        share = len(hist) / (len(cur) + len(hist))
        return sub_all, "mixed", len(cur), share
    return cur, "current", len(cur), 0.0


def build(sub, fam, city, level, fallback, basis, note=None):
    if not sub:
        return None
    pairs = [(x["v"], x["w"]) for x in sub]
    return {
        "job_family": fam, "city": city, "level": level,
        "p25": round(wq(pairs, .25), 2), "p50": round(wq(pairs, .5), 2),
        "p75": round(wq(pairs, .75), 2),
        "sample_size": len(sub), "fallback_level": fallback, "updated_at": NOW,
        "n_eff": round(kish(pairs), 1), "basis": basis,
        **({"note": note} if note else {}),
    }


profiles, stats = [], collections.Counter()
by_city_fam = collections.defaultdict(list)
for x in rows:
    by_city_fam[(x["city"], x["family"])].append(x)

# ---- 1. 城市 × 族（主口径）----
for (city, fam), sub in sorted(by_city_fam.items(), key=lambda kv: -len(kv[1])):
    sub_pick, era, n_cur, share = choose(sub)
    if not sub_pick:
        continue
    r = build(sub_pick, fam, city, "CURRENT", 1, "measured")
    r["era"] = era
    r["mixed_era"] = era == "mixed"
    if era == "mixed":
        r["note"] = (f"当期仅 {n_cur} 条，并入 2017–2019 历史批 {len(sub_pick) - n_cur} 条"
                     f"（占 {share:.0%}，已按 0.25 权重折减），结论以当期为主、仅作参考")
        r["method"] = f"当期 {n_cur} + 历史批混算（显式标注）"
        stats["city_family_mixed"] += 1
    elif len(sub_pick) >= MIN_N:
        r["method"] = "同城同族当期实测分位"
        stats["city_family"] += 1
    elif city in KEY_CITIES:
        r["note"] = f"样本仅 {len(sub_pick)} 条，低于阈值 {MIN_N}，结论仅作参考"
        r["method"] = "样本不足，如实标注"
        stats["city_family_small"] += 1
    else:
        continue          # 非重点城市的小样本格不入库，避免 1–2 条样本冒充分位
    profiles.append(r)

# ---- 2. 城市 × 全族 ----
by_city = collections.defaultdict(list)
for x in rows:
    by_city[x["city"]].append(x)
for city, sub in by_city.items():
    sub_pick, era, n_cur, share = choose(sub)
    if len(sub_pick) < MIN_N:
        continue
    r = build(sub_pick, "ALL", city, "ALL", 2, "measured")
    r["era"] = era
    r["mixed_era"] = era == "mixed"
    r["method"] = "同城全族，降级层级 2" + ("（含历史批，已标注）" if era == "mixed" else "")
    if era == "mixed":
        r["note"] = f"当期 {n_cur} 条 + 历史批（占 {share:.0%}），已按 0.25 权重折减"
    profiles.append(r)
    stats["city_all"] += 1

# ---- 3. 六城 × 族 × 职级（当期优先；实测 ≥10 条才用实测，否则系数派生并显式标注）----
TECH = {"算法", "数据", "后端"}
LEVEL_CITIES = ["福州", "厦门", "北京", "上海", "深圳", "杭州"]
for city in LEVEL_CITIES:
    for fam in FAMS:
        fam_all = by_city_fam.get((city, fam), [])
        fam_cur = [x for x in fam_all if x["era"] == "current"]
        fam_p50 = round(wq([(x["v"], x["w"]) for x in (fam_cur or fam_all)], .5), 2) if fam_all else None
        for lv in ("L1", "L2", "L3", "L4"):
            sub = [x for x in fam_cur if x["lv"] == lv]
            if len(sub) >= MIN_N_LEVEL:
                r = build(sub, fam, city, lv, 1, "measured")
                r["era"] = "current"
                r["mixed_era"] = False
                r["method"] = f"{city}本族本级别当期实测（n={len(sub)}）"
                profiles.append(r)
                stats["city_level_measured"] += 1
            elif fam_p50:
                coef = {"L1": 0.75, "L2": 0.75, "L3": 1.0, "L4": 1.75 if fam in TECH else 1.32}[lv]
                p50 = round(fam_p50 * coef, 2)
                profiles.append({
                    "job_family": fam, "city": city, "level": lv,
                    "p25": round(p50 * 0.75, 2), "p50": p50, "p75": round(p50 * 1.6, 2),
                    "sample_size": len(sub), "fallback_level": 1, "updated_at": NOW,
                    "n_eff": round(kish([(x["v"], x["w"]) for x in (fam_cur or fam_all)]), 1),
                    "basis": "coefficient", "era": "current", "mixed_era": False,
                    "confidence": "low",
                    "method": f"族 P50 {fam_p50} × 职级系数 {coef}（本格当期实测仅 {len(sub)} 条，低于 {MIN_N_LEVEL} 条门槛）",
                })
                stats["city_level_coef"] += 1

# ---- 4. 区域锚点（福建全族，当期）----
fujian = [x for x in rows if x["city"] in FUJIAN and x["era"] == "current"]
r = build(fujian, "ALL", "REGION:福建", "ALL", 3, "provincial_anchor",
          note="福建省内各市全族当期口径，未分岗位族；仅作价格锚点")
r["era"] = "current"; r["mixed_era"] = False
r["method"] = "省域全族锚点，降级层级 3"
profiles.append(r); stats["region"] += 1

# ---- 5. 全国 × 族（当期）----
by_fam = collections.defaultdict(list)
for x in rows:
    if x["era"] == "current":
        by_fam[x["family"]].append(x)
for fam in FAMS:
    sub = by_fam.get(fam, [])
    if len(sub) < MIN_N:
        continue
    r = build(sub, fam, "NATIONAL", "ALL", 4, "national_anchor",
              note="全国当期口径，仅作参考，不得作为该城定价依据")
    r["era"] = "current"; r["mixed_era"] = False
    r["method"] = "全国七族，降级层级 4"
    profiles.append(r); stats["national"] += 1

for p in (OUT_REAL, OUT_MOCK):
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8") as f:
        json.dump(profiles, f, ensure_ascii=False, indent=1)

# ---- 历史对照域（不进 Agent）----
hist_cells = []
hbcf = collections.defaultdict(list)
for x in rows:
    if x["era"] == "historical":
        hbcf[(x["city"], x["family"])].append(x)
for (city, fam), sub in sorted(hbcf.items(), key=lambda kv: -len(kv[1])):
    if len(sub) < 10:
        continue
    r = build(sub, fam, city, "CURRENT_HIST", 1, "historical_only",
              note="2017–2019 智联天池历史批，只作时代对照，不参与当期报价")
    r["era"] = "historical"; r["mixed_era"] = False
    r["method"] = "历史批单列，仅供对照"
    hist_cells.append(r)
OUT_HIST.parent.mkdir(parents=True, exist_ok=True)
with OUT_HIST.open("w", encoding="utf-8") as f:
    json.dump({"as_of": AS_OF, "note": "2017–2019 历史批对照域，不参与当期分位",
               "profiles": hist_cells}, f, ensure_ascii=False, indent=1)

print(f"\n共 {len(profiles)} 行｜构成 {dict(stats)}｜历史对照格 {len(hist_cells)}")
print("\n福州七族 CURRENT：")
for r in profiles:
    if r["city"] == "福州" and r["level"] == "CURRENT":
        print(f"  {r['job_family']:6s} n={r['sample_size']:3d} n_eff={r['n_eff']:5.1f} "
              f"P25/50/75={r['p25']}/{r['p50']}/{r['p75']} era={r['era']} fb={r['fallback_level']}")
mixed = [r for r in profiles if r.get("mixed_era")]
print(f"\n混合标注格 {len(mixed)} 个：",
      [f"{r['city']}·{r['job_family']}" for r in mixed[:12]])
