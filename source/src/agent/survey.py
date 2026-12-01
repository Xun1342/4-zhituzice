"""离职归因问卷（R13-2）。

目的不是"再发一份问卷"，而是把风险模型从**行业基线**拉回**企业实测**：
    q1/q2/q3（离职人数、期初、期末）直接算出 r_real = 离职 / 平均在岗，
    写入 context["turnover_rate"] 后，attrition_risk 会自动改判 basis=company_actual，
    页面才允许出现比例与人数（否则只给高/中/低分档）。
    q4–q8 是归因，用来决定钱往哪投：薪酬→调薪，成长→培训，管理→留谈，强度→排班/增编。

口径写死在三处，避免被追问时含糊：
    · 只算"员工主动离职"，不含裁员/合同到期不续；
    · 期间=近 12 个月；分母=(期初+期末)/2；
    · 样本 < 30 人时只作参考，置信度标"低"。
"""
from __future__ import annotations

# 每题：(id, 题干, 类型, 选项)
SURVEY = [
    {"id": "q1", "type": "number", "dim": "hard",
     "label": "近 12 个月主动离职人数", "unit": "人",
     "hint": "只算员工主动提出离职；裁员、合同到期不续不算"},
    {"id": "q2", "type": "number", "dim": "hard", "label": "期初在岗人数", "unit": "人"},
    {"id": "q3", "type": "number", "dim": "hard", "label": "期末在岗人数", "unit": "人"},
    {"id": "q4", "type": "choice", "dim": "pay", "label": "因薪酬低于同城同岗而离职的约占几成",
     "options": [{"value": 0, "label": "几乎没有"}, {"value": 0.15, "label": "一两成"},
                 {"value": 0.4, "label": "三到五成"}, {"value": 0.7, "label": "六成以上"}]},
    {"id": "q5", "type": "choice", "dim": "growth", "label": "因晋升/成长受限而离职的约占几成",
     "options": [{"value": 0, "label": "几乎没有"}, {"value": 0.15, "label": "一两成"},
                 {"value": 0.4, "label": "三到五成"}, {"value": 0.7, "label": "六成以上"}]},
    {"id": "q6", "type": "choice", "dim": "manager", "label": "因直接主管的管理方式而离职的约占几成",
     "options": [{"value": 0, "label": "几乎没有"}, {"value": 0.15, "label": "一两成"},
                 {"value": 0.4, "label": "三到五成"}, {"value": 0.7, "label": "六成以上"}]},
    {"id": "q7", "type": "choice", "dim": "intensity", "label": "因加班/强度而离职的约占几成",
     "options": [{"value": 0, "label": "几乎没有"}, {"value": 0.15, "label": "一两成"},
                 {"value": 0.4, "label": "三到五成"}, {"value": 0.7, "label": "六成以上"}]},
    {"id": "q8", "type": "choice", "dim": "market", "label": "被同城同行挖走的约占几成",
     "options": [{"value": 0, "label": "几乎没有"}, {"value": 0.15, "label": "一两成"},
                 {"value": 0.4, "label": "三到五成"}, {"value": 0.7, "label": "六成以上"}]},
]

DIM_NAME = {"pay": "薪酬", "growth": "成长", "manager": "管理",
            "intensity": "工作强度", "market": "外部机会"}
DIM_ACTION = {
    "pay": "对齐同城 P50，按 policy 的分档调薪，不做全员普调",
    "growth": "培训 + 明确晋升路径，优先给核心族",
    "manager": "留谈与主管复盘，先解决管理问题再谈钱",
    "intensity": "排班/增编或顺延招聘，先算缺口工时不靠加班硬顶",
    "market": "报价对齐市场 P50，关键岗用带宽上限谈",
}


def _num(v) -> float | None:
    try:
        if v is None or v == "":
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def score(answers: dict | None) -> dict:
    """计分。答案缺项就当作"未填"，不猜 0。"""
    a = dict(answers or {})
    leave = _num(a.get("q1"))
    start = _num(a.get("q2"))
    end = _num(a.get("q3"))

    warnings = []
    r_real = None
    if leave is not None and start and end and (start + end) > 0:
        avg = (start + end) / 2.0
        r_real = round(leave / avg, 4)
        if avg < 30:
            warnings.append(f"平均在岗 {avg:.0f} 人，样本小于 30，比率只作参考（置信度低）")
    if leave is not None and leave < 0:
        leave = 0.0
        warnings.append("离职人数为负，已按 0 处理")
    if r_real is not None and r_real > 0.6:
        warnings.append("年主动离职率超过 60%，口径可能包含了非主动离职或期间不止 12 个月")
    if r_real is None:
        warnings.append("离职人数或期初期末人数缺失，未生成企业实测率；风险仍按行业基线")

    raw = {}
    for q in SURVEY:
        if q["dim"] == "hard":
            continue
        v = _num(a.get(q["id"]))
        raw[q["dim"]] = 0.0 if v is None else max(0.0, min(1.0, v))
    total = sum(raw.values())
    if total > 0:
        dims = {k: round(v / total, 3) for k, v in raw.items()}
    else:
        dims = {k: round(1 / len(raw), 3) for k in raw}
    top = sorted(dims.items(), key=lambda kv: kv[1], reverse=True)[:2]

    advice = [f"{DIM_NAME[k]}占 {v:.0%}：{DIM_ACTION[k]}" for k, v in top if v > 0]
    if not advice:
        advice = ["未填归因题，建议先补 q4–q8，再决定钱往哪投"]

    return {
        "r_real": r_real,
        "leave": leave, "head_start": start, "head_end": end,
        "avg_headcount": round((start + end) / 2.0, 1) if (start and end) else None,
        "dimensions": dims,
        "top": [{"dim": k, "name": DIM_NAME[k], "share": v} for k, v in top],
        "advice": advice,
        "confidence": "低" if (r_real is not None and (start or 0) + (end or 0) < 60) else ("中" if r_real is not None else "无"),
        "warnings": warnings,
        "notice": "只算主动离职；分母取期初期末均值；有花名册时以花名册为准",
    }


def patch_context(result: dict) -> dict:
    """把问卷结果变成 context 补丁，交给 /api/plan 使用。"""
    if not isinstance(result, dict):
        return {}
    out = {"attrition_survey": {
        "r_real": result.get("r_real"),
        "dimensions": result.get("dimensions"),
        "top": result.get("top"),
        "confidence": result.get("confidence"),
        "source": "survey",
    }}
    if result.get("r_real") is not None:
        out["turnover_rate"] = float(result["r_real"])
    if result.get("leave") is not None:
        out["turnover_count"] = int(float(result["leave"]))
    return out
