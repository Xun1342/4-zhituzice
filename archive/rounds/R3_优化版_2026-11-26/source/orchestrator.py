"""R4-4 推演循环。

三条铁律：
1 最多 max_steps 步，全局 tool_timeout_sec 秒超时，超了立刻收口返回已完成部分；
2 每一步都记进 trace（工具名、入参、返回值摘要），前端推演工作台直接渲染这份 trace，
   它是"可溯源"这条亮点的实证，不是日志；
3 任何一个工具失败都不许让流程崩，必须给出可读的降级结果并写进 risks。

输出固定八块：结论摘要、招聘组合、薪资建议、留人安排、预算分配、执行路径、依据链、风险与假设。
"""
from __future__ import annotations

import time
from typing import Any

from src.agent import tools
from src.common.config import cfg
from src.common.errors import E_MAX_STEPS, E_PARAM_MISSING
from src.common.response import tool_err, tool_ok

BLOCKS = ["summary", "hiring_plan", "salary_advice", "retention",
          "budget", "execution", "evidence", "risks"]

LEVEL_TO_GROUP = {"L1": "junior", "L2": "junior", "L3": "mid", "L4": "senior"}


def _wan(yuan: float | None) -> str:
    if yuan is None:
        return "—"
    return f"{yuan / 10000:.1f} 万"


class Runner:
    def __init__(self, switches: dict | None = None):
        self.cfg_switches = dict(cfg("eval_switches", {}) or {})
        if switches:
            self.cfg_switches.update(switches)
        self.max_steps = int(cfg("max_steps", 6))
        self.deadline = time.time() + float(cfg("tool_timeout_sec", 40))
        self.trace: list[dict] = []
        self.degraded: list[str] = []
        self.step_no = 0
        self.market_on = bool(self.cfg_switches.get("market", True))
        self.risk_on = bool(self.cfg_switches.get("risk", True))
        self.toolcall_on = bool(self.cfg_switches.get("toolcall", True))

    # ---- 单步执行：统一收口，失败只降级不外抛 ----
    def call(self, tool_name: str, **kwargs) -> dict | None:
        if self.step_no >= self.max_steps:
            self.degraded.append(f"达到最大步数 {self.max_steps}，{tool_name} 未执行")
            return None
        if time.time() > self.deadline:
            self.degraded.append(f"超过全局超时，{tool_name} 未执行")
            return None
        self.step_no += 1
        t0 = time.time()
        fn = tools.TOOLS[tool_name]
        try:
            res = fn(**kwargs)
        except Exception as exc:  # noqa: BLE001 双保险：工具内部也兜了
            res = tool_err(E_PARAM_MISSING, f"工具异常：{exc}")
        cost = round((time.time() - t0) * 1000, 1)
        entry = {
            "step": self.step_no,
            "tool": tool_name,
            "args": {k: (v if not isinstance(v, (dict, list)) else "…") for k, v in kwargs.items()},
            "ok": bool(res.get("ok")),
            "summary": self._summarize(tool_name, res),
            "elapsed_ms": cost,
        }
        self.trace.append(entry)
        if not res.get("ok"):
            self.degraded.append(f"{tool_name} 失败：{(res.get('error') or {}).get('message')}")
            return None
        return res.get("data")

    @staticmethod
    def _summarize(tool_name: str, res: dict) -> str:
        if not res.get("ok"):
            return (res.get("error") or {}).get("message") or "失败"
        d = res.get("data") or {}
        if tool_name == "salary_percentile":
            return f"P50 {_wan(d.get('p50') * 10000 if d.get('p50') else None)}，样本 {d.get('sample_size')}，口径 L{d.get('fallback_level')}"
        if tool_name == "query_job_market":
            return f"命中 {d.get('total')} 条样本"
        if tool_name == "attrition_risk":
            return f"{len(d.get('tiers', []))} 个岗位族分档，校准 b={d.get('calibration', {}).get('b')}"
        if tool_name == "budget_calc":
            return f"总成本 {_wan(d.get('total'))}，结余 {_wan(d.get('margin'))}，合规 {d.get('compliant')}"
        if tool_name == "retrieve_policy":
            return f"命中 {len(d.get('snippets', []))} 条依据"
        return "完成"


def run(context: dict, switches: dict | None = None) -> dict:
    """context 至少含 city、positions、budget；其余字段缺失就降级，不许编。

    context 形如：
      {"employees":118,"city":"福州","budget":900000,
       "positions":[{"job_family":"后端开发","headcount":3,"level":"L2"}],
       "salary_band":{"min":150000,"max":220000},
       "turnover_rate":0.18,"headcount_by_family":{"后端开发":30,"前端开发":12}}
    """
    try:
        if not isinstance(context, dict):
            return tool_err(E_PARAM_MISSING, "context 必须是对象")
        city = context.get("city")
        positions = context.get("positions") or []
        if not city:
            return tool_err(E_PARAM_MISSING, "缺 city，城市是一级维度，不许当默认值处理")
        if not positions:
            return tool_err(E_PARAM_MISSING, "缺 positions（招聘岗位与人数），没有编制目标就算不出方案")

        r = Runner(switches)

        if not r.toolcall_on:
            # 消融：关工具调用，退化为一次提示
            return tool_ok({
                "switches": r.cfg_switches,
                "blocks": _degenerate_blocks(context, "已关闭工具调用：本组只输出一次笼统提示，不产出方案"),
                "trace": [],
                "degraded": ["工具调用开关关闭"],
                "steps_used": 0,
            })

        budget = context.get("budget")
        band = context.get("salary_band") or {}
        pcts: dict[str, dict] = {}
        market_hits: dict[str, int] = {}

        # 未收录的岗位族必须先澄清：用带宽硬凑价格等于把别的岗位价安到它头上
        unknown = [p.get("job_family") for p in positions
                   if p.get("job_family") not in tools._known_families()]
        if unknown:
            return tool_err(E_PARAM_MISSING,
                            f"未收录的岗位族：{'、'.join(str(u) for u in unknown)}，请先确认岗位族再测算")

        # 步骤 1：分位。样本条数直接从分位结果取，不再为每族单查一次市场明细，
        # 否则三个岗位族的场景要 6 步，预算测算会被挤出步数上限（S7 就是这么崩的）
        for pos in positions:
            fam = pos.get("job_family")
            if r.market_on:
                sp = r.call("salary_percentile", job_family=fam, city=city)
                if sp:
                    pcts[fam] = sp
                    market_hits[fam] = sp.get("sample_size")
            else:
                r.degraded.append(f"市场数据开关关闭，{fam} 无分位")

        # 步骤 3：风险
        risk = None
        if r.risk_on:
            hbf = context.get("headcount_by_family")
            if hbf:
                risk = r.call("attrition_risk", profile={
                    "headcount_by_family": hbf,
                    "r_real": context.get("turnover_rate"),
                    "turnover_by_family": context.get("turnover_by_family"),
                })
            else:
                r.degraded.append("未提供各岗位族在岗人数，风险测算与留人金额无法给出")
        else:
            r.degraded.append("风险模型开关关闭")

        # 步骤 4：预算
        items = []
        plan_rows = []
        shrink_note = None
        for pos in positions:
            fam = pos.get("job_family")
            head = int(pos.get("headcount") or 0)
            level = pos.get("level") or "L2"
            p = pcts.get(fam) or {}
            offer = pos.get("offer_salary_year")
            if offer is None and p.get("p50"):
                offer = p["p50"] * 10000
            if not offer and band.get("max"):
                band_ratio = float(cfg("band_fallback_ratio", 0.95))
                offer = band["max"] * band_ratio
                r.degraded.append(
                    f"{fam} 无市场分位，改用企业带宽上限 {band_ratio:.0%} 折，属假设值")
            plan_rows.append({"job_family": fam, "headcount": head, "level": level,
                              "offer_salary_year": offer, "p25": (p.get("p25") or 0) * 10000 or None,
                              "p50": (p.get("p50") or 0) * 10000 or None,
                              "p75": (p.get("p75") or 0) * 10000 or None,
                              "fallback_level": p.get("fallback_level"),
                              "market_samples": market_hits.get(fam)})
            items.append({"type": "recruit", "job_family": fam, "city": city, "headcount": head,
                          "offer_salary_year": offer, "band_max": band.get("max")})

        # 留人：只有拿到在岗人数与市场 P50 才算钱，否则只给动作不给金额。
        # 关键约束：留人不得吃掉招聘预算，也不得超出 budget_split 给的份额，
        # 否则任何场景都会"招聘+留人"一起超支，预算合规率永远上不去。
        hbf = context.get("headcount_by_family") or {}
        retention_plan: list[dict] = []
        recruit_total = sum(
            float(i.get("offer_salary_year") or 0) * int(i["headcount"]) * (1 + float(cfg("recruit_overhead_ratio", 0.25)))
            for i in items if i["type"] == "recruit"
        )
        retain_cap: float | None = None
        if budget:
            split = dict(cfg("budget_split", {}) or {})
            retain_cap = min(float(budget) * float(split.get("retain", 0.3)),
                             max(0.0, float(budget) - recruit_total))
        if risk and hbf:
            bands = [float(x) for x in cfg("raise_bands", [0.05, 0.10, 0.15])]
            raise_ratio = bands[1] if len(bands) > 1 else bands[0]
            train_min = float(cfg("retain_training_per_capita", [3000, 8000])[0])
            for tier in risk.get("tiers", []):
                # 只跳过低风险族。中风险不写进留人计划，等于把"可能会走"的人默认放走，
                # 而这批人恰恰是先验分档里排第二的那一档，B 端不会认这个账
                if tier.get("risk_level") == "低":
                    continue
                fam = tier["job_family"]
                p50 = ((pcts.get(fam) or {}).get("p50") or 0) * 10000
                head = int(tier.get("headcount") or 0)
                if not p50 or not head:
                    retention_plan.append({
                        "job_family": fam, "risk_level": tier["risk_level"], "headcount": head,
                        "action": "30 天内留谈 + 晋升通道", "covered": 0, "cost": None,
                        "note": "缺该族市场分位，不给金额，只给动作",
                    })
                    continue
                cover_ratio = float(cfg("retain_coverage_ratio", 0.4))
                desired = max(1, int(head * cover_ratio))
                unit = p50 * raise_ratio + train_min
                if retain_cap is None:
                    cover, capped = desired, False
                else:
                    affordable = int(retain_cap // unit) if unit > 0 else 0
                    cover = min(desired, affordable)
                    capped = cover < desired
                if cover > 0:
                    items.append({"type": "retain_adjust", "job_family": fam, "headcount": cover,
                                  "current_salary_year": p50, "raise_ratio": raise_ratio})
                    items.append({"type": "retain_nonmonetary", "job_family": fam,
                                  "headcount": cover, "per_capita": train_min})
                    if retain_cap is not None:
                        retain_cap = max(0.0, retain_cap - cover * unit)
                if capped:
                    r.degraded.append(
                        f"{fam} 留人预算不足：计划覆盖 {desired} 人，按预算只能覆盖 {cover} 人")
                retention_plan.append({
                    "job_family": fam, "risk_level": tier["risk_level"], "headcount": head,
                    "action": f"留谈 + 覆盖 {cover} 人调薪 {raise_ratio:.0%} + 培训",
                    "covered": cover,
                    "cost": round(cover * unit, 2) if cover else 0,
                    "note": (f"受留人预算上限约束，未能覆盖全部关键人" if capped
                             else f"覆盖关键人 {cover_ratio:.0%}（{cover} 人）"),
                })
        elif not risk:
            retention_plan.append({"job_family": "全部", "risk_level": "未测算",
                                   "action": "风险模型未启用，只给通用建议", "covered": 0,
                                   "cost": None, "note": "开风险模型后才给金额"})
        elif not hbf:
            retention_plan.append({"job_family": "全部", "risk_level": "无法测算",
                                   "action": "请补充各岗位族在岗人数", "covered": 0,
                                   "cost": None, "note": "缺在岗人数，留人金额算不出来"})

        budget_res = None
        if budget:
            budget_res = r.call("budget_calc", items=items, budget=float(budget))
        else:
            # 预算缺失不阻断：照常算招聘与留人成本，但合规判定置空，
            # 否则会出现"有方案却没有金额"的空壳，等于白算
            r.degraded.append("未提供本季度预算，只给量级参考，不判断是否超支")
            retain_items_total = sum(
                (float(i.get("current_salary_year") or 0) * float(i.get("raise_ratio") or 0)
                 + float(i.get("per_capita") or 0)) * int(i.get("headcount") or 0)
                for i in items if i["type"] != "recruit"
            )
            ref_budget = max(1.0, recruit_total + retain_items_total)
            budget_res = r.call("budget_calc", items=items, budget=ref_budget)
            if budget_res:
                budget_res["compliant"] = None
                budget_res["budget"] = None
                budget_res["margin"] = None
                budget_res["note"] = "预算未提供，compliant 不可判定"
                shrink_note = "预算缺失，以下金额为按市场 P50 的参考量级，不代表可执行方案"

        # 预算不够时的取舍顺序：先延到岗周期，再降级别，最后减人数
        choices = []
        if budget_res and budget_res.get("compliant") is False and budget:
            gap = -float(budget_res.get("margin") or 0)
            choices.append({"order": 1, "action": "延长到岗周期至下一季度，把部分编制顺延",
                            "effect": "当期现金压力下降，但业务缺口延续"})
            choices.append({"order": 2, "action": "把部分岗位由中级降为初级，按 P25 报价",
                            "effect": f"约可省 {_wan(gap * 0.35)}，但产出能力下降"})
            choices.append({"order": 3, "action": "减少招聘人数，缺口约 " +
                            f"{round(gap / max((i.get('offer_salary_year') or 1) * 1.25 for i in items if i['type']=='recruit'), 1)} 人",
                            "effect": "预算合规，但编制目标无法达成"})

        # 步骤 5：依据检索（法条 + 项目口径一起捞，法规原文已入库 36 条）
        policy = r.call("retrieve_policy", query="试用期 劳动合同 工资支付 社保", top_k=4)

        blocks = _assemble(context, positions, plan_rows, pcts, market_hits, risk,
                           budget_res, policy, r, choices, shrink_note, band, retention_plan)
        return tool_ok({
            "switches": r.cfg_switches,
            "blocks": blocks,
            "trace": r.trace,
            "degraded": r.degraded,
            "steps_used": r.step_no,
        })
    except Exception as exc:  # noqa: BLE001
        return tool_err(E_PARAM_MISSING, f"推演流程异常：{exc}")


def _assemble(context, positions, plan_rows, pcts, market_hits, risk, budget_res,
              policy, runner, choices, shrink_note, band, retention_plan) -> dict:
    city = context["city"]
    emp = context.get("employees")
    total_head = sum(int(p.get("headcount") or 0) for p in positions)
    total_cost = (budget_res or {}).get("total")
    budget = context.get("budget")

    # 结论摘要：三行，十秒能看懂
    line1 = f"本次计划招 {total_head} 人（" + "、".join(
        f"{p['job_family']} {p['headcount']} 人" for p in positions) + f"），城市 {city}。"
    if budget and budget_res:
        line2 = (f"按市场 P50 报价，总成本约 {_wan(total_cost)}，"
                 + (f"预算 {_wan(budget)} 内可执行，结余 {_wan(budget_res.get('margin'))}。"
                    if budget_res.get("compliant") else f"超出预算 {_wan(-float(budget_res.get('margin') or 0))}，需取舍。"))
    else:
        line2 = f"预算未提供，按 P50 测算参考总成本约 {_wan(total_cost)}，不可判定是否超支。"
    risks_txt = "；".join(runner.degraded[:2]) if runner.degraded else "关键字段齐全，无主要缺口。"
    line3 = f"主要风险：{risks_txt}"

    # 招聘组合
    hp = []
    for row in plan_rows:
        hp.append({
            "job_family": row["job_family"],
            "headcount": row["headcount"],
            "level": row["level"],
            "priority": "高" if row["job_family"] in ("后端开发", "算法工程师") else "中",
            "reason": f"市场样本 {row['market_samples'] or 0} 条，P50 {_wan(row['p50'])}"
                      if row["market_samples"] else "无市场样本，按企业带宽保守定价",
        })

    # 薪资建议
    sa = []
    band_check = (budget_res or {}).get("band_check") or []
    for row in plan_rows:
        p50, p25, p75 = row["p50"], row["p25"], row["p75"]
        pos_in_band = None
        if p25 and p75:
            if band.get("min") and band.get("max"):
                pos_in_band = "在带宽内" if band["min"] <= p50 <= band["max"] else "超出带宽，需特批或调级别"
            else:
                pos_in_band = "企业未提供带宽，无法判断倒挂"
        sa.append({
            "job_family": row["job_family"],
            "offer_range": [p25, p75] if p25 else None,
            "recommend": row["offer_salary_year"],
            "market_percentile": f"P50（口径 L{row['fallback_level']}）" if row["fallback_level"] else "无分位",
            "band_check": pos_in_band,
        })

    # 留人安排：直接用带预算约束的 retention_plan，不在这里重算
    rt = retention_plan or [{"job_family": "全部", "risk_level": "未测算",
                             "action": "无可用风险数据", "covered": 0, "cost": None,
                             "note": "缺在岗人数或分位"}]

    # 预算分配
    bs = dict(cfg("budget_split", {}))
    bd = {
        "recruit": (budget_res or {}).get("recruit_cost"),
        "retain": (budget_res or {}).get("retain_cost"),
        "adjust": (budget_res or {}).get("adjust_cost"),
        "total": total_cost,
        "budget": budget,
        "margin": (budget_res or {}).get("margin"),
        "compliant": (budget_res or {}).get("compliant"),
        "default_split": bs,
        "note": shrink_note or "预算分配以实际需求测算为准，默认比例仅作上限参考",
        "replace_proxy": (budget_res or {}).get("replace_proxy"),
    }

    # 执行路径
    weeks = cfg("time_to_hire_weeks", {})
    ex = {
        "channel_priority": ["招聘平台（BOSS/拉勾）", "公司官网校招", "内部推荐"],
        "time_to_hire": {p["job_family"]: weeks.get(
            LEVEL_TO_GROUP.get(p.get("level") or "L2", "mid"), [6, 9])
            for p in positions},
        "milestones": ["第 1 周发布并筛简历", "第 2-3 周面试与报价", "第 4 周起发 offer 并入职"],
        "tradeoff_order": choices,
    }

    # 依据链
    ev = []
    for row in plan_rows:
        if row["market_samples"]:
            ev.append({
                "claim": f"{row['job_family']} P50 报价 {_wan(row['p50'])}",
                "source_type": "市场数据",
                "loc": f"市场数据 {city}{row['job_family']} P50 样本 {row['market_samples']} 条，口径 L{row['fallback_level']}",
            })
    if budget and budget_res:
        ev.append({"claim": f"总成本 {_wan(total_cost)}", "source_type": "预算测算",
                   "loc": "成本四项：新招含 25% 招聘管理系数，替换成本为代理值"})
    if policy and policy.get("snippets"):
        _kind_label = {"policy": "法规原文", "caliber": "口径约定",
                       "market_fact": "披露口径", "risk": "风险先验"}
        # 取 3 条：两条法条之外，还要把项目带宽口径（K001）一并带上——
        # 方案里确实按 band_max 判了"超带宽须特批"，依据链不能只引法律不引自定规则
        for s in policy["snippets"][:3]:
            body = (s.get("text") or "").strip()
            ev.append({
                "claim": body[:60] + ("…" if len(body) > 60 else ""),
                "source_type": _kind_label.get(s.get("kind") or "policy", "依据"),
                "loc": f"{s.get('source')} {s.get('locator') or ''}".strip(),
                "url": (s.get("origin") or "") if s.get("kind") == "policy" else "",
            })
    for d in (risk or {}).get("tiers", [])[:1]:
        ev.append({"claim": f"{d['job_family']} 风险分档 {d['risk_level']}", "source_type": "风险模型",
                   "loc": f"IBM 基准校准，b={(risk or {}).get('calibration', {}).get('b')}"})
    # 校准系数 b 的落点：不是装饰，而是把先验折算成这家企业的年度流失人数
    if risk:
        cal = risk.get("calibration") or {}
        n_exp = cal.get("expected_total_leavers")
        if n_exp is not None:
            lv = cal.get("r_real") if cal.get("r_real") is not None else cal.get("r_level_used")
            ev.append({
                "claim": f"预计年流失 {n_exp} 人（企业口径 {float(lv or 0):.1%}）",
                "source_type": "风险模型",
                "loc": (f"岗位族先验均一化 × 企业实测率，b={cal.get('b')}；"
                        f"IBM 基准 {float(cal.get('r_base') or 0):.2%}，只调水平不改排序"),
            })
    # 留人金额是新增结论，必须自己带出处，否则预算表里多出来的这笔钱没人认账
    for d in retention_plan:
        if not d.get("covered"):
            continue
        ev.append({
            "claim": f"{d['job_family']} 留人覆盖 {d['covered']} 人，{_wan(d.get('cost'))}",
            "source_type": "预算测算",
            "loc": (f"留人上限取预算 30%，按 {d['job_family']} P50 调薪 10% + 培训人均 3000 元；"
                    f"风险分档 {d['risk_level']}（先验 {d.get('headcount')} 人在岗）"),
        })
    if not ev:
        ev.append({"claim": "本方案无可引用依据", "source_type": "无", "loc": "数据缺口过大，结论仅为占位"})

    # 风险与假设
    rk = {
        "assumptions": [
            "报价以市场 P50 为基准，实际发出前需按候选人情况微调",
            "在岗年薪缺失时以市场 P50 代替，会低估或高估留人成本",
            f"替换成本按总成本 × {cfg('replace_cost_ratio', 0.25):.0%} 折算，是人为代理值，不是净收益",
        ],
        "gaps": runner.degraded or ["无"],
        "not_applicable": [
            "本方案不适用于 50 人以下、无独立薪酬体系的小团队",
            "港股与 A 股人均薪酬口径不同，跨市场比较不成立",
        ],
        "disclaimer": "风险分档只用于排干预优先级，不代表具体离职概率",
    }
    # 风险敞口：b 校准后的年度流失人数，供页面与报告引用（不输出单族概率承诺）
    cal_r = (risk or {}).get("calibration") or {}
    if cal_r.get("expected_total_leavers") is not None and risk:
        lv = cal_r.get("r_real") if cal_r.get("r_real") is not None else cal_r.get("r_level_used")
        rk["exposure"] = {
            "expected_leavers_total": cal_r["expected_total_leavers"],
            "annual_rate": round(float(lv or 0), 4),
            "ibm_base_rate": cal_r.get("r_base"),
            "b": cal_r.get("b"),
            "by_family": [
                {"job_family": t.get("job_family"), "headcount": t.get("headcount"),
                 "expected_leavers": t.get("expected_leavers"), "risk_level": t.get("risk_level")}
                for t in (risk.get("tiers") or [])
            ],
            "note": "流失人数是企业实测率折算的期望值，不是预测；分档排序不因 b 变化",
        }

    return {
        "summary": {"lines": [line1, line2, line3], "employees": emp, "city": city},
        "hiring_plan": hp,
        "salary_advice": sa,
        "retention": rt,
        "budget": bd,
        "execution": ex,
        "evidence": ev,
        "risks": rk,
    }


def _degenerate_blocks(context: dict, reason: str) -> dict:
    """关工具调用时的退化输出：结构齐全、内容诚实为空，前端不需要特判。"""
    return {
        "summary": {"lines": ["已关闭工具调用，未做任何测算。", reason, "打开开关后可生成完整方案。"],
                    "employees": context.get("employees"), "city": context.get("city")},
        "hiring_plan": [], "salary_advice": [], "retention": [],
        "budget": {"total": None, "budget": context.get("budget"), "compliant": None, "note": reason},
        "execution": {"channel_priority": [], "time_to_hire": {}, "milestones": [], "tradeoff_order": []},
        "evidence": [{"claim": "无", "source_type": "无", "loc": "工具调用关闭"}],
        "risks": {"assumptions": [], "gaps": [reason], "not_applicable": [], "disclaimer": ""},
    }
