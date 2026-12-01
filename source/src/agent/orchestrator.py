"""R4-4 推演循环。

三条铁律：
1 最多 max_steps 步，全局 tool_timeout_sec 秒超时，超了立刻收口返回已完成部分；
2 每一步都记进 trace（工具名、入参、返回值摘要），前端推演工作台直接渲染这份 trace，
   它是"可溯源"这条亮点的实证，不是日志；
3 任何一个工具失败都不许让流程崩，必须给出可读的降级结果并写进 risks。

输出固定九块：结论摘要、招聘组合、薪资建议、留人安排、留人策略计算、预算分配、执行路径、依据链、风险与假设。
"""
from __future__ import annotations

import re
import time
from typing import Any

from src.agent import llm
from src.agent import policy as pol
from src.agent import policy_engine
from src.agent import tools
from src.common import calibration
from src.common.config import cfg
from src.common.errors import E_MAX_STEPS, E_PARAM_MISSING
from src.common.response import tool_err, tool_ok

BLOCKS = ["summary", "hiring_plan", "salary_advice", "retention", "strategy",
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
            p50 = d.get("p50") * 10000 if d.get("p50") else None
            return (f"P50 {_wan(p50)}，样本 {d.get('sample_size')}，"
                    f"口径 L{d.get('fallback_level')}")
        if tool_name == "query_job_market":
            return f"命中 {d.get('total')} 条样本"
        if tool_name == "attrition_risk":
            cal = d.get("calibration", {}) or {}
            if cal.get("basis") == "company_actual":
                return f"{len(d.get('tiers', []))} 个岗位族分档，校准 b={cal.get('b')}"
            return f"{len(d.get('tiers', []))} 个岗位族分档（行业基线，未获企业离职数据，只给分档）"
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

        # 前置步数校验：每族一次分位 + 风险 + 预算 + 依据，族数超过 max_steps-3 必然收口残缺。
        # 与其跑到第 6 步才静默丢掉依据链，不如一开始就告诉调用方"分批测"。
        if r.market_on:
            # 计数口径与下面的实际查询一致：按（族, 级别）去重，不是按族去重
            keys = {(p.get("job_family"), p.get("level")) for p in positions}
            need = len(keys) + 3
            if need > r.max_steps:
                return tool_err(E_MAX_STEPS,
                                f"岗位族与级别组合 {len(keys)} 个，连同风险、预算、依据共需 {need} 步，"
                                f"超过上限 {r.max_steps} 步；请分批测算或调高 max_steps")

        # 步骤 1：分位。样本条数直接从分位结果取，不再为每族单查一次市场明细，
        # 否则三个岗位族的场景要 6 步，预算测算会被挤出步数上限（S7 就是这么崩的）
        pcts_level: dict[tuple, dict] = {}
        seen_keys: set[tuple] = set()
        for pos in positions:
            fam = pos.get("job_family")
            lv = pos.get("level")
            if (fam, lv) in seen_keys:
                continue   # 同族同级别只查一次：重复调用既占步数，又让后一次覆盖前一次的报价
            seen_keys.add((fam, lv))
            if r.market_on:
                sp = r.call("salary_percentile", job_family=fam, city=city, level=lv)
                if sp:
                    pcts[fam] = sp
                    pcts_level[(fam, lv)] = sp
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
            p = pcts_level.get((fam, level)) or pcts_level.get((fam, None)) or pcts.get(fam) or {}
            # 分位来源分四级，决定"这个数字能不能拿来定价"：
            #   local 该城该族实测且样本过门槛 → 可定价
            #   thin  同城同族但样本不足 / 系数估算 → 给数字但必须标注仅参考
            #   ref   省域全族锚点、全国口径 → 只能对比，不能给它定价（那就是硬算）
            #   none  查不到
            min_n = float(cfg("percentile_min_sample", 30))
            note = str(p.get("note") or "")
            pb = str(p.get("basis") or "")
            n_eff = float(p.get("n_eff") or p.get("sample_size") or 0)
            if not p or not p.get("p50"):
                basis = "none"
            elif pb == "measured" and n_eff >= min_n:
                basis = "local"
            elif pb in ("measured", "coefficient"):
                basis = "thin"
            else:
                basis = "ref"
            if basis == "thin":
                if pb == "coefficient" and n_eff >= min_n:
                    # 折算过的样本量够门槛，问题在"没有同级别实测"，不是"样本不足"——
                    # 这两句在页面上意思完全不同，不能混着写
                    r.degraded.append(
                        f"{fam} 无同级别实测，按职级系数折算（族级参考样本 {n_eff:.1f} 条），报价仅参考")
                else:
                    r.degraded.append(
                        f"{fam} 样本 {n_eff or p.get('sample_size') or 0} 条低于 {min_n:.0f} 门槛"
                        f"（{pb or '口径未知'}），报价仅参考")
            elif basis == "ref":
                r.degraded.append(
                    f"{city}无该族实测样本，{fam} 只有{'全国' if '全国' in note else '省域'}锚点"
                    f"（P50 {p.get('p50')} 万），不作定价依据")
            offer = pos.get("offer_salary_year")
            offer_from = "user"
            if offer is None and basis in ("local", "thin") and p.get("p50"):
                offer = p["p50"] * 10000
                offer_from = "percentile"
            if offer is None and band.get("max"):
                band_ratio = float(cfg("band_fallback_ratio", 0.95))
                offer = band["max"] * band_ratio
                offer_from = "band"
                r.degraded.append(
                    f"{fam} 无可定价分位，改用企业带宽上限 {band_ratio:.0%} 折，属假设值")
            # 报价纠偏：同城同族有过"预测 vs 实发"对照时按比值上浮/下修。
            # 只动系统推算出来的价，用户显式给的 offer_salary_year 一律不动。
            calib = {}
            if offer and offer_from != "user":
                cal = calibration.offer_ratio(city, fam, level)
                if cal.get("ratio") and abs(float(cal["ratio"]) - 1.0) > 0.01:
                    before = offer
                    offer = round(offer * float(cal["ratio"]), 2)
                    calib = {"ratio": cal["ratio"], "n": cal.get("n"),
                             "pred_wan": cal.get("pred_wan"), "actual_wan": cal.get("actual_wan")}
                    r.degraded.append(
                        f"{fam} {level} 报价按本地实发校准 ×{cal['ratio']}"
                        f"（{_wan(before)} → {_wan(offer)}，n={cal.get('n')}）")
            plan_rows.append({"job_family": fam, "headcount": head, "level": level,
                              "offer_salary_year": offer, "p25": (p.get("p25") or 0) * 10000 or None,
                              "p50": (p.get("p50") or 0) * 10000 or None,
                              "p75": (p.get("p75") or 0) * 10000 or None,
                              "fallback_level": p.get("fallback_level"),
                              "market_basis": basis,
                              "price_basis": pb,
                              "cap_by_upper": p.get("cap_by_upper"),
                              "p50_raw_coefficient": p.get("p50_raw_coefficient"),
                              "offer_from": offer_from,
                              "calib": calib,
                              "market_samples": market_hits.get(fam)})
            if offer is None:
                r.degraded.append(f"{fam} 无本地样本且企业未提供带宽，未计入成本，方案不完整")
                continue
            items.append({"type": "recruit", "job_family": fam, "city": city, "headcount": head,
                          "offer_salary_year": offer, "band_max": band.get("max"),
                          "salary_basis": basis})

        # 留人：只有拿到在岗人数与市场 P50 才算钱，否则只给动作不给金额。
        # 关键约束：留人不得吃掉招聘预算，也不得超出 budget_split 给的份额，
        # 否则任何场景都会"招聘+留人"一起超支，预算合规率永远上不去。
        hbf = context.get("headcount_by_family") or {}
        retention_plan: list[dict] = []
        recruit_total = sum(
            float(i.get("offer_salary_year") or 0) * int(i["headcount"])
            * (1 + float(cfg("recruit_overhead_ratio", 0.25)))
            for i in items if i["type"] == "recruit"
        )
        retain_cap: float | None = None
        if budget:
            # 比例不再写死 6:3:1：核心岗流失风险 / 明确扩编时按计划书 2.5 改写
            split, _ = _adaptive_split(context, risk, positions, budget)
            retain_cap = min(float(budget) * float(split.get("retain", 0.3)),
                             max(0.0, float(budget) - recruit_total))
        # 对比场景（如三档并排）可以锁定留人投入：只比招聘侧，不因为省下的钱被
        # 自动挪去加码留人，导致“降一档”反而更贵。只有显式传入才生效。
        if retain_cap is not None and context.get("retain_cap") is not None:
            retain_cap = min(retain_cap, float(context["retain_cap"]))
        strategy = {"rows": [], "order_trace": [], "sensitivity": [], "notes": [],
                    "total_cost": 0.0, "covered": 0, "cap": retain_cap,
                    "unspent": retain_cap, "roi_total": None, "params": {},
                    "reading": "风险模型未启用，未生成留人策略表"}
        if risk and hbf:
            # 留人不再按"覆盖 40% + 固定 10%"拍：交给策略引擎，
            # 每族每档算成本与期望挽回，五条硬约束、七条排序逐条判定并留痕。
            p50_yuan = {}
            for t in risk.get("tiers") or []:
                fam0 = t.get("job_family")
                q = pcts.get(fam0) or {}
                # 在岗薪酬基准取族级 P50（family_p50），取不到才退回本次查询价。
                # 用招聘职级的价当在岗价，会让"降一档招"凭空多出调薪预算。
                base_p50 = q.get("family_p50") or q.get("p50") or 0
                p50_yuan[fam0] = float(base_p50) * 10000
            strategy = policy_engine.plan(
                risk.get("tiers") or [], p50_yuan,
                float((band or {}).get("max") or 0) or None,
                retain_cap, int(context.get("employees") or 0) or None)
            train_min = float(cfg("retain_training_per_capita", [3000, 8000])[0])
            for row in strategy["rows"]:
                cover = int(row.get("cover") or 0)
                if cover > 0 and row.get("p50"):
                    # 预算块按"调薪 / 培训"两项入账，与页面标签一致；金额与策略表同源
                    if float(row.get("raise_ratio") or 0) > 0:
                        items.append({"type": "retain_adjust", "job_family": row["job_family"],
                                      "headcount": cover, "current_salary_year": row["p50"],
                                      "raise_ratio": float(row["raise_ratio"])})
                    if row.get("train"):
                        items.append({"type": "retain_nonmonetary", "job_family": row["job_family"],
                                      "headcount": cover, "per_capita": train_min})
                retention_plan.append({
                    "job_family": row["job_family"], "risk_level": row["risk_level"],
                    "headcount": row.get("headcount"), "covered": cover,
                    "cost": row.get("cost") if row.get("p50") else None,
                    "action": row.get("action") or "不动作，只登记观察",
                    "mode": row.get("mode"), "mode_key": row.get("mode_key"),
                    "dont": row.get("dont"), "raise_ratio": row.get("raise_ratio"),
                    "roi": row.get("roi"), "expected_leavers": row.get("expected_leavers"),
                    "constraints": row.get("constraints"), "note": row.get("reason") or "",
                })
            for row in strategy["rows"]:
                for d in row.get("degraded") or []:
                    r.degraded.append(d)
            for n in strategy.get("notes") or []:
                r.degraded.append(n)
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
            per_head = max((i.get("offer_salary_year") or 1) * 1.25
                           for i in items if i["type"] == "recruit")
            choices.append({"order": 3,
                            "action": f"减少招聘人数，缺口约 {round(gap / per_head, 1)} 人",
                            "effect": "预算合规，但编制目标无法达成"})

        # 步骤 5：依据检索（法条 + 项目口径一起捞，法规原文已入库 36 条）
        policy = r.call("retrieve_policy", query="试用期 劳动合同 工资支付 社保", top_k=4)

        blocks = _assemble(context, positions, plan_rows, pcts, market_hits, risk,
                           budget_res, policy, r, choices, shrink_note, band, retention_plan,
                           strategy)
        return tool_ok({
            "switches": r.cfg_switches,
            "blocks": blocks,
            "trace": r.trace,
            "degraded": r.degraded,
            "steps_used": r.step_no,
            # 风险模型的口径随结果一起返回：存档时把"预测会走多少人"记下来，
            # 30/90 天后 HR 回填实际离职人数，才能算出本地偏差
            "risk_model": (risk or {}).get("calibration") if risk else None,
        })
    except Exception as exc:  # noqa: BLE001
        return tool_err(E_PARAM_MISSING, f"推演流程异常：{exc}")


def _adaptive_split(context: dict, risk: dict | None, positions: list[dict],
                    budget: float | None) -> tuple[dict, str]:
    """预算默认 6:3:1，遇到文档里的明确约束再改写（计划书 2.5）。

    核心岗有流失风险 → 留人四成；文档写明扩编（一次补 3 人以上）→ 招聘七成。
    两条同时命中时保人优先，取招聘 5 成、留人 4 成、调薪 1 成，并在 note 里写清理由。
    参数全部来自 config.yaml 的 budget_split / budget_split_rules，不在代码里写死。
    """
    base = dict(cfg("budget_split", {}) or {})
    rules = dict(cfg("budget_split_rules", {}) or {})
    ret = float(base.get("retain", 0.3))
    adj = float(base.get("adjust", 0.1))
    retain_boost = float(rules.get("retain_boost", 0.4))
    recruit_boost = float(rules.get("recruit_boost", 0.7))

    recruit_head = sum(int(p.get("headcount") or 0) for p in (positions or []))
    hbf = context.get("headcount_by_family") or {}
    head_total = sum(int(v or 0) for v in hbf.values()) or 0
    high = [t for t in ((risk or {}).get("tiers") or []) if t.get("risk_level") == "高"]
    core_head = sum(int(t.get("headcount") or 0) for t in high)
    core_share = float(rules.get("core_headcount_share", 0.3))
    core_risk = bool(high) and head_total > 0 and (core_head / head_total) >= core_share
    # 文档直接写了流失族，也算"核心岗有流失风险"的证据
    if high and [str(x) for x in (context.get("turnover_by_family") or [])]:
        core_risk = True
    expansion = recruit_head >= int(rules.get("expansion_headcount", 3))

    if core_risk and expansion:
        return ({"recruit": round(1 - retain_boost - adj, 2), "retain": retain_boost, "adjust": adj},
                f"核心岗有流失风险且一次补 {recruit_head} 人：保人优先，招聘 "
                f"{round((1 - retain_boost - adj) * 10):.0f} 成、留人 {retain_boost * 10:.0f} 成")
    if core_risk:
        return ({"recruit": round(1 - retain_boost - adj, 2), "retain": retain_boost, "adjust": adj},
                f"核心岗有流失风险（{high[0].get('job_family')} 高风险）：留人提到 {retain_boost * 10:.0f} 成")
    if expansion:
        return ({"recruit": recruit_boost, "retain": ret, "adjust": adj},
                f"文档写明一次补 {recruit_head} 人（扩编）：招聘提到 {recruit_boost * 10:.0f} 成")
    return base, "默认 6:3:1（文档无明确约束）"


def _assemble(context, positions, plan_rows, pcts, market_hits, risk, budget_res,
              policy, runner, choices, shrink_note, band, retention_plan,
              strategy=None) -> dict:
    city = context["city"]
    emp = context.get("employees")
    total_head = sum(int(p.get("headcount") or 0) for p in positions)
    total_cost = (budget_res or {}).get("total")
    budget = context.get("budget")

    # 结论摘要：三行，十秒能看懂
    line1 = f"本次计划招 {total_head} 人（" + "、".join(
        f"{p['job_family']} {p['headcount']} 人" for p in positions) + f"），城市 {city}。"
    price_label = ("按企业带宽兜底（该城无样本）"
                   if any(r.get("market_basis") == "ref" for r in plan_rows)
                   else "按市场 P50 报价")
    if budget and budget_res:
        line2 = (f"{price_label}，总成本约 {_wan(total_cost)}，"
                 + (f"预算 {_wan(budget)} 内可执行，结余 {_wan(budget_res.get('margin'))}。"
                    if budget_res.get("compliant") else f"超出预算 {_wan(-float(budget_res.get('margin') or 0))}，需取舍。"))
    else:
        line2 = f"预算未提供，按 P50 测算参考总成本约 {_wan(total_cost)}，不可判定是否超支。"
    risks_txt = "；".join(runner.degraded[:2]) if runner.degraded else "关键字段齐全，无主要缺口。"
    line3 = f"主要风险：{risks_txt}"

    # 招聘组合
    hp = []
    for row in plan_rows:
        # 理由必须跟报价口径一致：折算格不能写成"无市场样本"，
        # 否则 B 方案明细里会出现"按 0.9 封顶折算"与"无样本"两句自相矛盾的话
        if row.get("market_basis") == "ref":
            why_txt = f"{city}无该族实测，按企业带宽上限保守定价"
        elif row.get("price_basis") == "coefficient" and row.get("p50"):
            why_txt = f"按职级系数折算，报价 {_wan(row['p50'])}"
        elif row.get("market_samples"):
            why_txt = f"市场样本 {row['market_samples'] or 0} 条，P50 {_wan(row['p50'])}"
        else:
            why_txt = "无市场样本，按企业带宽保守定价"
        hp.append({
            "job_family": row["job_family"],
            "headcount": row["headcount"],
            "level": row["level"],
            "priority": "高" if row["job_family"] in ("后端开发", "算法工程师") else "中",
            "reason": why_txt,
        })

    # 薪资建议
    sa = []
    band_check = (budget_res or {}).get("band_check") or []
    for row in plan_rows:
        p50, p25, p75 = row["p50"], row["p25"], row["p75"]
        basis = row.get("market_basis") or ("local" if p50 else "none")
        pos_in_band = None
        if p25 and p75 and basis in ("local", "thin"):
            if band.get("min") and band.get("max"):
                if band["min"] <= p50 <= band["max"]:
                    pos_in_band = "在带宽内"
                elif p50 > band["max"]:
                    pos_in_band = "高于带宽上限，需特批或调级别"
                else:
                    pos_in_band = "市场价低于带宽下限，可按带宽下限出价吸引候选人"
                if basis == "thin":
                    pos_in_band += "（样本不足，仅参考）"
            else:
                pos_in_band = "企业未提供带宽，无法判断倒挂"
        if basis == "thin":
            # thin 有两种成因，不能混成一句：系数折算 ≠ 实测样本不足
            if row.get("price_basis") == "coefficient":
                cap = row.get("cap_by_upper") or {}
                raw = row.get("p50_raw_coefficient")
                if cap and raw:
                    # 折算价被上级实测价封顶时必须写明，否则页面上 11.1 万来路不明
                    mp_txt = (f"按 {cap.get('level')} 实测 P50 {cap.get('p50'):g} 万 × "
                              f"{float(cap.get('ratio') or 0) * 100:.0f}% 封顶折算（原始折算值 {raw:g} 万）")
                else:
                    mp_txt = "按职级系数折算，P50 仅参考"
            else:
                mp_txt = "样本不足（实测），P50 仅参考"
        else:
            mp_txt = {"local": f"P50（口径 L{row['fallback_level']}）" if row["fallback_level"] else "无分位",
                      "ref": "无该族实测；锚点仅作对比，不作定价依据",
                      "none": "无分位"}[basis]
        item = {
            "job_family": row["job_family"],
            "offer_range": [p25, p75] if (p25 and basis in ("local", "thin")) else None,
            "recommend": row["offer_salary_year"],
            "market_percentile": mp_txt,
            "cap_by_upper": row.get("cap_by_upper"),
            "band_check": pos_in_band,
        }
        if basis == "ref":
            item["warning"] = (f"{city}无该族实测样本，报价取企业带宽上限折（假设值），"
                               f"不是该城市场价；补样本后再定价")
        elif basis == "thin":
            item["warning"] = ("该职级无实测样本，按族 P50 × 职级系数折算，非实测价"
                               if row.get("price_basis") == "coefficient"
                               else "样本低于 30 条门槛，报价为参考值，不宜对外承诺")
        if row["offer_salary_year"] is None:
            item["warning"] = "无可用分位且企业未提供带宽，不给报价"
        sa.append(item)

    # 留人安排：直接用带预算约束的 retention_plan，不在这里重算
    rt = retention_plan or [{"job_family": "全部", "risk_level": "未测算",
                             "action": "无可用风险数据", "covered": 0, "cost": None,
                             "note": "缺在岗人数或分位"}]

    # 预算分配
    bs, split_basis = _adaptive_split(context, risk, positions, budget)
    basis_caveat = ("该城无市场样本，报价为企业带宽兜底假设值，合规结论随假设变动"
                    if any(r.get("market_basis") == "ref" for r in plan_rows) else None)
    bd = {
        "recruit": (budget_res or {}).get("recruit_cost"),
        "retain": (budget_res or {}).get("retain_cost"),
        "adjust": (budget_res or {}).get("adjust_cost"),
        "total": total_cost,
        "budget": budget,
        "margin": (budget_res or {}).get("margin"),
        "compliant": (budget_res or {}).get("compliant"),
        "default_split": bs,
        "config_split": dict(cfg("budget_split", {}) or {}),
        "split_basis": split_basis,
        "note": "；".join(x for x in (split_basis, shrink_note, basis_caveat) if x)
        or "预算分配以实际需求测算为准，默认比例仅作上限参考",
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
        if row.get("market_basis") == "ref":
            ev.append({
                "claim": f"{city}无该族实测样本，{row['job_family']} 报价改由企业带宽兜底",
                "source_type": "市场数据（降级）",
                "loc": (f"锚点 P50 {_wan(row['p50'])} 样本 {row['market_samples'] or 0} 条，"
                        f"口径 L{row['fallback_level']}，仅作对比，不得作为该城定价依据"),
            })
            continue
        if row.get("market_basis") == "thin" and row.get("price_basis") == "coefficient":
            ev.append({
                "claim": f"{row['job_family']} {row['level']} 报价 {_wan(row['p50'])}（职级系数折算）",
                "source_type": "市场数据（系数折算）",
                "loc": (f"市场数据 {city}{row['job_family']} 族级 P50 × {row['level']} 职级系数，"
                        f"该职级无实测样本，非实测价"),
            })
            continue
        if row.get("market_basis") == "thin" and row["market_samples"]:
            ev.append({
                "claim": f"{row['job_family']} P50 报价 {_wan(row['p50'])}（样本不足，参考）",
                "source_type": "市场数据（样本不足）",
                "loc": (f"市场数据 {city}{row['job_family']} 样本 {row['market_samples']} 条，"
                        f"低于 30 条门槛，口径 L{row['fallback_level']}"),
            })
            continue
        if row["market_samples"]:
            ev.append({
                "claim": f"{row['job_family']} P50 报价 {_wan(row['p50'])}",
                "source_type": "市场数据",
                "loc": f"市场数据 {city}{row['job_family']} P50 样本 {row['market_samples']} 条，口径 L{row['fallback_level']}",
            })
    if budget and budget_res:
        ev.append({"claim": f"总成本 {_wan(total_cost)}", "source_type": "预算测算",
                   "loc": "成本四项：新招含 25% 招聘管理系数，替换成本为估算值"})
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
        cal_basis = ((risk or {}).get("calibration") or {}).get("basis")
        ev.append({"claim": f"{d['job_family']} 风险分档 {d['risk_level']}", "source_type": "风险模型",
                   "loc": (f"企业实际离职率校准，b={(risk or {}).get('calibration', {}).get('b')}"
                           if cal_basis == "company_actual" else
                           "行业基线分档（同城同规模估算），只给高/中/低排序，不给比例")})
    # 校准系数 b 的落点：不是装饰，而是把先验折算成这家企业的年度流失人数
    if risk:
        cal = risk.get("calibration") or {}
        n_exp = cal.get("expected_total_leavers")
        if n_exp is not None:
            if cal.get("basis") == "company_actual":
                lv = cal.get("r_real") if cal.get("r_real") is not None else cal.get("r_level_used")
                ev.append({
                    "claim": f"预计年流失 {n_exp} 人（企业口径 {float(lv or 0):.1%}）",
                    "source_type": "风险模型",
                    "loc": (f"岗位族先验均一化 × 企业实测率，b={cal.get('b')}；"
                            f"IBM 基准 {float(cal.get('r_base') or 0):.2%}，只调水平不改排序"),
                })
            else:
                # 行业基线：对外只留"分档"，人数写清只用于预算测算
                ev.append({
                    "claim": "风险只给分档："
                            + "、".join(f"{t['job_family']}{t['risk_level']}" for t in (risk.get("tiers") or [])),
                    "source_type": "风险模型（行业基线）",
                    "loc": ("未获企业实际离职数据，按同城同规模行业基线 "
                            f"{float(cal.get('r_level_used') or 0):.2%} 排序；"
                            f"预计 {n_exp} 人仅用于预算测算，不作承诺，置信度低"),
                })
    # 留人金额是新增结论，必须自己带出处，否则预算表里多出来的这笔钱没人认账
    for d in retention_plan:
        if not d.get("covered"):
            continue
        ev.append({
            "claim": f"{d['job_family']} 留人覆盖 {d['covered']} 人，{_wan(d.get('cost'))}",
            "source_type": "预算测算",
            "loc": (f"留人上限 = min(预算×{float(bs.get('retain', 0.3)):.0%}, 预算−招聘成本) = "
                    f"{_wan((strategy or {}).get('cap'))}（{split_basis}）；"
                    f"{d['job_family']} 覆盖 {d['covered']} 人、调薪 {(d.get('raise_ratio') or 0):.0%}、"
                    f"ROI {d.get('roi')}；风险分档 {d['risk_level']}（先验 {d.get('headcount')} 人在岗）"),
        })
    if not ev:
        ev.append({"claim": "本方案无可引用依据", "source_type": "无", "loc": "数据缺口过大，结论仅为占位"})

    # 风险与假设
    rk = {
        "assumptions": [
            ("报价以企业带宽兜底（该城无市场样本），不是该城市场价"
             if basis_caveat else "报价以市场 P50 为基准，实际发出前需按候选人情况微调"),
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
            # 企业实测才对外给比例与人数；行业基线只给分档，人数字段仅预算可用
            "basis": cal_r.get("basis", "company_actual"),
            "percent_display": bool(cal_r.get("percent_display", True)),
            "confidence": cal_r.get("confidence", "中"),
            "notice": cal_r.get("notice"),
            "expected_leavers_total": cal_r["expected_total_leavers"],
            "annual_rate": round(float(lv or 0), 4),
            "ibm_base_rate": cal_r.get("r_base"),
            "b": cal_r.get("b"),
            "by_family": [
                {"job_family": t.get("job_family"), "headcount": t.get("headcount"),
                 "expected_leavers": t.get("expected_leavers"), "risk_level": t.get("risk_level")}
                for t in (risk.get("tiers") or [])
            ],
            "note": ("流失人数是企业实测率折算的期望值，不是预测；分档排序不因 b 变化"
                     if cal_r.get("basis") == "company_actual" else
                     "未获企业实际离职数据：风险只给分档与排序，预计流失人数仅用于预算测算，不作承诺"),
        }

    ret = {
        "summary": {"lines": [line1, line2, line3], "employees": emp, "city": city},
        "hiring_plan": hp,
        "salary_advice": sa,
        "retention": rt,
        "strategy": strategy or {},
        "budget": bd,
        "execution": ex,
        "evidence": ev,
        "risks": rk,
    }
    # 决策备忘录：企业决策者要的不是八张表，是一页能签字的判断。
    # 全部由上面已经算好的数字拼装，不新增任何假设，也不调大模型——同一输入必得同一份文字。
    ret["memo"] = _memo(context, plan_rows, risk, budget_res, retention_plan,
                        policy, runner, choices, band, ev)
    # 留人名单：HR 的第一句追问是"覆盖 12 人，哪 12 个"。
    # 没有花名册就不能点名，只给"岗位+序号"的名额清单，选人标准交回 HR。
    ret["roster"] = _roster(retention_plan, context)
    # JD 与谈薪话术：报价定了，下一步是"怎么写才有人来、怎么谈才不崩"。
    # 全部用已算好的分位与带宽，不给空泛模板。
    ret["script"] = _script(context, positions, plan_rows, pcts, band)
    # 合规清单：14 条规则挂到知识库 36 条法规原文，按本次方案逐条判定
    ret["compliance"] = _compliance_block(context, positions, plan_rows, retention_plan,
                                          budget_res, band, choices)
    # 同行对标：同城同规模上市公司（年报口径），旁路调用、不占推演步数
    ret["competitor"] = _competitor(context, plan_rows, runner)
    # 归因问卷：已填则展示回填结果，未填则给 8 题
    ret["survey"] = _survey_block(context)
    # 备忘录润色（默认关闭）：只改语气不动数字；数字或段标记对不上就整份丢弃
    ret["memo"]["polish"] = _memo_polish(ret["memo"])
    return ret


def _compliance_block(context, positions, plan_rows, retention_plan,
                      budget_res, band, choices) -> dict:
    """把方案动作翻译成 facts，再交给 compliance 规则引擎。"""
    from src.agent import compliance as compliance_mod
    hire_n = sum(int(p.get("headcount") or 0) for p in (positions or []))
    offers = [float(r.get("offer_salary_year") or 0) for r in (plan_rows or [])
              if r.get("offer_salary_year")]
    levels = {str(p.get("level") or "") for p in (positions or [])}
    facts = {
        "hire_n": hire_n,
        "raise_any": any(float(r.get("raise_ratio") or 0) > 0 for r in (retention_plan or [])),
        "retain_any": any(int(r.get("covered") or 0) > 0 for r in (retention_plan or [])),
        "workload_spread": any("减少招聘人数" in str(c.get("action") or "") for c in (choices or [])),
        "band_min": float((band or {}).get("min") or 0) or None,
        "offer_min": min(offers) if offers else None,
        "senior": bool(levels & {"L3", "L4"}),
        "turnover_known": bool(context.get("turnover_rate")),
        "ocr": bool(context.get("ocr_used")),
    }
    out = compliance_mod.build(facts)
    out["facts"] = facts
    return out


def _competitor(context, plan_rows, runner) -> dict:
    """同城同规模上市公司对标（真人真数，来自年报）。

    旁路调用：不占推演步数（六步固定流程不能因为多一张表就超限），
    但在 trace 里留一条 derived 记录，页面上仍能看到工具名与入参。
    """
    city = str(context.get("city") or "")
    emp = context.get("employees")
    if not city or not emp:
        return {"available": False, "reason": "缺少城市或员工数，无法对标"}
    t0 = time.time()
    res = tools.company_benchmark(city, float(emp), 5)
    if not (res or {}).get("ok"):
        return {"available": False, "reason": (res or {}).get("error", {}).get("message") or "对标失败"}
    d = res.get("data") or {}
    heads = sum(int(p.get("headcount") or 0) for p in (context.get("positions") or []))
    rec = sum(float(p.get("headcount") or 0) * float(p.get("offer_salary_year") or 0)
              for p in (plan_rows or []))
    ours = round(rec / heads / 10000, 2) if heads else None
    comps = []
    for c in d.get("companies") or []:
        pay = c.get("avg_pay_wan")
        comps.append({
            "name": c.get("name"), "stock_code": c.get("stock_code"),
            "employees": c.get("employees"), "scale_ratio": c.get("scale_ratio"),
            "avg_pay_wan": pay, "rd_ratio": c.get("rd_ratio"), "year": c.get("year"),
            "gap_wan": round(ours - float(pay), 2) if (ours is not None and pay) else None,
        })
    pays = [float(c["avg_pay_wan"]) for c in comps if c.get("avg_pay_wan")]
    mean = round(sum(pays) / len(pays), 2) if pays else None
    lines = []
    if comps:
        lines.append(f"同城可比 {len(comps)} 家（年报口径）："
                     + "、".join(f"{c['name']} {c['employees']} 人" for c in comps))
    if ours is not None and mean is not None:
        lines.append(f"我方平均年薪 {ours} 万，对标均值 {mean} 万，差 {round(ours - mean, 2)} 万")
        lines.append("口径：对标为上市公司全员人均薪酬（含销售、职能等全部岗位），"
                     "我方为本次招聘岗位平均，两者口径不同，仅作量级参考")
    if d.get("relaxed"):
        lines.append("同城没有同规模可比对象，已放宽到全部上市公司，规模差见 scale_ratio，"
                     "不能当同规模结论用")
    runner.trace.append({
        "step": runner.step_no, "tool": "company_benchmark",
        "args": {"city": city, "employees": float(emp), "top_k": 5},
        "ok": True, "summary": f"同城对标 {len(comps)} 家", "derived": True,
        "elapsed_ms": round((time.time() - t0) * 1000, 1),
    })
    return {
        "available": True, "city": city, "ours_avg_pay_wan": ours,
        "peer_mean_avg_pay_wan": mean, "relaxed": bool(d.get("relaxed")),
        "companies": comps, "lines": lines,
        "source": "上市公司年报（companies_full.json，带 source_url）",
        "note": d.get("note"),
    }


def _survey_block(context) -> dict:
    """问卷块：已填就展示回填，未填就给题目（题目本身不含任何金额）。"""
    from src.agent import survey as survey_mod
    got = context.get("attrition_survey") or {}
    if got.get("r_real") is not None:
        top = got.get("top") or []
        advice = [f"{t.get('name')}占 {float(t.get('share') or 0):.0%}："
                  f"{survey_mod.DIM_ACTION.get(t.get('dim'), '')}" for t in top
                  if isinstance(t, dict)]
        return {"filled": True, "r_real": got.get("r_real"),
                "dimensions": got.get("dimensions") or {},
                "top": top,
                "advice": advice,
                "confidence": got.get("confidence"),
                "source": "survey",
                "note": "已用问卷回填的企业实测率替代行业基线；风险块 basis=company_actual"}
    return {"filled": False, "questions": survey_mod.SURVEY,
            "notice": survey_mod.score({})["notice"],
            "hint": "填 q1–q3 即可把风险从行业基线换成企业实测；q4–q8 决定钱往哪投"}


_NUM_RE = re.compile(r"\d[\d,]*(?:\.\d+)?%?")
_P_SYS = (
    "你是文本编辑。只改连接词、语序与语气，让文字更像人写的。硬约束："
    "①每段开头的 ⟦sN⟧ 标记必须原样保留；②不得新增、删除或改写任何数字、百分号、金额与单位；"
    "③不得改变结论、判断与建议；④不得增删段落。输出严格 JSON：{\"text\": \"全文\"}。"
)


def _digits(text: str) -> list[str]:
    return [x.replace(",", "") for x in _NUM_RE.findall(text or "")]


def _memo_polish(memo: dict) -> dict:
    """在 memo 上原地润色，返回 meta。失败一律保留模板原文，绝不出现"润色后数字变了"。"""
    meta = {"used": False, "reason": "disabled"}
    if not isinstance(memo, dict) or not memo.get("sections"):
        return {**meta, "reason": "no_memo"}
    if not bool((cfg("llm", {}) or {}).get("memo_polish")):
        return meta
    if not llm.available():
        return {**meta, "reason": "llm_unavailable"}

    secs = memo["sections"]
    body = "\n\n".join(f"⟦s{i}⟧{s.get('p') or ''}" for i, s in enumerate(secs, start=1))
    data = llm.chat_json(_P_SYS, body, use="memo_polish")
    txt = str((data or {}).get("text") or "")
    if not txt:
        why = llm.last_skip_reason()
        return {**meta, "reason": why or "empty"}

    # 按标记切段：标记必须齐全且顺序一致
    parts = re.split(r"⟦s(\d+)⟧", txt)
    got: dict[int, str] = {}
    for i in range(1, len(parts) - 1, 2):
        try:
            idx = int(parts[i])
        except ValueError:
            continue
        got[idx] = parts[i + 1].strip()
    if sorted(got) != list(range(1, len(secs) + 1)):
        return {**meta, "reason": "marker_missing"}

    before = sum(len(str(s.get("p") or "")) for s in secs)
    after = sum(len(v) for v in got.values())
    if before and abs(after - before) / before > 0.4:
        return {**meta, "reason": "length_drift", "chars_before": before, "chars_after": after}

    changed = 0
    for i, s in enumerate(secs, start=1):
        old = str(s.get("p") or "")
        new = got[i]
        # 逐段比对数字序列：只要多一个、少一个、改一位，就整份丢弃
        if _digits(old) != _digits(new):
            return {**meta, "reason": "digit_mismatch", "section": i}
        if new and new != old:
            s["p"] = new
            changed += 1
    memo["polished"] = True
    return {"used": True, "reason": "ok", "changed_sections": changed,
            "chars_before": before, "chars_after": after}


def _roster(retention_plan, context) -> dict:
    rows, groups, uncovered, total = [], [], [], 0
    avg = context.get("avg_tenure")
    for p in retention_plan or []:
        fam = p.get("job_family") or "—"
        head = int(p.get("headcount") or 0)
        cover = int(p.get("covered") or 0)
        if cover <= 0:
            if p.get("risk_level") == "低":
                continue    # 低风险按 policy 不投预算，不算"漏覆盖"，不占名单的未覆盖位
            if head > 0:
                uncovered.append({
                    "job_family": fam, "headcount": head,
                    "reason": p.get("note") or "未覆盖",
                })
            continue
        per = round(float(p.get("cost") or 0) / cover, 2) if cover else 0
        # 人均拆成调薪与培训：调薪记在 budget.adjust，培训记在 budget.retain，
        # 不拆开的话"人均 1.7 万 × 13 人"会被读成"留人花了 22 万"，与预算块的 3.9 万打架
        train = float((cfg("retain_training_per_capita", [3000, 8000]) or [3000])[0])
        # 族级动作里的"覆盖 N 人"是总量，逐人重复 11 次会读成"每人覆盖 11 人"，去掉
        act = (p.get("action") or "").replace(f"覆盖 {cover} 人", "").replace("  + ", " + ").strip()
        for i in range(1, cover + 1):
            rows.append({
                "idx": f"{fam}-{i:02d}",
                "job_family": fam,
                "risk_level": p.get("risk_level"),
                "tenure_hint": (f"族均值 {avg} 年上下浮动 1 年" if avg
                                else "文档未给平均在职，需从花名册补"),
                "action": act,
                "per_capita": per,
                "per_capita_raise": round(max(0.0, per - train), 2),
                "per_capita_train": round(train, 2),
            })
        # 同一族内 13 行除了序号完全一样，逐行铺开只是重复；给一份族级汇总，
        # 让"覆盖 13 人"一眼对得上，明细留给需要抄工号的人展开看
        groups.append({
            "job_family": fam,
            "covered": cover,
            "headcount": head,
            "risk_level": p.get("risk_level"),
            "action": act,
            "idx_from": f"{fam}-01",
            "idx_to": f"{fam}-{cover:02d}",
            "tenure_hint": (f"族均值 {avg} 年上下浮动 1 年" if avg
                            else "文档未给平均在职，需从花名册补"),
            "per_capita": per,
            "per_capita_raise": round(max(0.0, per - train), 2),
            "per_capita_train": round(train, 2),
            "subtotal": round(per * cover, 2),
        })
        total += cover
    return {
        "mode": "名额清单（脱敏）" if rows else "只到族级",
        "total_covered": total,
        "groups": groups,
        "rows": rows,
        "uncovered": uncovered,
        "basis": "按各族覆盖人数与风险档位生成名额；编号是「岗位族+序号」，不是姓名或工号",
        "how_to_use": ("把编号替换成花名册里的实际工号；具体选谁由 HR 按绩效与不可替代性排序，"
                       "系统只给名额与人均预算，不指定个人"),
        "limits": ("无真实花名册，本清单不是员工名单；在职区间为族级推断，非个人事实"
                   + ("" if avg else "（平均在职缺失，未做推断）")
                   + "；人均=调薪+培训：调薪计入预算「常规调薪」，培训计入「留人」，"
                   "与预算块里的留人金额不是同一口径，不要相加"),
    }


_JD_MUST = {
    "后端开发": ["熟悉至少一门后端语言（Java/Go/Python）", "能独立设计接口与数据表", "有线上问题排查经验"],
    "前端开发": ["熟悉 Vue/React 其一并有落地项目", "能还原设计稿并处理兼容性", "了解前端构建与性能优化"],
    "算法工程师": ["有模型训练到上线的完整经验", "熟悉 Python 与至少一个深度学习框架", "能读懂论文并复现"],
    "测试运维": ["能设计用例并维护自动化脚本", "熟悉 CI/CD 与容器化部署", "有故障定位与值班经验"],
    "数据开发": ["熟练 SQL 与数据仓库分层", "有 ETL/调度链路搭建经验", "能定位数据质量问题的根因"],
    "产品运营": ["能从数据里定位问题并给方案", "能独立写需求文档并推动落地", "有跨部门协作经验"],
}


def _script(context, positions, plan_rows, pcts, band) -> dict:
    city = str(context.get("city") or "—")
    # pcts 里的分位是"万元"，plan_rows 里的报价是"元"，两套单位不能混着传给 _wan
    w = lambda v: _wan(float(v) * 10000) if v else "—"  # noqa: E731
    jd, talk = [], []
    for p in positions:
        fam = p.get("job_family")
        lv = p.get("level") or "L2"
        row = next((r for r in plan_rows if r.get("job_family") == fam), {}) or {}
        q = pcts.get(fam) or {}
        tags = tools._skill_tags(fam) or {}
        must = _JD_MUST.get(fam) or [f"{fam} 相关项目经验", "能独立承担该族常规工作"]
        # 技能簇的 keywords 是聚类泛词（开发/技术/系统），拿去当 JD 加分项等于没写；
        # 优先用 top_skills 里的具体技术名，泛词一律过滤
        generic = {"开发", "技术", "系统", "编程", "熟悉", "经验", "能力", "项目",
                   "业务", "产品", "数据", "设计", "测试", "运维", "服务", "工作"}
        sk = [s for s in (tags.get("skills") or []) if len(str(s)) >= 2]
        kw = [k for k in (tags.get("keywords") or []) if str(k) not in generic and len(str(k)) >= 2]
        nice = (sk or kw)[:4]
        jd.append({
            "job_family": fam, "level": lv,
            "title": f"{city} · {fam}（{lv}）",
            "band": (f"{w(q.get('p25'))} ~ {w(q.get('p75'))}（P25–P75）" if q.get("p25")
                     else "未取到该族分位，带宽以企业自报为准"),
            "p50": _wan(row.get("p50")) if row.get("p50") else None,
            "samples": row.get("market_samples"),
            "must": must,
            "nice": ([f"{'、'.join(str(x) for x in nice)} 相关经验"] if nice else ["有同类业务背景"]),
            "selling": [
                f"薪资按{city}实测 P50 {_wan(row.get('p50'))} 定档（样本 {row.get('market_samples') or 0} 条，低于 30 条会注明）"
                if row.get("p50") else "薪资按企业带宽定档",
                f"编制已批，{lv} 级 {int(p.get('headcount') or 0)} 人，走完流程即可发 offer",
            ],
            "avoid": "不写「薪资面议」「能力强者可放宽」；这两句会把筛选成本转回 HR",
        })

    fam0 = (positions[0] or {}).get("job_family") if positions else "—"
    q0 = pcts.get(fam0) or {}
    r0 = next((r for r in plan_rows if r.get("job_family") == fam0), {}) or {}
    band_txt = (f"{_wan(band.get('min'))} ~ {_wan(band.get('max'))}" if isinstance(band, dict) and band.get("min")
                else None)
    talk = [
        {"scene": "初筛电话（30 秒说清）", "lines": [
            f"这个岗位在{city}，{fam0} {((positions[0] or {}).get('level') or 'L2')}，"
            f"招 {int((positions[0] or {}).get('headcount') or 1) if positions else 1} 个，编制已批。",
            f"预算区间 {w(q0.get('p25'))} ~ {w(q0.get('p75'))}，落到你身上主要看经验和当前包。" if q0.get("p25") else "预算区间以面谈为准。",
            f"流程是两轮技术加一轮 HR，最快 {cfg('time_to_hire_weeks', {}).get(LEVEL_TO_GROUP.get((positions[0] or {}).get('level') or 'L2', 'junior'), [6, 9])[0]} 周出结果。",
        ]},
        {"scene": "发 offer（先给区间再给数）", "lines": [
            f"我们的定位是{city}市场 P50（{_wan(r0.get('p50'))}），你这个级别给到 P50 偏上。" if r0.get("p50") else "我们的定位是按市场分位给。",
            # 没带宽就说没有，不能一边写"企业未提供带宽"一边判"落在带宽外"
            (f"现有同岗带宽 {band_txt}，你这个 offer 落在带宽内。" if band_txt
             else "企业没有给出现有同岗带宽，这个 offer 只能按市场分位判断，不能说「在带宽内」。"),
            "一次性说清：base、年终月数、社保公积金基数、试用期比例，不留模糊项。",
        ]},
        {"scene": "候选人要价高出上限（P75 或企业自报带宽）", "lines": [
            "先确认差距：是 base 差，还是总包差（年终/补贴）。",
            "若超上限 10% 以内：走带宽外审批，附一句「稀缺性理由 + 6 个月内不再调薪」。",
            "若超 20%：改谈职级或改谈入职时间，不硬顶；硬顶会造成同岗内部不公平。",
        ]},
        {"scene": "候选人说别家给得更高", "lines": [
            "先问清楚对方口径：是否含年终、是否含股票、是否 13/14 薪。",
            f"用我们的 P75（{w(q0.get('p75'))}）作为比较锚点，说明我们的数是不含浮动的高确定性部分。" if q0.get("p75") else "用带宽中位数作为比较锚点。",
            "给不了更多钱时给确定性：编制、汇报线、试用期比例、调薪窗口。",
        ]},
    ]
    return {
        "jd": jd,
        "talk": talk,
        "note": ("JD 的「必须」按岗位族通用能力写，具体项目要求需业务负责人补一句；"
                 "话术里的金额全部来自本次推演的分位与带宽，不是市场部的宣传口径"),
        "review": "对外发布前，JD 需删去内部预算与分位表述，只保留带宽与要求",
    }


_DOWN_LEVEL = {"L1": "L1", "L2": "L1", "L3": "L2", "L4": "L3"}


def _alt_totals(context: dict) -> dict:
    """重算「降一级」与「少招 1 人」两套备选的总成本。

    前端三方案卡是把同一份 ctx 改一处后再调一次 /api/plan 算出来的，备忘录里的
    「约省多少」必须与那两张卡同源；此前按 P25 差额估，出现过卡片写省 0 万、
    正文写省 37 万的对不上。这里用与前端完全相同的改法各跑一遍，拿不到数就不写。
    """
    if context.get("_alt_depth"):
        return {}
    pos = list(context.get("positions") or [])
    if not pos:
        return {}
    out: dict[str, float] = {}
    lower_ctx = dict(context, _alt_depth=1,
                     positions=[dict(p, level=_DOWN_LEVEL.get(p.get("level") or "L2", "L2"))
                                for p in pos])
    idx = max(range(len(pos)), key=lambda i: int(pos[i].get("headcount") or 1))
    if int(pos[idx].get("headcount") or 1) > 1:
        fewer = [dict(p, headcount=int(p.get("headcount") or 0) - (1 if i == idx else 0))
                 for i, p in enumerate(pos)]
    elif len(pos) > 1:
        fewer = [dict(p) for p in pos[:-1]]
    else:
        fewer = []
    variants = [("lower", lower_ctx)]
    if fewer:
        variants.append(("fewer", dict(context, _alt_depth=1, positions=fewer)))
    for key, ctx2 in variants:
        res = run(ctx2)
        if not res.get("ok"):
            continue
        t = (((res.get("data") or {}).get("blocks") or {}).get("budget") or {}).get("total")
        if t:
            out[key] = float(t)
    return out


def _memo(context, plan_rows, risk, budget_res, retention_plan, policy, runner,
          choices, band, evidence) -> dict:
    """把八块里的结论改写成一份可直接发给管理层的备忘录。

    Args:
        evidence: 依据链，用来在文末附索引，不做二次推断。
    Returns:
        {"title","audience","sections":[{"h","p"}], "word_count","evidence_index"}
    """
    city = str(context.get("city") or "—")
    positions = context.get("positions") or []
    budget = context.get("budget")
    emp = context.get("employees")
    total_head = sum(int(p.get("headcount") or 0) for p in positions)
    total = (budget_res or {}).get("total")
    margin = (budget_res or {}).get("margin")
    compliant = (budget_res or {}).get("compliant")
    ovh = float(cfg("recruit_overhead_ratio", 0.25))
    fams = "、".join(f"{p.get('job_family')} {p.get('headcount')} 人" for p in positions)
    level_note = "、".join(
        f"{r['job_family']}{r.get('level') or ''}" for r in plan_rows) or "无可用报价"

    # ---- 一、结论先行：一句能签字的话 ----
    if compliant is True:
        head_line = (f"结论：这 {total_head} 个人可以招，总成本 {_wan(total)}，"
                     f"预算 {_wan(budget)}内可执行，留 {_wan(margin)} 作缓冲。")
    elif compliant is False:
        head_line = (f"结论：按现预算招不完。{total_head} 人全招要 {_wan(total)}，"
                     f"超预算 {_wan(abs(float(margin or 0)))}，必须改一处——顺延、降级或减人。")
    else:
        head_line = (f"结论：预算未提供，只能给参考量级——{total_head} 人约 {_wan(total)}，"
                     f"是否可执行无法判定。补齐预算后再签字。")
    head_line += f"岗位组合是{fams}，城市{city}。"

    # 逐族报价与依据，经理看这一段就知道钱是怎么定出来的
    basis_label = {"local": "同城实测", "thin": "样本不足，参考价",
                   "ref": "无实测，带宽兜底", "none": "未定价"}
    price_lines = []
    for r in plan_rows:
        n = int(r.get("market_samples") or 0)
        tag = basis_label.get(r.get("market_basis") or "none", "口径未知")
        label = f"{r['job_family']} {(r.get('level') or '')}".strip()
        price_lines.append(f"{label} {_wan(r.get('offer_salary_year'))}"
                           f"（{tag}{f' {n} 条' if n else ''}）")
    price_txt = ("逐族报价：" + "；".join(price_lines) + "。") if price_lines else ""

    # ---- 二、现状与口径：把"这些数从哪来"讲清楚 ----
    basis_counts = {"local": 0, "thin": 0, "ref": 0, "none": 0}
    for r in plan_rows:
        basis_counts[r.get("market_basis") or "none"] += 1
    basis_txt = []
    if basis_counts["local"]:
        basis_txt.append(f"{basis_counts['local']} 个族为同城实测分位（可直接定价）")
    if basis_counts["thin"]:
        basis_txt.append(f"{basis_counts['thin']} 个族样本不足或按职级系数折算（只作参考）")
    if basis_counts["ref"]:
        basis_txt.append(f"{basis_counts['ref']} 个族该城无实测样本，改用企业带宽兜底（属假设值）")
    if basis_counts["none"]:
        basis_txt.append(f"{basis_counts['none']} 个族连兜底价都没有，未计入成本")
    caliber = "；".join(basis_txt) or "本次无可用市场分位"
    ctx_txt = (f"公司约 {emp} 人" if emp else "公司规模未提供")
    if budget:
        ctx_txt += f"，本季度可用预算 {_wan(budget)}"
    else:
        ctx_txt += "，本季度预算未提供"
    hbf = context.get("headcount_by_family") or {}
    if hbf:
        top = sorted(hbf.items(), key=lambda kv: -int(kv[1] or 0))[:3]
        ctx_txt += "；在岗分布以" + "、".join(f"{k} {v} 人" for k, v in top) + "为主"
    else:
        ctx_txt += "；未提供分族在岗人数，留人敞口算不出来"

    # ---- 三、三套打法与取舍：决策者真正要比的是选项 ----
    base_total = float(total or 0)
    alts = _alt_totals(context) if base_total else {}
    alt_b = base_total - alts["lower"] if "lower" in alts else None
    alt_c = base_total - alts["fewer"] if "fewer" in alts else None

    play = []
    if compliant is False and alt_b:
        play.append(f"顺延：把这批编制拆到两个季度，当期只补关键人，现金压力立刻下来，"
                    f"代价是业务缺口多在 3 个月左右。")
    if alt_b is not None:
        if alt_b > 0:
            play.append(f"降级：同批岗位整体降一级，全组约省 {_wan(alt_b)}，"
                        f"但产出能力与上手速度同步下降，需要有人带。")
        else:
            play.append("降级：该城只发布了族级价、没分职级，同批岗位降一级后报价不变，"
                        "这条路省不到钱。")
    if alt_c is not None:
        if alt_c > 0:
            play.append(f"减人：少招 1 人，约省 {_wan(alt_c)}，编制目标达不成，属最后手段。")
        else:
            play.append("减人：少招 1 人省不下钱（留人要覆盖的在岗人数占比反而升高），不建议走。")
    trade_txt = (("取舍顺序：先顺延（只影响时间），再降级（影响能力），最后减人（直接影响目标）。")
                 if play else "本次预算与编制不冲突，无需取舍。")

    # ---- 四、钱怎么分 ----
    bd = budget_res or {}
    money = [f"新招 {_wan(bd.get('recruit_cost'))}（含 {ovh:.0%} 招聘管理系数，"
             f"覆盖发布、面试、背调与入职管理）"]
    if bd.get("retain_cost"):
        money.append(f"留人 {_wan(bd.get('retain_cost'))}（调薪 + 培训，覆盖高风险族关键人）")
    if bd.get("adjust_cost"):
        money.append(f"常规调薪 {_wan(bd.get('adjust_cost'))}")
    if budget:
        money.append(f"结余 {_wan(bd.get('margin'))}")
    money_txt = "；".join(money) + "。"
    if (bd.get("replace_proxy") or 0):
        money_txt += (f"另需说明：招错一个人的替换成本按 {float(cfg('replace_cost_ratio', 0.25)):.0%} 折算，"
                      f"约 {_wan(bd.get('replace_proxy'))}，为估算值，不进预算表。")

    # ---- 五、风险与兜底 ----
    risk_points = []
    for d in (runner.degraded or [])[:3]:
        risk_points.append(d)
    cal = (risk or {}).get("calibration") or {}
    if cal.get("expected_total_leavers") is not None:
        if cal.get("basis") == "company_actual":
            risk_points.append(
                f"按企业实测流失率折算，全年预计流失 {cal.get('expected_total_leavers')} 人，"
                f"这是期望值不是预测，只用于排干预优先级")
        else:
            # 行业基线：对外只讲分档，不谈人数与比例（计划书红线）
            tiers_txt = "、".join(
                f"{t['job_family']}{t['risk_level']}" for t in ((risk or {}).get("tiers") or []))
            risk_points.append(
                f"未获企业实际离职数据，风险只按行业基线分档排序（{tiers_txt}），不给比例，置信度低")
            risk_points.append("预计流失人数只用于预算测算，不作承诺；补填近 12 个月离职人数后自动改口径")
        # 不干预的代价：把流失人数折成钱，管理层才看得懂"为什么现在就要动"。
        # 只在企业实测口径下给，行业基线不拿推算人数去吓人（计划书：不给任何比例数字）
        if total_head and cal.get("basis") == "company_actual":
            avg = sum(float(r.get("offer_salary_year") or 0) * int(r.get("headcount") or 0)
                      for r in plan_rows) / total_head
            if avg:
                loss = (float(cal["expected_total_leavers"]) * avg
                        * float(cfg("replace_cost_ratio", 0.25)))
                risk_points.append(
                    f"若不干预，按人均 {_wan(avg)} 与 {float(cfg('replace_cost_ratio', 0.25)):.0%} "
                    f"替换成本折算，潜在损失约 {_wan(loss)}，高于本次留人预算")
    capped = [x for x in (retention_plan or []) if x.get("covered") == 0 and x.get("cost") is not None]
    if capped:
        risk_points.append("有族留人预算不足，关键人只能覆盖一部分，缺口已在留人表登记")
    if not risk_points:
        risk_points.append("关键字段齐全，未触发降级；仍需在发 offer 前复核候选人实际情况")
    risk_txt = "；".join(f"{i+1}. {p}" for i, p in enumerate(risk_points[:5])) + "。"

    # ---- 六、30/60/90 天 ----
    weeks = cfg("time_to_hire_weeks", {}) or {}
    plan_days = []
    plan_days.append("0–14 天：确认预算额度与职级口径，发布职位；同步启动高风险族留谈，"
                     "名单由部门负责人给，HR 只做记录不做承诺")
    mid = weeks.get("mid", [6, 9])
    plan_days.append(f"15–{int(mid[1])*7} 天：面试与报价，报价不得越过带宽上限；"
                     f"超出上限的候选人走特批，不在现场加价")
    plan_days.append(f"{int(mid[1])*7}–90 天：发 offer 并跟进入职，第 30 天复盘一次"
                     f"到岗率与预算执行率；偏差超过 10% 需按新参数重算")
    plan_txt = "；".join(plan_days) + "。"

    # ---- 七、要拍板的三件事 ----
    asks = []
    if compliant is False:
        asks.append("预算是否可以追加，或接受编制顺延到下一季度")
    if basis_counts["thin"] or basis_counts["ref"]:
        asks.append("样本不足的族，是否接受按参考价先招，还是等样本补齐再定价")
    if (retention_plan or []) and any(x.get("covered") for x in retention_plan or []):
        asks.append("留人预算优先保哪几个族，名单需业务负责人确认")
    if not asks:
        asks.append("确认报价上限与发 offer 的审批人，避免临场加价")
    ask_txt = "；".join(f"（{i+1}）{a}" for i, a in enumerate(asks[:3])) + "。"

    sections = [
        {"h": "一、结论先行", "p": head_line},
        {"h": "二、现状与数据口径", "p": ctx_txt + "。报价口径：" + caliber + "。"},
        {"h": "三、分岗位族报价", "p": price_txt or "本次无可定价岗位。"},
        {"h": "四、备选方案与取舍", "p": trade_txt + (" " + " ".join(play) if play else "")},
        {"h": "五、成本构成", "p": money_txt},
        {"h": "六、风险与应对", "p": risk_txt},
        {"h": "七、落地节奏（30 / 60 / 90 天）", "p": plan_txt},
        {"h": "八、待决事项", "p": ask_txt},
        {"h": "九、适用范围", "p": "本备忘录只覆盖本次编制、本季度预算内的报价与留人安排；"
                                    "不含长期薪酬结构调整、股权激励与组织架构重设。"
                                    "涉及裁员、跨城搬迁等动作，须另做合规评估，不在本方案结论内。"},
    ]
    body = "".join(s["p"] for s in sections)
    return {
        "title": f"{city} · {total_head} 人招聘与留存决策备忘录",
        "audience": "面向：HR 负责人 / 用人部门负责人 / 财务 BP",
        "sections": sections,
        "word_count": len(body),
        "plan_levels": level_note,
        "evidence_index": [
            {"n": i + 1, "claim": e.get("claim"), "loc": e.get("loc"),
             "source_type": e.get("source_type")}
            for i, e in enumerate(evidence or [])
        ][:12],
        "note": "本文由方案测算结果按固定模板装配，数字与依据链一一对应；调整任一输入后需重跑，不手工改数。",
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
        # 关工具时这三块也必须存在：导出按固定 9 节拼装，缺键会掉节
        "memo": {"title": "决策备忘录（未生成）", "audience": "", "sections": [],
                 "word_count": 0, "evidence_index": [], "note": reason},
        "roster": {"mode": "只到族级", "total_covered": 0, "rows": [], "uncovered": [],
                   "basis": reason, "how_to_use": "", "limits": "工具调用关闭，未生成名额"},
        "script": {"jd": [], "talk": [], "note": reason, "review": ""},
    }
