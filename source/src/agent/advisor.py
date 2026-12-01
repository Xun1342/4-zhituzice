"""LLM 决策顾问：让模型真的参与判断，而不是只做字段补全。

现状问题：推演六步全在规则里算，模型只在字段抽取时被用了一次，
"智能体"这一层在产品上等于不存在。本模块把三套方案的摘要交给模型，
要求它给出一句判断、三条理由、三条风险与下一步动作。

三条约束（写进 system prompt，也在代码里再兜一层）：
1 只能引用给定数字，不得引入新数字、不得自行改算成本；
2 数字之间有矛盾要指出来，不许抹平；
3 无 key / 调用失败时降级成规则版建议，并明确标 `rule_only`，不伪装成模型结论。
"""
from __future__ import annotations

import json
import re

from src.agent import llm
from src.common.log import get_logger

LOG = get_logger("advisor")

_SYS = (
    "你是企业招聘决策顾问。给你一份已经算好的上下文与三套方案（A 原计划 / B 降一级 / C 少招人数）。"
    "只允许基于给定数字判断，铁律：\n"
    "1 不得引入任何未出现的数字；引用时原样带上单位（万/人/周）；\n"
    "2 不得修改工具算出的总成本、结余、预算占用、覆盖人数；引用时用原词（总成本/结余/预算占用/覆盖），"
    "不得把「结余」说成「省下来」——结余只是没花完，不等于省；\n"
    "3 若给定数字之间互相矛盾（例如结余为正却判超预算），必须明确指出，不许抹平；\n"
    "4 样本条数只能从「样本不足与降级项」里读，不得把薪资带宽、预算等数字当成样本条数；\n"
    "5 说人话：能说「一年要花」就不说「总成本」，能用「走几个人」就不说「流失率」，"
    "不要出现「口径/降级/分位/预算占用/P50」这类行话；数字照抄，不换单位、不改算法；\n"
    "6 只输出 JSON，不要解释。\n"
    '格式：{"recommend":"A|B|C","one_liner":"一句话结论<=30字",'
    '"why":["<=40字",...最多3条],"cautions":["<=40字",...最多3条],'
    '"missing":["还缺什么信息才敢签字",...最多3条],"next":["下一步动作",...最多3条]}'
)


def _num_set(text: str) -> set[str]:
    """把给定材料里出现过的数字全部收进来，用于事后核对模型有没有编数。"""
    return set(re.findall(r"\d+(?:\.\d+)?", text))


def _bad_numbers(line: str, pool: set[str]) -> list[str]:
    """返回一行里出现、但在给定材料中找不到的数字。

    允许一处舍入差：材料里 12.3，输出 12 或 12.30 都算对；差超过半个最小单位就判编数。
    """
    bad = []
    for tok in re.findall(r"\d+(?:\.\d+)?", line):
        if tok in pool:
            continue
        try:
            v = float(tok)
        except ValueError:
            continue
        if any(abs(v - float(p)) <= 0.5 for p in pool if p.replace(".", "", 1).isdigit()):
            continue
        bad.append(tok)
    return bad



def _compact(context: dict, plans: list[dict], degraded: list[str] | None) -> str:
    """把上下文与三方案压成一段短文本：只留判断需要的数，控制 token。"""
    ctx = {}
    for k, label in (("city", "城市"), ("employees", "在岗人数"), ("budget", "预算元"),
                     ("salary_band", "企业自报薪资带宽万"), ("turnover_rate", "企业自报流失率")):
        if context.get(k) is not None:
            ctx[label] = context.get(k)
    pos = [{"族": p.get("job_family"), "人": p.get("headcount"), "级别": p.get("level")}
           for p in (context.get("positions") or [])]
    hbf = context.get("headcount_by_family") or {}
    rows = []
    for p in plans:
        b = (p.get("blocks") or {}).get("budget") or {}
        row = {
            "方案": p.get("label"),
            "一年要花万": round(float(b.get("total") or 0) / 10000, 1),
            "预算还剩万": None if b.get("margin") is None else round(float(b.get("margin")) / 10000, 1),
            "用掉预算": (f"{round(float(b.get('total') or 0) / float(b.get('budget')) * 100)}%"
                        if b.get("budget") else "未判定"),
            # 这里必须是"没超/超了"而不是布尔：键名问的是"是否超预算"，
            # 若塞 true，模型会读成"超了"，和结余为正直接打架（本轮踩过的坑）
            "是否超预算": ("没超" if b.get("compliant") is True
                          else ("超了" if b.get("compliant") is False else "未判定")),
            "招几人": p.get("headcount"),
            "留人覆盖几人": p.get("roster_covered"),
        }
        # 差额由调用方算好再传；没有就不要塞 null 进去，否则模型会拿 null 当结论写
        if p.get("delta") is not None:
            row["比A少花万"] = round(float(p["delta"]) / 10000, 1)
        rows.append(row)
    rm = (plans[0].get("risk_model") or {}) if plans else {}
    body = {
        "上下文": ctx,
        "编制": pos,
        "在岗分布": hbf,
        "方案": rows,
        "风险": {"预计走几人": rm.get("expected_total_leavers"), "外部基准b系数": rm.get("b"),
                 "流失估算折算": rm.get("k_local"), "折算样本n": rm.get("k_local_n")},
        "样本不足与降级项": (degraded or [])[:4],
    }
    return json.dumps(body, ensure_ascii=False, default=str)


def _rule_version(plans: list[dict]) -> dict:
    """无模型时的规则版：合规优先，再比预算占用，最后比成本。"""
    ok = [p for p in plans if (((p.get("blocks") or {}).get("budget") or {}).get("compliant") is True)]
    pool = ok or plans
    best = min(pool, key=lambda p: float(((p.get("blocks") or {}).get("budget") or {}).get("total") or 0))
    why = []
    if ok:
        why.append(f"{len(ok)} 套方案均在预算内，取总成本最低的一套")
    else:
        why.append("没有方案完全在预算内，只能选缺口最小的一套")
    b = (best.get("blocks") or {}).get("budget") or {}
    if b.get("total"):
        why.append(f"{best.get('label')} 一年要花 {round(float(b['total']) / 10000, 1)} 万")
    return {
        "used_llm": False,
        "mode": "rule_only",
        "model": None,
        "recommend": best.get("label"),
        "one_liner": (f"选 {best.get('label')}：预算内总成本最低" if ok
                      else f"选 {best.get('label')}：预算缺口最小"),
        "why": why,
        "cautions": ["仅比较成本与合规，未评估团队结构与业务节奏"],
        "missing": [],
        "next": [],
        "dropped": [],
        "checked_numbers": 0,
        "llm_state": llm.state(),
    }


def advise(context: dict, plans: list[dict], degraded: list[str] | None = None) -> dict:
    """plans: [{label, headcount, roster_covered, delta, blocks:{budget}}]"""
    if not plans:
        return {"used_llm": False, "mode": "no_plan", "model": None,
                "recommend": None, "one_liner": "没有可比方案，先跑推演",
                "why": [], "cautions": [], "missing": [], "next": []}

    if not llm.available():
        return _rule_version(plans)

    compact = _compact(context, plans, degraded)
    pool = _num_set(compact)
    data = llm.chat_json(_SYS, compact, use="decision_advice")
    if not isinstance(data, dict) or not data.get("recommend"):
        LOG.warning("决策顾问没给出可用结论，降级为规则版")
        out = _rule_version(plans)
        out["mode"] = "rule_fallback_after_llm"
        return out

    # 兜底：模型挑了不存在的方案，或把 why 写成字符串，一律规范化
    labels = [str(p.get("label")) for p in plans]
    rec = str(data.get("recommend"))
    if rec not in labels and not any(rec.startswith(x) for x in labels):
        rec = labels[0]

    dropped = []

    def _ls(key: str, cap: int) -> list[str]:
        v = data.get(key)
        if isinstance(v, str):
            v = [v]
        out = []
        for x in (v or []):
            s = str(x).strip()
            bad = _bad_numbers(s, pool)
            if bad:
                # 引用了材料里不存在的数字 → 这条不采信，留给前端如实展示"剔除了什么"
                dropped.append({"field": key, "text": s[:120], "bad_numbers": bad})
                continue
            out.append(s[:80])
        return out[:cap]

    one_liner = str(data.get("one_liner") or "")[:80]
    if _bad_numbers(one_liner, pool):
        dropped.append({"field": "one_liner", "text": one_liner, "bad_numbers": _bad_numbers(one_liner, pool)})
        one_liner = f"模型建议选 {rec}，但结论里引用了材料中没有的数字，已降级为只保留方案选择"

    return {
        "used_llm": True,
        "mode": "llm",
        "model": llm.model(),
        "recommend": rec,
        "one_liner": one_liner,
        "why": _ls("why", 3),
        "cautions": _ls("cautions", 3),
        "missing": _ls("missing", 3),
        "next": _ls("next", 3),
        # 数字核对结果：模型说的每一条都回查过给定材料，编出来的数不采信
        "dropped": dropped,
        "checked_numbers": len(pool),
        # 模型版也带上状态（开关/provider/模型名/原因），页面折叠里的"模型状态"统一读这里
        "llm_state": llm.state(),
    }
