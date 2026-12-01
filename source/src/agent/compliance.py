"""合规检查清单（R13-1）。

规则不是拍脑袋写的：每一条都挂到 `data/real/kb.jsonl` 里 36 条法规原文之一，
输出带 条文编号 + 出处；知识库里没有原文的事项（竞业限制、工时上限、社保基数）
**明确标成"知识库未收录，须法务确认"**，不假装能自动判定。

判定只依赖方案里已经有的字段（招几人、是否调薪、是否降档/分摊、报价与带宽、
是否走 OCR 简历），所以同一份方案每次判定结果一致。
"""
from __future__ import annotations

import json
from functools import lru_cache

from src.common.config import data_path


@lru_cache(maxsize=1)
def _policy_rows() -> tuple[dict, ...]:
    p = data_path("real", "kb.jsonl")
    if not p.exists():
        return ()
    rows = []
    try:
        for line in p.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            if r.get("kind") == "policy" and not r.get("is_mock"):
                rows.append(r)
    except (OSError, ValueError):
        return ()
    return tuple(rows)


def _cite(fragment: str) -> dict | None:
    """按原文片段找条文，返回 {kb_id, section, source, excerpt}。找不到就是 None。"""
    for r in _policy_rows():
        text = str(r.get("text") or "")
        if fragment and fragment in text:
            return {
                "kb_id": r.get("kb_id"),
                "section": r.get("section"),
                "source": r.get("source"),
                "excerpt": text[:96],
            }
    return None


# (key, 名称, 分组, 引文片段, 判定函数)
# 判定函数返回 (status, detail, action)。status: ok / todo / legal / na
def _r_notice(f):
    if not f.get("hire_n"):
        return "na", "本方案不招人，告知义务不触发", ""
    return "ok", "方案已列明岗位、城市、报价区间；面谈时还须书面告知工作条件与职业危害", ""


def _r_no_fee(f):
    return "ok", "系统不涉及向候选人收费、押金或扣证件；发给候选人的材料里也不要出现此类条款", ""


def _r_contract(f):
    if not f.get("hire_n"):
        return "na", "本方案不招人，签约时限不触发", ""
    return "todo", "新员工到岗之日起 30 日内须订立书面劳动合同（先签后上岗更稳）", "把合同模板与签约日期写进入职清单"


def _r_probation_cap(f):
    if not f.get("hire_n"):
        return "na", "本方案不招人，试用期不触发", ""
    return "legal", ("合同期限未在文档中给出，无法自动判定试用期是否超上限；"
                     "按法条：合同 3 个月–1 年 ≤1 个月，1–3 年 ≤2 个月，3 年以上 ≥6 个月上限；"
                     "同一人只能约定一次试用期"), "签约前核对合同期与试用期天数"


def _r_probation_pay(f):
    if not f.get("hire_n"):
        return "na", "本方案不招人，试用期工资不触发", ""
    band_min = f.get("band_min")
    offer_min = f.get("offer_min")
    if band_min and offer_min:
        if float(offer_min) >= float(band_min) * 0.8:
            return "ok", (f"最低报价 {offer_min / 10000:.1f} 万 ≥ 带宽下限 80%"
                          f"（{band_min * 0.8 / 10000:.1f} 万），试用期工资下限一般可满足"), ""
        return "legal", (f"最低报价 {offer_min / 10000:.1f} 万 低于带宽下限的 80%"
                         f"（{band_min * 0.8 / 10000:.1f} 万），试用期按 80% 发可能触碰下限"), \
            "核对试用期工资不低于同岗最低档工资或约定工资的 80%，且不低于当地最低工资"
    return "legal", "文档未给带宽，无法算 80% 下限；试用期工资按约定工资的 80% 且不低于当地最低工资执行", \
        "补带宽或当地最低工资标准"


def _r_social_reg(f):
    if not f.get("hire_n"):
        return "na", "本方案不招人，社保登记不触发", ""
    return "todo", "用工之日起 30 日内办理社保登记（五险同办，不得以试用期为由拖延）", "入职清单加一条社保登记"


def _r_social_base(f):
    return "legal", ("缴费基数按当地社保经办机构口径核定（通常按上年月平均工资，设上下限）；"
                     "系统不掌握当地基数，不做金额判定"), "由 HR 按参保地基数核定，不按报价倒推"


def _r_overtime_pay(f):
    if not f.get("workload_spread"):
        return "na", "方案没有把工作量分摊给在职员工，加班工资条款不触发", ""
    return "legal", ("方案含“少招/由同事分担”，需评估是否产生加班；延时 150%、休息日 200%、"
                     "法定节假日 300% 支付"), "先算缺口工时，再决定是加班还是顺延"


def _r_hours_cap(f):
    if not f.get("workload_spread"):
        return "na", "方案没有把工作量分摊给在职员工，工时上限不触发", ""
    return "legal", ("知识库只收录了加班工资条款，未收录《劳动法》每月加班上限条文，"
                     "无法自动判定；工作量分摊前须由法务确认工时安排"), "补录条文后再自动判定"


def _r_raise_written(f):
    if not f.get("raise_any"):
        return "na", "方案不含调薪，书面变更不触发", ""
    return "todo", "调薪属劳动合同约定内容变更，须协商一致并采用书面形式（补充协议或调薪单）", \
        "调薪名单与书面确认一起归档"


def _r_noncompete(f):
    if not f.get("senior"):
        return "na", "本方案岗位不涉及高级/核心岗位，竞业限制不触发", ""
    return "legal", ("知识库未收录《劳动合同法》竞业限制条款（第二十三、二十四条），"
                     "不能自动判定；高级岗位如需约定，须法务出条款并约定补偿"), "法务出竞业协议模板"


def _r_settle(f):
    if not (f.get("turnover_known") or f.get("retain_any")):
        return "na", "方案不涉及离职结算", ""
    return "todo", "解除或终止劳动合同时一次付清工资，离职结算单与最后一个月工资同日完成", \
        "离职清单加“一次付清”勾选项"


def _r_personal_info(f):
    if not f.get("ocr"):
        return "na", "本次未走简历/证件截图 OCR，个人信息处理条款不触发", ""
    return "todo", "简历与证件截图属个人信息：处理前须告知目的、方式、种类与保存期限，并取得同意", \
        "上传页写明“仅用于本次分析，7 天后删除”"


def _r_three_period(f):
    return "na", "清单只到岗位与名额，不涉及具体人员；如涉及孕期/产期/哺乳期员工，单独走法务", ""


RULES = [
    ("notice", "招聘告知义务", "招聘", "用人单位招用劳动者时，应当如实告知劳动者工作内容", _r_notice),
    ("no_fee", "禁止收费、押金、扣证件", "招聘", "不得扣押劳动者的居民身份证和其他证件", _r_no_fee),
    ("contract", "30 日内订立书面合同", "合同", "已建立劳动关系，未同时订立书面劳动合同的", _r_contract),
    ("probation_cap", "试用期上限", "合同", "试用期不得超过一个月", _r_probation_cap),
    ("probation_pay", "试用期工资下限", "薪酬", "不得低于本单位相同岗位最低档工资或者劳动合同约定工资的百分之八十", _r_probation_pay),
    ("social_reg", "30 日内社保登记", "社保", "应当自用工之日起三十日内为其职工向社会保险经办机构申请办理社会保险登记", _r_social_reg),
    ("social_base", "社保缴费基数", "社保", "用人单位应当自行申报、按时足额缴纳社会保险费", _r_social_base),
    ("overtime_pay", "加班工资 150/200/300", "工时", "150％支付劳动者工资", _r_overtime_pay),
    ("hours_cap", "每月加班工时上限", "工时", "", _r_hours_cap),
    ("raise_written", "调薪须书面变更", "薪酬", "变更劳动合同，应当采用书面形式", _r_raise_written),
    ("noncompete", "竞业限制", "合同", "", _r_noncompete),
    ("settle", "离职一次付清", "离职", "一次付清劳动者工资", _r_settle),
    ("personal_info", "个人信息告知与同意", "数据", "应当以显著方式、清晰易懂的语言真实、准确、完整地", _r_personal_info),
    ("three_period", "三期女职工保护", "离职", "不得因女职工怀孕、生育、哺乳降低其工资", _r_three_period),
]

STATUS_LABEL = {"ok": "已满足", "todo": "按规办理", "legal": "需法务确认", "na": "不适用"}


def build(facts: dict | None = None) -> dict:
    """生成清单。facts 缺项时按"未知"处理，不猜。"""
    f = dict(facts or {})
    items = []
    for key, name, group, frag, fn in RULES:
        try:
            status, detail, action = fn(f)
        except Exception:  # noqa: BLE001 —— 单条规则坏了不能拖垮整张清单
            status, detail, action = "legal", "规则执行异常，交法务人工核对", ""
        law = _cite(frag) if frag else None
        if law is None and status != "na":
            status = "legal"
            detail = (detail + "；") if detail else ""
            detail += "知识库未收录该条原文，无法给出条文定位，须法务按现行法规确认"
        items.append({
            "key": key, "name": name, "group": group,
            "status": status, "status_label": STATUS_LABEL.get(status, status),
            "detail": detail, "action": action,
            "law": law, "has_source": bool(law),
        })

    counts = {s: 0 for s in ("ok", "todo", "legal", "na")}
    for it in items:
        counts[it["status"]] += 1
    legal = [it for it in items if it["status"] == "legal"]
    todo = [it for it in items if it["status"] == "todo"]
    page = []
    page.append(f"共 {len(items)} 项：已满足 {counts['ok']}、按规办理 {counts['todo']}、"
                f"需法务确认 {counts['legal']}、不适用 {counts['na']}")
    if legal:
        page.append("交法务：" + "、".join(f"{it['name']}" for it in legal))
    if todo:
        page.append("交 HR 执行：" + "、".join(f"{it['name']}" for it in todo))
    page.append("依据：知识库 36 条法规原文（人社部/中国政府网/全国人大网）；"
                "未收录条文的事项只标“需法务确认”，不做自动判定")
    return {
        "items": items,
        "counts": counts,
        "legal_items": [it["name"] for it in legal],
        "todo_items": [it["name"] for it in todo],
        "page": page,
        "notice": "本清单只做提示，不构成法律意见；最终以法务与参保地口径为准",
    }
