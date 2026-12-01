"""把 R1 / R2 / R3 的真实交付接进契约层，产出 data/real/ 下的一套数据。

为什么不能直接改 gen_mock：假数据是"先定 P50 再倒推明细"，真实数据只能
"先有明细再算分位"，而且必须处理三件事——岗位族名不统一、薪资大量缺失、
某城某族样本根本不够。硬塞进同一个脚本会互相污染，也没法如实统计丢弃量。

三条硬规则：
1 族名必须归一到计划书四族（后端开发/前端开发/算法工程师/软件测试），
  归不进去的丢弃并计数，不硬凑；宁可某格没样本，也不把产品岗的价钱安到开发岗上。
2 分位只在样本数达阈值时才出 L1 行；不够就让工具层走 L2/L3/L4 降级，
  这是产品本来就设计好的行为，不是缺陷。
3 L4 全国基准用人力资源和社会保障部《企业薪酬调查信息（2025 年）》的
  信息传输、软件和信息技术服务人员分位，不再用编造的"1200 条"。

运行：python scripts/build_real.py
"""
from __future__ import annotations
from _paths import DELIV

import csv
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.common.config import cfg, data_path  # noqa: E402

SRC_ROOT = DELIV
OUT = data_path("real")
UPDATED_AT = datetime.now().strftime("%Y-%m-%dT%H:%M:%S+08:00")
MIN_SAMPLE = int(cfg("percentile_min_sample", 30))

FAMILIES = ["后端开发", "前端开发", "算法工程师", "软件测试"]

# 交付方给的族名 → 契约族名。归不进去的进 DROP，不猜
FAMILY_MAP = {
    "后端开发": "后端开发", "后端": "后端开发", "服务端": "后端开发", "Java": "后端开发",
    "前端开发": "前端开发", "前端": "前端开发",
    "算法工程师": "算法工程师", "算法": "算法工程师", "机器学习": "算法工程师",
    "软件测试": "软件测试", "测试": "软件测试",
}
# 用标题关键词兜底（王昊那批大量 job_family=其他，标题里其实写着岗位）
TITLE_RULES = [
    (r"测试|QA|质量", "软件测试"),
    (r"算法|机器学习|深度学习|推荐|NLP|数据挖掘|AI|人工智能", "算法工程师"),
    (r"前端|Web|H5|Vue|React|小程序", "前端开发"),
    (r"后端|服务端|Java|Go|Golang|Python|C\+\+|数据库|软件开发|研发工程师|开发工程师", "后端开发"),
]
# 先排除一眼不是四族的岗，再去匹配族关键词。
# 不排的话 "AI 产品经理" 会被 "AI" 命中成算法工程师，把产品岗的价钱记进算法岗分位。
TITLE_EXCLUDE = (r"产品经理|产品负责人|产品总监|产品专家|产品运营|运营|销售|市场|商务|财务|人力|HR|"
                 r"招聘|培训|教师|讲师|客服|行政|法务|风控|采购|船员|绘图|机械|电气|土木|设计(?![计师])")

REGION_MAP = {
    # 福建单列一级：省级统计只发布福建整体，把福州挂到"华东"会拿到不含福建的均值
    "福州": "福建", "厦门": "福建", "泉州": "福建",
    "杭州": "华东", "上海": "华东", "南京": "华东",
    "苏州": "华东", "合肥": "华东", "济南": "华东", "青岛": "华东", "南昌": "华东",
    "深圳": "华南", "广州": "华南", "东莞": "华南", "珠海": "华南", "佛山": "华南",
    "北京": "华北", "天津": "华北", "石家庄": "华北", "太原": "华北",
    "成都": "西南", "重庆": "西南", "贵阳": "西南", "昆明": "西南",
    "武汉": "华中", "长沙": "华中", "郑州": "华中",
    "西安": "西北", "兰州": "西北",
    "长春": "东北", "沈阳": "东北", "大连": "东北", "哈尔滨": "东北",
}

REPORT: dict = {"generated_at": UPDATED_AT, "min_sample": MIN_SAMPLE, "sources": {}, "quality": {}}


# 官方统计基准（万元/年）。这两条是"样本不够时唯一能拿来说话的东西"，
# 所以必须写死来源，不许用相对系数凭空放大。
FJ_IT_AVG = 17.6094      # 福建省统计局 2025：信息传输、软件和信息技术服务业，城镇非私营单位年平均工资 176,094 元
FJ_IT_SOURCE = "https://tjj.fujian.gov.cn/xxgk/tjxx/gzqk/202606/t20260617_7164491.htm"
CN_IT_AVG = 23.8966      # 国家统计局 2024：全国城镇非私营单位 IT 行业年平均工资 238,966 元
CN_IT_SOURCE = "https://www.stats.gov.cn/sj/zxfb/202505/t20250516_1959826.html"


def _read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def map_family(raw: str | None, title: str = "") -> str | None:
    raw = (raw or "").strip()
    if re.search(TITLE_EXCLUDE, title or "", re.I):
        return None
    if raw in FAMILY_MAP:
        return FAMILY_MAP[raw]
    for pat, fam in TITLE_RULES:
        if re.search(pat, title or "", re.I):
            return fam
    return None


def pct(values: list[float]) -> dict:
    a = np.asarray(values, dtype=float)
    return {
        "p25": round(float(np.percentile(a, 25)), 1),
        "p50": round(float(np.percentile(a, 50)), 1),
        "p75": round(float(np.percentile(a, 75)), 1),
    }


# ---------------------------------------------------------------------------
# 1. 王昊：牛客岗位样本（有薪资，是薪资分位的主样本）
# ---------------------------------------------------------------------------
def load_platform() -> tuple[list[dict], dict]:
    rows = _read_csv(SRC_ROOT / "王昊" / "jobs.csv")
    stat = {"raw": len(rows), "kept": 0, "drop_family": Counter(), "drop_salary": 0,
            "dup": 0, "salary_outlier": 0, "mapped_by_title": 0}
    seen: set[str] = set()
    out: list[dict] = []
    for r in rows:
        jid = (r.get("job_id") or "").strip()
        if jid and jid in seen:
            stat["dup"] += 1
            continue
        seen.add(jid)
        title = (r.get("job_title") or "").strip()
        fam = map_family(r.get("job_family"), title)
        if not fam:
            stat["drop_family"][r.get("job_family") or "(空)"] += 1
            continue
        if (r.get("job_family") or "").strip() not in FAMILY_MAP:
            stat["mapped_by_title"] += 1
        try:
            salary = float(r.get("salary_year") or 0)
        except ValueError:
            salary = 0
        if not salary:
            stat["drop_salary"] += 1
            continue
        if not (1 <= salary <= 200):
            stat["salary_outlier"] += 1
            continue
        city = (r.get("city") or "").strip()
        if not city:
            stat["drop_salary"] += 1
            continue
        out.append({
            "job_family": fam, "city": city, "level": "ALL",
            "salary_year": round(salary, 1),
            "company": (r.get("company") or "").strip(),
            "job_title": title,
            "work_year": (r.get("work_year") or "").strip() or None,
            "source": r.get("source") or "nowcoder",
            "job_id": jid,
        })
    stat["kept"] = len(out)
    stat["drop_family"] = dict(stat["drop_family"])
    return out, stat


# ---------------------------------------------------------------------------
# 2. 崔佳静：官网岗位文本，补岗位族归一与技能需求（无薪资，不进分位）
# ---------------------------------------------------------------------------
def load_official(skill_dict_path: Path) -> tuple[list[dict], dict, dict]:
    rows = _read_csv(SRC_ROOT / "崔佳静" / "official_jobs.csv")
    alias_map: dict[str, str] = {}
    for r in _read_csv(skill_dict_path):
        std = (r.get("标准词") or "").strip()
        alias = (r.get("别名") or "").strip()
        if std and alias:
            alias_map[alias.lower()] = std
    skill_stat: dict[str, Counter] = defaultdict(Counter)
    enriched: list[dict] = []
    fam_counter: Counter = Counter()
    for r in rows:
        fam = map_family(r.get("job_family"), r.get("job_title") or "")
        text = " ".join([r.get("job_title") or "", r.get("duty") or "", r.get("requirement") or ""]).lower()
        hits = sorted({std for alias, std in alias_map.items() if alias and alias in text})
        if hits and fam:
            skill_stat[fam].update(hits)
        if not (r.get("skills") or "").strip() and hits:
            r["skills"] = "|".join(hits)
        enriched.append(r)
        fam_counter[fam or "未归类"] += 1
    demand = {
        fam: [{"skill": s, "count": n} for s, n in c.most_common(20)]
        for fam, c in skill_stat.items()
    }
    stat = {"raw": len(rows), "by_contract_family": dict(fam_counter),
            "skills_backfilled": sum(1 for r in enriched if (r.get("skills") or "").strip()),
            "skill_std_terms": len(set(alias_map.values()))}
    return enriched, demand, stat


# ---------------------------------------------------------------------------
# 3. 人社部基准：L4 全国分位（真实政府统计，不编样本量）
# ---------------------------------------------------------------------------
def load_national() -> dict | None:
    rows = _read_csv(SRC_ROOT / "王昊" / "benchmark_mohrss_2025.csv")
    for r in rows:
        if (r.get("职业名称") or "").find("信息传输") >= 0:
            return {
                "p25": round(float(r["p25"]), 1),
                "p50": round(float(r["p50"]), 1),
                "p75": round(float(r["p75"]), 1),
                "occupation": r.get("职业名称"),
                "occupation_code": r.get("职业代码"),
                "source_url": r.get("来源URL"),
                "unit": r.get("单位"),
            }
    return None


# ---------------------------------------------------------------------------
# 4. 韩尔洋：分位表结构不合规（族名不统一、fallback_level 是字符串、
#    缺 ALL/REGION/NATIONAL 聚合行、有重复行），这里只做对照，不直接入库
# ---------------------------------------------------------------------------
def audit_han() -> dict:
    path = SRC_ROOT / "韩尔洋" / "profiles.json"
    if not path.exists():
        return {"exists": False}
    with path.open("r", encoding="utf-8-sig") as f:
        raw = json.load(f)
    rows = raw.get("profiles") or raw if isinstance(raw, dict) else raw
    fams = sorted({r.get("job_family") for r in rows})
    levels = sorted({str(r.get("fallback_level")) for r in rows})
    has_agg = any(r.get("job_family") in ("ALL",) or str(r.get("city", "")).startswith("REGION:")
                  or r.get("city") == "NATIONAL" for r in rows)
    dup = len(rows) - len({(r.get("job_family"), r.get("city"), r.get("level")) for r in rows})
    return {
        "exists": True, "rows": len(rows), "families": fams,
        "fallback_level_types": levels, "has_aggregate_rows": has_agg,
        "duplicate_keys": dup,
        "issues": [
            f"族名 {fams} 与契约四族不一致，直接入库会让 query 全部落空" if set(fams) - {
                "后端开发", "前端开发", "算法工程师", "软件测试"} else "",
            "fallback_level 是字符串，工具层按整数比较，前端会拼成 LL1" if any(
                str(x).startswith("L") for x in levels) else "",
            "缺 ALL / REGION / NATIONAL 三层聚合行，四级降级会断在第 2 级" if not has_agg else "",
            f"有 {dup} 组重复键" if dup else "",
        ],
    }


# ---------------------------------------------------------------------------
# 5. 分位表分层生成
# ---------------------------------------------------------------------------
def build_profiles(samples: list[dict], national: dict | None) -> tuple[list[dict], dict]:
    cells: dict[tuple[str, str], list[float]] = defaultdict(list)
    by_city: dict[str, list[float]] = defaultdict(list)
    by_region_fam: dict[tuple[str, str], list[float]] = defaultdict(list)
    for s in samples:
        cells[(s["job_family"], s["city"])].append(s["salary_year"])
        by_city[s["city"]].append(s["salary_year"])
        reg = REGION_MAP.get(s["city"])
        if reg:
            by_region_fam[(s["job_family"], reg)].append(s["salary_year"])

    rows: list[dict] = []
    layer_stat = {"L1": 0, "L2": 0, "L3": 0, "L4": 0, "skipped_cells": []}
    for (fam, city), vals in sorted(cells.items()):
        if len(vals) < MIN_SAMPLE:
            layer_stat["skipped_cells"].append({"job_family": fam, "city": city, "n": len(vals)})
            continue
        rows.append({"job_family": fam, "city": city, "level": "ALL", **pct(vals),
                     "sample_size": len(vals), "fallback_level": 1, "updated_at": UPDATED_AT,
                     "basis": "平台实采样本"})
        layer_stat["L1"] += 1

    for city, vals in sorted(by_city.items()):
        if len(vals) < MIN_SAMPLE:
            continue
        rows.append({"job_family": "ALL", "city": city, "level": "ALL", **pct(vals),
                     "sample_size": len(vals), "fallback_level": 2, "updated_at": UPDATED_AT,
                     "basis": "同城全族聚合"})
        layer_stat["L2"] += 1

    for (fam, reg), vals in sorted(by_region_fam.items()):
        if len(vals) < MIN_SAMPLE:
            continue
        rows.append({"job_family": fam, "city": f"REGION:{reg}", "level": "ALL", **pct(vals),
                     "sample_size": len(vals), "fallback_level": 3, "updated_at": UPDATED_AT,
                     "basis": "同区域同族聚合"})
        layer_stat["L3"] += 1

    if national:
        # 人社部给的是"全口径"分位（含中小私营单位，P50 仅 9.6 万），
        # 招聘市场上的岗位主要来自非私营/大企业，用统计局的行业平均把水平挪上去，
        # 形状仍取人社部真实分位，不做任何凭空假设。
        ratio25 = national["p25"] / national["p50"]
        ratio75 = national["p75"] / national["p50"]

        rows.append({"job_family": "ALL", "city": "REGION:福建", "level": "ALL",
                     "p25": round(FJ_IT_AVG * ratio25, 1), "p50": round(FJ_IT_AVG, 1),
                     "p75": round(FJ_IT_AVG * ratio75, 1),
                     "sample_size": None, "fallback_level": 3, "updated_at": UPDATED_AT,
                     "basis": "福建省统计局 2025 年 IT 行业城镇非私营单位年平均工资（全族口径）",
                     "method": "水平取省平均值，分位形状取人社部同行业分位",
                     "source_url": FJ_IT_SOURCE})
        layer_stat["L3"] += 1

        nat_level = CN_IT_AVG
        for fam in FAMILIES:
            rows.append({"job_family": fam, "city": "NATIONAL", "level": "ALL",
                         "p25": round(nat_level * ratio25, 1), "p50": round(nat_level, 1),
                         "p75": round(nat_level * ratio75, 1),
                         "sample_size": None, "fallback_level": 4, "updated_at": UPDATED_AT,
                         "basis": ("国家统计局 2024 年全国城镇非私营单位 IT 行业年平均工资；"
                                   "分位形状取人社部同行业分位"),
                         "source_url": CN_IT_SOURCE})
            layer_stat["L4"] += 1
    return rows, layer_stat


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)

    samples, s_platform = load_platform()
    enriched, demand, s_official = load_official(SRC_ROOT / "崔佳静" / "skill_dict.csv")
    national = load_national()
    han = audit_han()

    profiles, layers = build_profiles(samples, national)

    (OUT / "market_samples.json").write_text(
        json.dumps(samples, ensure_ascii=False, indent=1), encoding="utf-8")
    (OUT / "profiles.json").write_text(
        json.dumps(profiles, ensure_ascii=False, indent=1), encoding="utf-8")
    (OUT / "regions.json").write_text(
        json.dumps(REGION_MAP, ensure_ascii=False, indent=1), encoding="utf-8")
    (OUT / "skill_demand.json").write_text(
        json.dumps(demand, ensure_ascii=False, indent=1), encoding="utf-8")

    # 回填技能后的官网岗位，供报告与岗位画像引用
    if enriched:
        with (OUT / "official_jobs_enriched.csv").open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(enriched[0].keys()))
            w.writeheader()
            w.writerows(enriched)

    REPORT["sources"] = {"platform_wanghao": s_platform, "official_cuijiajing": s_official,
                         "national_mohrss": national, "han_profiles_audit": han}
    REPORT["layers"] = layers
    cell_n: dict[tuple[str, str], int] = defaultdict(int)
    for s in samples:
        cell_n[(s["job_family"], s["city"])] += 1
    REPORT["cells"] = [
        {"job_family": k[0], "city": k[1], "n": v}
        for k, v in sorted(cell_n.items(), key=lambda x: -x[1])
    ]
    (OUT / "ingest_report.json").write_text(
        json.dumps(REPORT, ensure_ascii=False, indent=1, default=str), encoding="utf-8")

    print(f"样本 {len(samples)} 条 / 分位行 {len(profiles)} 条 "
          f"(L1 {layers['L1']} L2 {layers['L2']} L3 {layers['L3']} L4 {layers['L4']})")
    print(f"官网岗位 {s_official['raw']} 条，技能回填 {s_official['skills_backfilled']} 条，"
          f"标准技能词 {s_official['skill_std_terms']} 个")
    print(f"未达阈值的格：{len(layers['skipped_cells'])} 个（会走降级，不是 bug）")
    print(f"输出：{OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
