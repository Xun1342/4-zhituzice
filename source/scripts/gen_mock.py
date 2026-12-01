"""生成 R4-1 阶段所需的全部 mock 数据。

为什么用脚本而不是手写 JSON：
1 可复现，固定 seed，任何人重跑得到同一份数据，评测数字不会漂；
2 真实数据到位后，由 R3 用同一套结构产出，替换即可，代码不动；
3 样本条数与分位表严格对齐，前端与评测不会出现"分位说 118 条、明细只有 3 条"的矛盾。

运行：python scripts/gen_mock.py
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.common.config import data_path  # noqa: E402

SEED = 42
UPDATED_AT = "2026-11-21T22:00:00+08:00"
OUT = data_path("mock")

# 岗位族与城市（与计划书 12.2、R3-1 一致：四族四城）
FAMILIES = ["后端开发", "前端开发", "算法工程师", "软件测试"]
CITIES = {
    "福州": "华东",
    "杭州": "华东",
    "上海": "华东",
    "深圳": "华南",
}

# 基准中位数（万元/年）与样本量。样本量刻意让「福州·软件测试」低于 30，
# 用来真实演示四级降级，而不是等真实数据来了才发现降级逻辑没写过。
BASE = {
    ("福州", "后端开发"): (18.5, 118),
    ("福州", "前端开发"): (16.8, 64),
    ("福州", "算法工程师"): (24.2, 41),
    ("福州", "软件测试"): (13.6, 12),   # 低于阈值，触发降级
    ("杭州", "后端开发"): (26.4, 214),
    ("杭州", "前端开发"): (23.1, 132),
    ("杭州", "算法工程师"): (33.8, 96),
    ("杭州", "软件测试"): (17.9, 58),
    ("上海", "后端开发"): (28.6, 236),
    ("上海", "前端开发"): (25.4, 148),
    ("上海", "算法工程师"): (36.5, 124),
    ("上海", "软件测试"): (19.8, 77),
    ("深圳", "后端开发"): (27.8, 268),
    ("深圳", "前端开发"): (24.6, 156),
    ("深圳", "算法工程师"): (35.2, 34),
    ("深圳", "软件测试"): (19.1, 88),
}

# 分级别明细（R3-1 要求 level 分 L1 至 L4，这里给 4 条带 level 的记录）
LEVEL_ROWS = [
    ("福州", "后端开发", "L3", 22.8, 38),
    ("杭州", "前端开发", "L2", 19.4, 44),
    ("上海", "算法工程师", "L3", 34.1, 52),
    ("深圳", "软件测试", "L2", 15.7, 36),
]

COMPANIES = [
    "腾讯", "用友", "金蝶", "科大讯飞", "东软", "中科软",
    "软通动力", "泛微", "网龙", "新大陆", "星网锐捷", "顶点软件",
]

TITLES = {
    "后端开发": ["后端开发工程师（Java）", "后端开发工程师（Go）", "服务端开发工程师", "Java 开发工程师"],
    "前端开发": ["前端开发工程师", "Web 前端工程师", "前端开发工程师（Vue）"],
    "算法工程师": ["算法工程师（NLP）", "机器学习工程师", "算法工程师（推荐）", "数据挖掘工程师"],
    "软件测试": ["软件测试工程师", "自动化测试工程师", "测试开发工程师"],
}


def p(p50: float) -> tuple[float, float, float]:
    return round(p50 * 0.78, 1), round(p50, 1), round(p50 * 1.28, 1)


def build_profiles() -> tuple[list[dict], list[dict]]:
    rows: list[dict] = []
    detail_counts: list[dict] = []

    for (city, fam), (p50, n) in BASE.items():
        p25, mid, p75 = p(p50)
        rows.append({
            "job_family": fam, "city": city, "level": "ALL",
            "p25": p25, "p50": mid, "p75": p75,
            "sample_size": n, "fallback_level": 1, "updated_at": UPDATED_AT,
        })
        detail_counts.append({"city": city, "job_family": fam, "n": n, "p50": mid})

    for city, fam, level, p50, n in LEVEL_ROWS:
        p25, mid, p75 = p(p50)
        rows.append({
            "job_family": fam, "city": city, "level": level,
            "p25": p25, "p50": mid, "p75": p75,
            "sample_size": n, "fallback_level": 1, "updated_at": UPDATED_AT,
        })

    # ---- 降级用的聚合行，job_family/city 用固定标记，不含在 20 条明细内 ----
    for city in CITIES:
        fams = [c for c in detail_counts if c["city"] == city]
        pooled = sum(f["n"] for f in fams)
        avg = sum(f["p50"] * f["n"] for f in fams) / pooled
        p25, mid, p75 = p(avg)
        rows.append({
            "job_family": "ALL", "city": city, "level": "ALL",
            "p25": p25, "p50": mid, "p75": p75,
            "sample_size": pooled, "fallback_level": 2, "updated_at": UPDATED_AT,
        })

    for region in ("华东", "华南"):
        for fam in FAMILIES:
            fam_rows = [c for c in detail_counts
                        if CITIES.get(c["city"]) == region and c["job_family"] == fam]
            pooled = sum(f["n"] for f in fam_rows)
            avg = sum(f["p50"] * f["n"] for f in fam_rows) / pooled
            p25, mid, p75 = p(avg * 0.97)
            rows.append({
                "job_family": fam, "city": f"REGION:{region}", "level": "ALL",
                "p25": p25, "p50": mid, "p75": p75,
                "sample_size": pooled, "fallback_level": 3, "updated_at": UPDATED_AT,
            })

    for fam in FAMILIES:
        fam_rows = [c for c in detail_counts if c["job_family"] == fam]
        avg = sum(f["p50"] * f["n"] for f in fam_rows) / sum(f["n"] for f in fam_rows)
        p25, mid, p75 = p(avg * 0.95)
        rows.append({
            "job_family": fam, "city": "NATIONAL", "level": "ALL",
            "p25": p25, "p50": mid, "p75": p75,
            "sample_size": 1200, "fallback_level": 4, "updated_at": UPDATED_AT,
        })

    return rows, detail_counts


def build_samples(detail_counts: list[dict]) -> list[dict]:
    """按分位表的 sample_size 逐格造明细，保证 total 与 sample_size 一致。"""
    rng = random.Random(SEED)
    out: list[dict] = []
    for d in detail_counts:
        city, fam, n, p50 = d["city"], d["job_family"], d["n"], d["p50"]
        for i in range(n):
            jitter = rng.uniform(-0.32, 0.45)
            salary = round(p50 * (1 + jitter), 1)
            work_year = rng.choice([1, 1, 2, 2, 3, 3, 4, 5, 5, 6, 8])
            level = "L1" if work_year <= 1 else "L2" if work_year <= 3 else "L3" if work_year <= 6 else "L4"
            out.append({
                "job_id": f"{city}-{fam}-{i:04d}",
                "source": "mock",
                "company": rng.choice(COMPANIES),
                "job_title": rng.choice(TITLES[fam]),
                "job_family": fam,
                "city": city,
                "level": level,
                "salary_year": salary,
                "work_year": work_year,
                "is_mock": True,
            })
    return out


def build_policy() -> list[dict]:
    items = [
        ("P001", "内部人事规范示例", "薪酬带宽管理", "同一岗位族同一级别，报价不得超过带宽上限；超限须走特批，特批需说明不可替代性。"),
        ("P002", "内部人事规范示例", "招聘审批", "新增编制须由用人部门负责人与人力资源部双签，预算不足时优先减人数而不是降级别。"),
        ("P003", "内部人事规范示例", "调薪档位", "年度常规调薪分 5%、10%、15% 三档，超过 15% 须单独提交说明。"),
        ("P004", "统计局口径说明", "平均工资", "城镇非私营单位平均工资为全部从业人员工资总额除以平均人数，含奖金与津贴。"),
        ("P005", "统计局口径说明", "区域划分", "东部包括北京、天津、河北、辽宁、上海、江苏、浙江、福建、山东、广东、海南。"),
        ("P006", "年报研发人员情况章节", "研发占比", "研发人员数量按年报研发人员情况章节口径统计，含研发辅助人员。"),
        ("P007", "年报研发人员情况章节", "员工总数", "员工总数取报告期末在册人数，不含劳务派遣。"),
        ("P008", "内部人事规范示例", "留人干预", "关键技术岗流失预警后 30 天内必须完成一次面谈，干预手段优先非货币方式。"),
        ("P009", "内部人事规范示例", "内部转岗", "内部转岗按一个月薪资计入适应期成本，不计入招聘成本。"),
        ("P010", "统计局口径说明", "工资价位", "企业薪酬调查信息按地区按职业发布工资价位，分低位数、中位数、高位数三档。"),
        ("P011", "内部人事规范示例", "试用期", "初中级岗位试用期三个月，高级岗位六个月，试用期薪资不低于转正的八成。"),
        ("P012", "年报研发人员情况章节", "人均创收", "人均创收为营业收入除以期末员工总数，用于横向比较人效。"),
    ]
    return [
        {"snippet_id": sid, "source": src, "section": sec, "text": txt, "is_mock": True}
        for sid, src, sec, txt in items
    ]


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    rows, detail_counts = build_profiles()
    samples = build_samples(detail_counts)

    def dump(name: str, payload) -> None:
        path = OUT / name
        with path.open("w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        print(f"{name}: {len(payload) if isinstance(payload, list) else 'dict'} 条")

    dump("profiles.json", rows)
    dump("market_samples.json", samples)
    dump("regions.json", {**{c: r for c, r in CITIES.items()}, "厦门": "华东", "北京": "华北", "广州": "华南", "成都": "西南"})
    dump("model_calibration.json", {
        "base_rate": 0.1612,
        "source": "IBM HR Analytics 数据集离职样本比例 237/1470",
        "note": "外部样本先验，只用于水平校准，不改变排序",
    })
    dump("family_risk_prior.json", {
        "算法工程师": 0.78, "后端开发": 0.62, "前端开发": 0.41, "软件测试": 0.28,
        "_default": 0.5,
    })

    with (OUT / "policy_snippets.jsonl").open("w", encoding="utf-8") as f:
        for item in build_policy():
            f.write(json.dumps(item, ensure_ascii=False) + "\n")
    print("policy_snippets.jsonl: 12 条")


if __name__ == "__main__":
    main()
