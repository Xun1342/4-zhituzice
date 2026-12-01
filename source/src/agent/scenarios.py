"""十个评测场景（S1-S10），对应计划书表 16。

每个场景两件东西：
1 context —— 给推演用的结构化输入，评测跑它；
2 docx —— 模拟企业上传的文档，抽取与追问环节跑它。

为什么自己生成而不是等人给：评测是阻塞项，场景不到位整个 11-29 的评测就空了。
这份是可复现的机器生成版本，与人工撰写的模拟文档互补，不冲突。
"""
from __future__ import annotations

from pathlib import Path

from src.common.config import data_path

OUT = data_path("mock", "scenarios")

SCENARIOS: list[dict] = [
    {
        "id": "S1", "name": "预算与编制同时约束",
        "context": {"employees": 118, "city": "福州", "budget": 900000,
                    "positions": [{"job_family": "后端开发", "headcount": 3, "level": "L2"}],
                    "salary_band": {"min": 150000, "max": 220000}, "turnover_rate": 0.18,
                    "headcount_by_family": {"后端开发": 30, "前端开发": 12, "软件测试": 8},
                    "turnover_by_family": ["后端开发", "前端开发", "软件测试"]},
        "expect": {"mode": "within_budget"},
    },
    {
        "id": "S2", "name": "市场价高于预算",
        "context": {"employees": 50, "city": "厦门", "budget": 800000,
                    "positions": [{"job_family": "算法工程师", "headcount": 3, "level": "L3"}],
                    "salary_band": {"min": 200000, "max": 300000}, "turnover_rate": 0.22,
                    "headcount_by_family": {"算法工程师": 10}, "turnover_by_family": ["算法工程师"]},
        "expect": {"mode": "over_budget"},
    },
    {
        "id": "S3", "name": "留人与招聘争预算",
        "context": {"employees": 300, "city": "深圳", "budget": 1400000,
                    "positions": [{"job_family": "算法工程师", "headcount": 2, "level": "L3"}],
                    "salary_band": {"min": 280000, "max": 400000}, "turnover_rate": 0.26,
                    "headcount_by_family": {"算法工程师": 40, "后端开发": 90},
                    "turnover_by_family": ["算法工程师", "后端开发"]},
        "expect": {"mode": "over_budget"},
    },
    {
        "id": "S4", "name": "预算受限下的结构优化",
        "context": {"employees": 120, "city": "杭州", "budget": 1200000,
                    "positions": [{"job_family": "后端开发", "headcount": 2, "level": "L2"},
                                  {"job_family": "软件测试", "headcount": 2, "level": "L1"}],
                    "salary_band": {"min": 160000, "max": 260000}, "turnover_rate": 0.15,
                    "headcount_by_family": {"后端开发": 45, "软件测试": 15},
                    "turnover_by_family": ["后端开发", "软件测试"]},
        "expect": {"mode": "within_budget"},
    },
    {
        "id": "S5", "name": "效率导向的岗位组合",
        "context": {"employees": 80, "city": "成都", "budget": 1000000,
                    "positions": [{"job_family": "算法工程师", "headcount": 1, "level": "L3"},
                                  {"job_family": "前端开发", "headcount": 2, "level": "L2"}],
                    "salary_band": {"min": 140000, "max": 250000}, "turnover_rate": 0.12,
                    "headcount_by_family": {"前端开发": 14, "算法工程师": 6},
                    "turnover_by_family": ["前端开发"]},
        "expect": {"mode": "within_budget"},
    },
    {
        "id": "S6", "name": "北京高价位带",
        "context": {"employees": 260, "city": "北京", "budget": 2000000,
                    "positions": [{"job_family": "后端开发", "headcount": 5, "level": "L3"}],
                    "salary_band": {"min": 250000, "max": 400000}, "turnover_rate": 0.19,
                    "headcount_by_family": {"后端开发": 70}, "turnover_by_family": ["后端开发"]},
        "expect": {"mode": "within_budget"},
    },
    {
        "id": "S7", "name": "上海多岗位族并发",
        "context": {"employees": 400, "city": "上海", "budget": 3600000,
                    "positions": [{"job_family": "后端开发", "headcount": 4, "level": "L3"},
                                  {"job_family": "前端开发", "headcount": 3, "level": "L2"},
                                  {"job_family": "算法工程师", "headcount": 2, "level": "L4"}],
                    "salary_band": {"min": 220000, "max": 380000}, "turnover_rate": 0.17,
                    "headcount_by_family": {"后端开发": 120, "前端开发": 60, "算法工程师": 30},
                    "turnover_by_family": ["后端开发", "算法工程师"]},
        "expect": {"mode": "within_budget"},
    },
    {
        "id": "S8", "name": "广州低预算高缺口",
        "context": {"employees": 60, "city": "广州", "budget": 450000,
                    "positions": [{"job_family": "软件测试", "headcount": 4, "level": "L1"}],
                    "salary_band": {"min": 90000, "max": 150000}, "turnover_rate": 0.28,
                    "headcount_by_family": {"软件测试": 16}, "turnover_by_family": ["软件测试"]},
        "expect": {"mode": "over_budget"},
    },
    {
        "id": "S9", "name": "字段缺失较多（缺带宽与预算）",
        "context": {"employees": 90, "city": "杭州",
                    "positions": [{"job_family": "后端开发", "headcount": 2, "level": "L2"}],
                    "turnover_rate": None},
        "expect": {"mode": "degraded"},
    },
    {
        "id": "S10", "name": "未知岗位族与未知城市",
        "context": {"employees": 45, "city": "拉萨", "budget": 500000,
                    "positions": [{"job_family": "产品经理", "headcount": 2, "level": "L2"}],
                    "salary_band": {"min": 120000, "max": 200000}},
        "expect": {"mode": "refuse"},
    },
]


def build_docs() -> list[Path]:
    """生成十份模拟 docx。S9 刻意缺预算与带宽，S10 刻意用未收录的岗位族。"""
    from docx import Document

    OUT.mkdir(parents=True, exist_ok=True)
    paths = []
    for s in SCENARIOS:
        c = s["context"]
        d = Document()
        d.add_heading(f"{c['city']}某软件公司人力需求说明（{s['id']}）", level=1)
        d.add_paragraph("一、公司现状")
        d.add_paragraph(f"公司现有员工 {c['employees']} 人，其中研发部 {int(c['employees']*0.5)} 人，"
                        f"销售部 {int(c['employees']*0.2)} 人，职能部门 {int(c['employees']*0.15)} 人。")
        d.add_paragraph("二、招聘计划")
        parts = [f"{p['job_family']} {p['headcount']} 人" for p in c["positions"]]
        d.add_paragraph(f"本季度计划招聘" + "、".join(parts) + f"，工作地点在{c['city']}。")
        d.add_paragraph("三、预算")
        if c.get("budget"):
            d.add_paragraph(f"本季度可用人力预算 {c['budget']/10000:.0f} 万元。")
        else:
            d.add_paragraph("预算尚在审批，暂未下达。")
        d.add_paragraph("四、薪酬与流动")
        if c.get("salary_band"):
            d.add_paragraph(f"现有岗位薪酬带宽 {c['salary_band']['min']/10000:.0f} 万至 "
                            f"{c['salary_band']['max']/10000:.0f} 万元/年。")
        if c.get("turnover_rate"):
            hbf = c.get("headcount_by_family") or {}
            fam = next(iter(hbf), "后端开发")
            d.add_paragraph(f"近 12 个月{fam}离职人数 {max(1, int(hbf.get(fam, 20) * c['turnover_rate']))} 人，"
                            f"离职率 {c['turnover_rate']*100:.1f}%。")
        d.add_paragraph("五、当前问题")
        d.add_paragraph("团队稳定性一般，招聘周期偏长，部分岗位报价与在岗员工存在倒挂风险。")
        path = OUT / f"{s['id']}.docx"
        d.save(path)
        paths.append(path)
    return paths


if __name__ == "__main__":
    ps = build_docs()
    print(f"生成 {len(ps)} 份场景文档到 {OUT}")
