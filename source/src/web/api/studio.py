"""对话式推演（Studio）：一句话起手、边问边改、三档方案同屏。

与 /workbench 的区别只在交互，不在算法：
- 推演仍走 orchestrator.run，A/B/C 三档仍是三份真实 context 各跑一遍，
  差额来自重算结果，不是估算；
- 这里补的是"人话层"：每档给一句结论、给几个能被 HR 追问的点、
  把 skill 的检查结果摊开给用户看。

接口：
  POST /api/studio/parse  一句话 → context 草稿 + 下一个该问什么
  POST /api/studio/plan   context → A/B/C 三档方案（含结论句、检查项）
  POST /api/studio/chat   对话一轮 → 回复 + 新 context（必要时带新方案）
  GET  /api/studio/samples 演示案例
"""
from __future__ import annotations

import json
import re
from functools import lru_cache

from flask import Blueprint, request

from src.agent import llm, orchestrator, tools
from src.agent.extract import _city_names, intake
from src.common.errors import E_PARAM_MISSING, E_SAMPLE_INSUFFICIENT
from src.common.log import get_logger
from src.common.response import api_err, api_ok, unwrap_tool

bp = Blueprint("studio", __name__, url_prefix="/api/studio")
LOG = get_logger("studio")

# 降一档：与前端 workbench 的 DOWN_LV 一致。L1 不再降（应届以下没有可比职级）
DOWN_LV = {"L1": "L1", "L2": "L1", "L3": "L2", "L4": "L3"}

DECISIVE = ("city", "positions")
ASK_ORDER = ("city", "positions", "budget", "employees")

SAMPLES = [
    {
        "id": "s1", "name": "福州 · 后端 3 人 · 90 万",
        "text": "福州，118 人的公司，想招 3 个后端开发，中级，本季度预算 90 万",
        # 与 S1 文档抽取结果同源：五族在岗 76 人、近 12 个月离职 5 人、平均在职 2.8 年
        "context": {"employees": 118, "city": "福州", "budget": 900000,
                    "positions": [{"job_family": "后端开发", "headcount": 3, "level": "L2"}],
                    "headcount_by_family": {"后端开发": 34, "前端开发": 18, "测试运维": 12,
                                            "数据开发": 8, "算法工程师": 4},
                    "turnover_by_family": ["后端开发", "测试运维", "数据开发"],
                    "turnover_count": 5, "avg_tenure": 2.8},
        "why": "最常见的中小企业场景：预算不算紧，但要防老员工被挖",
    },
    {
        "id": "s10", "name": "北京 · 后端 2 人 · 130 万",
        "text": "北京，140 人的公司，招 2 个高级后端，预算 130 万",
        "context": {"employees": 140, "city": "北京", "budget": 1300000,
                    "positions": [{"job_family": "后端开发", "headcount": 2, "level": "L3"}],
                    "headcount_by_family": {"产品运营": 16, "前端开发": 10, "后端开发": 46,
                                            "测试运维": 14},
                    "turnover_by_family": ["后端开发", "前端开发", "测试运维", "产品运营"],
                    "turnover_count": 9, "avg_tenure": 3.0,
                    "salary_band": {"min": 220000, "max": 320000}},
        "why": "三档差距最大：降档招省得多，但产出当量掉得也明显",
    },
]


def _body() -> dict:
    return request.get_json(silent=True) or {}


def _norm_ctx(raw: dict) -> dict:
    """只保留推演认得的字段，避免前端把 UI 状态混进 context。"""
    ctx = {}
    if not isinstance(raw, dict):
        return ctx
    if raw.get("city"):
        ctx["city"] = str(raw["city"]).strip()
    try:
        if raw.get("employees"):
            ctx["employees"] = int(float(raw["employees"]))
    except (TypeError, ValueError):
        pass
    try:
        if raw.get("budget"):
            ctx["budget"] = float(raw["budget"])
    except (TypeError, ValueError):
        pass
    pos = []
    for p in raw.get("positions") or []:
        if not isinstance(p, dict) or not p.get("job_family"):
            continue
        try:
            hc = int(float(p.get("headcount") or 0))
        except (TypeError, ValueError):
            hc = 0
        if hc <= 0:
            continue
        pos.append({"job_family": str(p["job_family"]).strip(), "headcount": hc,
                    "level": str(p.get("level") or "L2").upper()})
    if pos:
        ctx["positions"] = pos
    for k in ("turnover_rate", "turnover_count", "turnover_by_family", "headcount_by_family",
              "salary_band", "company", "avg_tenure", "industry"):
        if raw.get(k) not in (None, "", [], {}):
            ctx[k] = raw[k]
    return ctx


def _merge(base: dict, patch: dict) -> dict:
    out = dict(base or {})
    for k, v in (patch or {}).items():
        if v in (None, "", [], {}):
            continue
        out[k] = v
    return out


def _missing(ctx: dict) -> list[str]:
    miss = [k for k in DECISIVE if not ctx.get(k)]
    if not ctx.get("budget"):
        miss.append("budget")
    if not ctx.get("employees"):
        miss.append("employees")
    return miss


QUESTION = {
    "city": "先告诉我城市——按哪个城市的行情算？（比如福州）",
    "positions": "要招什么岗位、各几个人？比如“后端 3 个人”。",
    "budget": "这批人打算花多少钱？给个总包就行，比如“90 万”。",
    "employees": "公司现在多少人？这决定流失风险和留人预算的盘子。",
}

QUICK = {
    "city": ["福州", "北京", "深圳"],
    "positions": ["后端 3 个人", "后端 2 个 + 前端 1 个"],
    "budget": ["90 万", "70 万", "先不设预算"],
    "employees": ["120 人左右", "300 人左右"],
}


def _next_question(ctx: dict) -> dict:
    miss = _missing(ctx)
    if not miss:
        return {"key": None, "text": "", "quick": []}
    # 城市与岗位是硬门槛，先问；预算、人数能按默认口径先算
    for k in ASK_ORDER:
        if k in miss:
            return {"key": k, "text": QUESTION[k], "quick": QUICK.get(k, [])}
    return {"key": None, "text": "", "quick": []}


@lru_cache(maxsize=512)
def _p50(fam: str, city: str, level: str | None) -> float | None:
    """取某族某级 P50（万元），用于算“降档后产出当量”。取不到返回 None。"""
    try:
        res = tools.salary_percentile(fam, city, level)
    except Exception:
        return None
    ok, data, _ = unwrap_tool(res)
    if not ok or not isinstance(data, dict):
        return None
    try:
        return float(data.get("p50"))
    except (TypeError, ValueError):
        return None


def _equivalence(ctx: dict, new_ctx: dict) -> float | None:
    """降档后的产出当量：按两档 P50 之比折算，人数不变。"""
    old = ctx.get("positions") or []
    new = new_ctx.get("positions") or []
    if not old or len(old) != len(new):
        return None
    num = den = 0.0
    for a, b in zip(old, new):
        pa = _p50(a["job_family"], ctx.get("city") or "", a.get("level"))
        pb = _p50(b["job_family"], ctx.get("city") or "", b.get("level"))
        if not pa or not pb:
            return None
        num += float(b["headcount"]) * pb
        den += float(a["headcount"]) * pa
    return round(num / den, 3) if den else None


def _clean_ctx(ctx: dict) -> dict:
    """拦一类常见误读：把“前端 3 人”的 3 当成公司总人数。

    公司人数只用来估流失盘子，必须大于本次招聘总人数；扣不出来就当没给，
    让 assumptions 里写明“留人按 0 计”，也不要拿 3 个人当 118 人的公司在算。
    """
    pos = ctx.get("positions") or []
    total = sum(int(p.get("headcount") or 0) for p in pos)
    emp = ctx.get("employees")
    if emp and total and int(emp) <= total:
        ctx = {**ctx, "employees": None}
    return ctx


def _variants(ctx: dict) -> list[dict]:
    """三份真实 context：原计划、降一档、少招 1 人。"""
    pos = [dict(p) for p in (ctx.get("positions") or [])]
    out = [{"key": "A", "title": "按原计划招", "ctx": ctx,
            "why": "招满编制、要求不降，按市场 P50 报价。"}]

    lower = dict(ctx)
    lower["positions"] = [{**p, "level": DOWN_LV.get(p.get("level") or "L2", "L2")} for p in pos]
    changed = any(a.get("level") != b.get("level") for a, b in zip(pos, lower["positions"]))
    if changed:
        out.append({"key": "B", "title": "降一档招", "ctx": lower,
                    "why": "人数不变，岗位要求降一级，报价随之下调。"})

    if pos:
        idx = max(range(len(pos)), key=lambda i: pos[i].get("headcount") or 1)
        reduced = [dict(p) for p in pos]
        note = ""
        if reduced[idx]["headcount"] > 1:
            reduced[idx]["headcount"] -= 1
        elif len(reduced) > 1:
            note = f"取消「{reduced[-1]['job_family']}」：该族只招 1 人，减 1 人等于本季不招这一族。"
            reduced = reduced[:-1]
        else:
            reduced = []
            note = f"只有「{pos[0]['job_family']}」1 人，减 1 人即本季不招，没有可比方案。"
        if reduced:
            c = dict(ctx)
            c["positions"] = reduced
            out.append({"key": "C", "title": "少招 1 人", "ctx": c,
                        "why": note or "少招 1 人，缺口留到下季度。"})
    return out


def _wan(v) -> float:
    try:
        return round(float(v) / 10000, 1)
    except (TypeError, ValueError):
        return 0.0


def _headline(key: str, ctx: dict, blocks: dict, base_total: float, base_n: int,
              eq: float | None) -> str:
    b = blocks.get("budget") or {}
    total, budget, margin = _wan(b.get("total")), _wan(b.get("budget")), _wan(b.get("margin"))
    n = sum(int(p.get("headcount") or 0) for p in (ctx.get("positions") or []))
    if key == "A":
        if not ctx.get("budget"):
            return f"招 {n} 个人，总共花 {total} 万（没给预算，先按这个数报给你）。"
        tail = f"预算还剩 {margin} 万" if margin >= 0 else f"超预算 {abs(margin)} 万"
        return f"招 {n} 个人，总共花 {total} 万，{tail}。"
    delta = round(base_total - total, 1)
    if key == "B":
        eq_txt = (f"产出相当于 {round(n * eq, 1)} 个人（比原计划少 {round(n - n * eq, 1)} 个）"
                  if eq else "产出会比原计划低")
        return f"还是招 {n} 个人，总共花 {total} 万，比原计划省 {delta} 万；但{eq_txt}。"
    gap = max(0, base_n - n)
    return (f"只招 {n} 个人，总共花 {total} 万，比原计划省 {delta} 万；"
            f"代价是本季编制差 {gap} 个人，目标要么延后、要么让现有的人扛。")


def _unit_rows(blocks: dict, ctx: dict) -> tuple[list[dict], float]:
    """把招聘总额拆到每个岗位：现金报价 × 雇主成本系数 = 全成本单价。

    系数不写死，用「招聘总额 ÷ 现金报价合计」反推，数据口径改了也不会错。
    """
    adv = {x.get("job_family"): x for x in (blocks.get("salary_advice") or [])}
    recruit = float((blocks.get("budget") or {}).get("recruit") or 0)
    rows, cash = [], 0.0
    for p in (ctx.get("positions") or []):
        fam, n = p.get("job_family"), int(p.get("headcount") or 0)
        rec = float((adv.get(fam) or {}).get("recommend") or 0)
        cash += rec * n
        rows.append({"fam": fam, "level": p.get("level") or "L2", "n": n, "cash": rec})
    ratio = (recruit / cash) if cash else 1.0
    for r in rows:
        r["all_in"] = r["cash"] * ratio
        r["sub"] = r["all_in"] * r["n"]
    return rows, ratio


def _lines(blocks: dict, ctx: dict) -> list[str]:
    """卡片下面的三行：钱花在哪、人招到几个、要防什么。"""
    b = blocks.get("budget") or {}
    ro = blocks.get("roster") or {}
    rm_ = blocks.get("risks") or {}
    out = [
        f"招聘 {_wan(b.get('recruit'))} 万 · 留人调薪 {_wan(b.get('adjust'))} 万 · "
        f"留人培训 {_wan(b.get('retain'))} 万",
    ]
    if len(ctx.get("positions") or []) > 1:
        rows, _ = _unit_rows(blocks, ctx)
        if rows and all(r["sub"] for r in rows):
            out.append("按人拆：" + " · ".join(
                f"{r['fam']} {r['n']} 人 {r['sub'] / 10000:.1f} 万（{r['all_in'] / 10000:.1f} 万/人）"
                for r in rows))
    out.append(
        f"留人覆盖 {ro.get('total_covered') or 0} 人；按行业基线，不打这一手预计走 "
        f"{(rm_.get('exposure') or {}).get('expected_leavers_total') or '—'} 人")
    gaps = (rm_.get("gaps") or [])[:1]
    if gaps:
        out.append(f"注意：{gaps[0]}")
    return out


def _apply_and_reply(ctx: dict, patch: dict, prefix: str = "改好了。"):
    """条件改完统一从这里出话，别每个分支各写一份。"""
    first = not (ctx.get("city") and ctx.get("positions"))
    new_ctx = _clean_ctx(_merge(ctx, patch))
    pos_note = "现在招 " + _pos_line(new_ctx) + "。" if (new_ctx.get("positions") and not first) else ""
    miss = [k for k in DECISIVE if not new_ctx.get(k)]
    if miss:
        q = _next_question(new_ctx)
        return api_ok({"intent": "slot", "reply": "记下了。" + q["text"], "context": new_ctx,
                       "missing": _missing(new_ctx), "question": q, "quick": q["quick"]}, "继续补")
    res = build_plans(new_ctx)
    if not res.get("ok"):
        return api_ok({"intent": "plan", "reply": f"这版算不出来：{res.get('message')}",
                       "context": new_ctx, "quick": ["改回上一版条件"]}, "推演失败")
    a = res["variants"][0]
    bonus = ""
    if "budget" in patch and ctx.get("city") and ctx.get("positions"):
        try:
            prev = build_plans(ctx)
            pv = (prev.get("variants") or [{}])[0]
            pb = (pv.get("blocks") or {}).get("budget") or {}
            nb = (a.get("blocks") or {}).get("budget") or {}
            po = float(pb.get("adjust") or 0) + float(pb.get("retain") or 0)
            no = float(nb.get("adjust") or 0) + float(nb.get("retain") or 0)
            if abs(po - no) >= 5000:
                bonus = (f"\n招聘人数没动，先压留人：留人支出 {po / 10000:.1f} 万 → {no / 10000:.1f} 万，"
                         f"覆盖 {pv.get('roster') or 0} 人 → {a.get('roster') or 0} 人。")
        except Exception:  # noqa: BLE001
            bonus = ""
    return api_ok({"intent": "plan",
                   "reply": prefix + a["headline"] + bonus + (("\n" + pos_note) if pos_note and not first else ""),
                   "context": new_ctx,
                   "plans": {"variants": res["variants"], "checks": res["checks"],
                             "errors": res.get("errors") or []},
                   "quick": ["B 为什么便宜？", "18 万哪来的？", "这版有什么风险？"]}, "已重算")


def _checks(blocks: dict, ctx: dict) -> list[dict]:
    """把 skill 的检查结果翻译成用户能看懂的四条。"""
    out = []
    b = blocks.get("budget") or {}
    sa = blocks.get("salary_advice") or []
    ret = blocks.get("retention") or []
    comp = blocks.get("compliance") or {}
    comp_items = comp.get("items") or []
    cmp_ = blocks.get("competitor") or {}
    exp = (blocks.get("risks") or {}).get("exposure") or {}

    if sa:
        first = sa[0]
        fam = first.get("job_family") or ""
        lvl = first.get("level") or "L2"
        rng = first.get("offer_range") or []
        p25 = rng[0] / 10000 if len(rng) == 2 else None
        p75 = rng[1] / 10000 if len(rng) == 2 else None
        rec = first.get("recommend")
        # 现金报价和含社保的全成本是两个数，不标清楚就会被当成前后矛盾
        ratio, per = 1.0, {}
        try:
            rows, ratio = _unit_rows(blocks, ctx)
            per = {r["fam"]: r for r in rows}
        except Exception:  # noqa: BLE001
            pass
        all_in = (per.get(fam) or {}).get("all_in")
        cash_txt = f"建议报价 {_wan(rec)} 万" if rec else ""
        if cash_txt and all_in:
            cash_txt = f"{cash_txt}（现金）／{all_in / 10000:.1f} 万（含社保公积金，系数 {ratio:.2f}）"
        if p25 and p75:
            result = (f"该族实测区间 P25 {p25:.1f} 万 / P75 {p75:.1f} 万；" + cash_txt)
        else:
            result = f"该城该族无实测分位，按职级折算；{cash_txt or '无报价'}"
        extra = ""
        if len(sa) > 1:
            bits = []
            for x in sa[1:3]:
                f2 = x.get("job_family") or ""
                c2 = float(x.get("recommend") or 0) / 10000
                a2 = (per.get(f2) or {}).get("all_in")
                bits.append(f"{f2} {c2:.1f} 万" + (f"（现金）／{a2 / 10000:.1f} 万（含社保）" if a2 else ""))
            extra = "；另 " + "、".join(bits)
        out.append({
            "skill": "薪酬对标", "source": "skills/retention-strategy · salary_percentile",
            "trigger": f"查了 {ctx.get('city')} · {fam} · {lvl} 的当期分位",
            "result": result + extra,
            "status": "warn" if first.get("warning") else "ok",
            "detail": [x for x in [first.get("warning"), first.get("market_percentile"),
                                   first.get("band_check")] if x],
        })

    if ret:
        covered = sum(int(r.get("covered") or 0) for r in ret)
        cost = sum(float(r.get("cost") or 0) for r in ret)
        high = [r.get("job_family") for r in ret if r.get("risk_level") == "高"]
        raise_part = float(b.get("adjust") or 0)
        train_part = float(b.get("retain") or 0)
        split = (f"（调薪 {_wan(raise_part)} + 培训 {_wan(train_part)} 万）"
                 if raise_part or train_part else "")
        rate = round(float(exp.get("annual_rate") or 0) * 100, 2)
        out.append({
            "skill": "留人策略", "source": "skills/retention-strategy",
            "trigger": (f"按行业基线 {rate}% 的流失率判断风险档" if rate
                        else "缺在岗人数/近 12 月离职数据，风险档没算"),
            "result": (f"{'、'.join(high)} 列为高风险" if high else "没有岗位族落到高风险") +
                      f"；覆盖 {covered} 人，留人支出 {_wan(cost)} 万{split}",
            "status": "ok" if covered else "warn",
            "detail": [r.get("note") for r in ret if r.get("note")][:3],
        })

    if comp_items:
        todo = [i for i in comp_items if i.get("status") == "todo"]
        out.append({
            "skill": "合规检查", "source": "知识库 · 劳动合同法",
            "trigger": f"对这套方案跑了 {len(comp_items)} 项合规检查",
            "result": (f"{len(todo)} 项要按规办理：" + "、".join(i.get("name") for i in todo[:3])
                       if todo else f"{len(comp_items)} 项均无阻断"),
            "status": "warn" if todo else "ok",
            "detail": [f"{i.get('name')}：{i.get('detail')}" for i in (todo or comp_items)[:3]],
        })

    if cmp_.get("available"):
        out.append({
            "skill": "同行对标", "source": "上市公司年报口径",
            "trigger": f"找 {ctx.get('city')} 同城可比公司做量级参照",
            "result": f"我方人均 {cmp_.get('ours_avg_pay_wan')} 万，对标均值 {cmp_.get('peer_mean_avg_pay_wan')} 万",
            "status": "ok",
            "detail": (cmp_.get("lines") or [])[:3],
        })

    out.append({
        "skill": "预算约束", "source": "config: budget_split",
        "trigger": "把总成本卡在预算内，并算清结余",
        "result": f"总成本 {_wan(b.get('total'))} 万 / 预算 {_wan(b.get('budget'))} 万，结余 {_wan(b.get('margin'))} 万",
        "status": "ok" if b.get("compliant") is not False else "warn",
        "detail": [b.get("split_basis") or b.get("note") or ""],
    })
    return out


def _pack(variant: dict, plan: dict, ctx: dict, base_total: float, base_n: int) -> dict:
    blocks = plan.get("blocks") or {}
    total = _wan((blocks.get("budget") or {}).get("total"))
    eq = None
    if variant["key"] == "B":
        eq = _equivalence(ctx, variant["ctx"])
    return {
        "key": variant["key"], "title": variant["title"], "why": variant["why"],
        "context": variant["ctx"],
        "headline": _headline(variant["key"], variant["ctx"], blocks, base_total, base_n, eq),
        "total": total,
        "delta": round(base_total - total, 1),
        "headcount": sum(int(p.get("headcount") or 0) for p in (variant["ctx"].get("positions") or [])),
        "budget": _wan((blocks.get("budget") or {}).get("budget")),
        "margin": _wan((blocks.get("budget") or {}).get("margin")),
        "roster": (blocks.get("roster") or {}).get("total_covered") or 0,
        "leavers": (((blocks.get("risks") or {}).get("exposure") or {}).get("expected_leavers_total")),
        "equivalent": eq,
        "lines": _lines(blocks, variant["ctx"]),
        "blocks": blocks,
        "degraded": plan.get("degraded") or [],
        "risk_model": plan.get("risk_model") or {},
        "switches": plan.get("switches") or {},
        "trace_len": len(plan.get("trace") or []),
    }


def _mark_flat_b(packed: list[dict], ctx: dict) -> None:
    """降一档却没降价时，把 B 档说成实话。

    广州这类城市只有族级分位、没有 L2 实测，降级后仍按同一口径折算，
    B 和 A 会一模一样。这时不能写“省 0.0 万”，要写明“本地拿不到价差”。
    """
    by = {v["key"]: v for v in packed}
    a, b = by.get("A"), by.get("B")
    if not a or not b:
        return
    if abs((a.get("total") or 0) - (b.get("total") or 0)) >= 0.05:
        return
    city = ctx.get("city") or "本地"
    lack = []
    for p in ctx.get("positions") or []:
        fam = p.get("job_family") or ""
        hi = _p50(fam, city, p.get("level") or "L2")
        lo = _p50(fam, city, DOWN_LV.get(p.get("level") or "L2", "L2"))
        if not hi or not lo or abs(hi - lo) <= max(0.05, 0.005 * hi):
            lack.append(fam)
    b["flat"] = True
    b["flat_families"] = lack
    b["title"] = "降一档（本地无价差）"
    b["why"] = "人数不变，岗位要求降一级；本地没有该职级实测分位，报价降不下来。"
    who = "、".join(lack) if lack else "这几个岗位"
    b["headline"] = (f"降一档在{city}拿不到价差：{who}都没有该职级的实测分位，"
                     f"降级后仍按同一口径折算，还是 {b.get('total')} 万。想省钱只能看 C 档。")


def _mark_dominated(packed: list[dict]) -> None:
    """B 比 C 又便宜、当量又不差时，C 就是被支配的选项，别让用户自己算。"""
    by = {v["key"]: v for v in packed}
    b, c = by.get("B"), by.get("C")
    if not b or not c:
        return
    b_eq = (b.get("headcount") or 0) * (b.get("equivalent") or 0)
    if (b.get("total") or 0) < (c.get("total") or 0) - 0.05 and b_eq >= (c.get("headcount") or 0):
        c["dominated"] = True
        c["dominated_by"] = round(c["total"] - b["total"], 1)
        c["headline"] = (str(c.get("headline") or "").replace("比原计划省", "比 A 省", 1)
                         + f" 但比 B 档贵 {c['dominated_by']} 万、当量还更少，这版不用考虑。")


def build_plans(ctx: dict) -> dict:
    """跑三档方案。任一份失败不影响其余，失败的那档在结果里标出来。"""
    variants = _variants(ctx)
    plans, errors = [], []
    retain_lock = None
    for v in variants:
        vctx = dict(v["ctx"])
        if retain_lock is not None:
            vctx["retain_cap"] = retain_lock
        res = orchestrator.run(vctx)
        ok, data, code = unwrap_tool(res)
        if not ok:
            msg = (res.get("error") or {}).get("message") if isinstance(res, dict) else ""
            errors.append({"key": v["key"], "message": msg or "推演失败"})
            continue
        plans.append((v, data))
        if v["key"] == "A":
            b0 = (data.get("blocks") or {}).get("budget") or {}
            retain_lock = float(b0.get("adjust") or 0) + float(b0.get("retain") or 0)

    if not plans:
        return {"ok": False, "errors": errors, "code": E_PARAM_MISSING,
                "message": errors[0]["message"] if errors else "推演失败"}

    base_total = _wan(((plans[0][1].get("blocks") or {}).get("budget") or {}).get("total"))
    base_n = sum(int(p.get("headcount") or 0) for p in (ctx.get("positions") or []))
    packed = [_pack(v, d, ctx, base_total, base_n) for v, d in plans]
    order = {"A": 0, "B": 1, "C": 2}
    packed.sort(key=lambda x: order.get(x["key"], 9))
    _mark_flat_b(packed, ctx)
    _mark_dominated(packed)
    main = packed[0]

    # 少了什么就明说，别让用户以为留人那笔钱是系统算漏了
    assumptions = []
    if not ctx.get("headcount_by_family"):
        assumptions.append("没给在岗分布，留人预算按 0 计；补上“后端 34 人、前端 18 人”这类分布才会算留人。")
    if not (ctx.get("turnover_count") or ctx.get("turnover_rate")):
        assumptions.append("没给近 12 个月离职人数，流失按行业基线 13.96% 估，只用于排优先级。")

    return {"ok": True,
            "variants": packed,
            "checks": _checks(main["blocks"], ctx),
            "errors": errors,
            "assumptions": assumptions,
            "headline": main["headline"]}


# ---- 接口 ----------------------------------------------------------------
@bp.get("/samples")
def samples():
    return api_ok({"samples": SAMPLES,
                   "families": sorted(set(tools.FAMILY_ALIAS.values()))}, "示例案例")


@bp.post("/parse")
def parse():
    text = str(_body().get("text") or "").strip()
    if not text:
        return api_err(E_PARAM_MISSING, "先把需求说一句，比如“福州，招 3 个后端，预算 90 万”")
    res = intake(text)
    ok, data, code = unwrap_tool(res)
    if not ok:
        return api_err(code or E_PARAM_MISSING, (res.get("error") or {}).get("message"))
    ctx = _clean_ctx(_merge(_norm_ctx(_body().get("context") or {}),
                            _norm_ctx(data.get("context") or {})))
    q = _next_question(ctx)
    return api_ok({"context": ctx, "missing": _missing(ctx), "question": q,
                   "notes": data.get("notes") or [], "read": data.get("parsed_fields") or []},
                  "已理解为草稿")


@bp.post("/plan")
def plan():
    ctx = _clean_ctx(_norm_ctx(_body().get("context") or {}))
    miss = [k for k in DECISIVE if not ctx.get(k)]
    if miss:
        return api_err(E_PARAM_MISSING, "还差：" + "、".join(miss))
    out = build_plans(ctx)
    if not out.get("ok"):
        return api_err(out.get("code") or E_SAMPLE_INSUFFICIENT, out.get("message"))
    out.pop("ok", None)
    return api_ok(out, "推演完成")


# ---- 对话 ----------------------------------------------------------------
_BUDGET_RE = re.compile(r"(?:预算|砍到|降到|加到|改成|调到|只有|就)\D{0,8}([0-9]+(?:\.[0-9]+)?)\s*(万元|万|w|W|k|K|千|元)?(?!\s*(?:人|个|名|位))")

# 族名归一：别名先归到短名，再换回 profiles 里的全名
_FAMILY_FULL = {"后端": "后端开发", "前端": "前端开发", "算法": "算法工程师", "数据": "数据开发",
                "测试运维": "测试运维", "产品运营": "产品运营", "设计": "设计"}
_LEVEL_WORDS = (("资深", "L4"), ("专家", "L4"), ("高级", "L3"), ("中级", "L2"), ("初级", "L1"),
                ("应届", "L1"), ("入门", "L1"), ("L1", "L1"), ("L2", "L2"), ("L3", "L3"), ("L4", "L4"))


def _families_in(text: str) -> list[str]:
    """句子里提到的岗位族（短名），按出现顺序去重。"""
    hits: list[str] = []
    low = text.lower()
    for alias, short in tools.FAMILY_ALIAS.items():
        if short in hits:
            continue
        if (alias and alias.lower() in low) or short in text:
            hits.append(short)
    return hits


def _pos_line(ctx: dict) -> str:
    lv_cn = {"L1": "初级", "L3": "高级", "L4": "资深"}
    return "、".join(
        f"{p.get('job_family')} {p.get('headcount')} 人"
        + (f"（{lv_cn[p['level']]}）" if lv_cn.get(p.get("level")) else "")
        for p in (ctx.get("positions") or []))


def _spec_line(ctx: dict) -> str:
    """把条件写成一句人话：深圳，前端开发 2 人、设计 1 人，预算 80 万。"""
    parts = []
    if ctx.get("city"):
        parts.append(str(ctx["city"]))
    pos = _pos_line(ctx)
    if pos:
        parts.append(pos)
    if ctx.get("budget"):
        b = ctx["budget"] / 10000
        parts.append(f"预算 {b:.0f} 万" if abs(b - round(b)) < 0.05 else f"预算 {b:.1f} 万")
    return "，".join(parts)


_CN_DIGIT = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
             "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def _cn_num(s: str) -> int | None:
    total, cur = 0, 0
    for ch in s:
        if ch == "百":
            total += (cur or 1) * 100
            cur = 0
        elif ch == "十":
            total += (cur or 1) * 10
            cur = 0
        elif ch in _CN_DIGIT:
            cur = _CN_DIGIT[ch]
        else:
            return None
    total += cur
    return total or None


def _normalize_num(text: str) -> str:
    """把“两个后端”“三人”“两百万”这类口语数词换成阿拉伯数字，后面才好统一读。"""
    def rep(m):
        v = _cn_num(m.group(1))
        return str(v) if v else m.group(1)
    text = re.sub(r"([一二两三四五六七八九十百]{1,4})(?=\s*(?:万|w|W))", rep, text)
    text = re.sub(r"([一二两三四五六七八九十]{1,3})(?=\s*(?:个|人|名))", rep, text)
    return text


def _parse_scenario(text: str, ctx: dict) -> dict | None:
    """把“深圳，前端2人，设计1人，80万”这类整句读成完整需求。

    返回 {"city","positions","budget","employees","fresh"}：
    - 带城市 → 视为新场景，旧条件不再往上叠；
    - 不带城市但有预算/岗位 → 只替换这几项，城市沿用。
    读不出岗位就返回 None，交给“改条件”分支。
    """
    text = _normalize_num(text)
    city = next((c for c in _city_names() if c and c in text), None)
    found: list[tuple[int, dict]] = []
    positions: list[dict] = []
    names = sorted(set(list(tools.FAMILY_ALIAS.keys()) + list(_FAMILY_FULL.keys())),
                   key=len, reverse=True)
    for name in names:
        if not name:
            continue
        hits = [m for m in re.finditer(
                    re.escape(name) + r"[^\d，,、；;。]{0,8}?(\d{1,3})\s*(?:人|个|名)", text)]
        hits += [m for m in re.finditer(
                    r"(\d{1,3})\s*(?:个|名|人)\s*" + re.escape(name), text)]
        if not hits:  # “前端2 设计1 后端3”这种省掉量词的口语写法
            hits = [m for m in re.finditer(
                        re.escape(name) + r"\s*(?:岗|位)?\s*(?:招|要|需|来)?\s*(\d{1,2})(?![\d.])", text)]
        for m in sorted(hits, key=lambda x: x.start()):
            short = tools.canonical_family(name)
            full = _FAMILY_FULL.get(short, short)
            if any(p["job_family"] == full for p in positions):
                continue
            win = text[max(0, m.start() - 8):m.end() + 8]
            lv = next((v for k, v in _LEVEL_WORDS if k in win), None)
            item = {"job_family": full, "headcount": int(m.group(1)), "level": lv or "L2"}
            positions.append(item)
            found.append((m.start(), item))
            break
    positions = [p for _, p in sorted(found, key=lambda x: x[0])]
    if not positions:
        return None

    employees = None
    m = re.search(r"(\d{2,5})\s*人的?公司", text) or \
        re.search(r"(?:公司|在岗|全公司|团队)[^\d]{0,6}(\d{2,5})\s*人", text)
    if m:
        employees = int(m.group(1))

    budget = None
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*(?:万|w|W)(?!\s*(?:人|个|名))", text):
        budget = float(m.group(1)) * 10000
    return {"city": city, "positions": positions, "budget": budget,
            "employees": employees, "fresh": bool(city)}


def _parse_pos_edit(text: str, ctx: dict):
    """从一句话里改岗位：也招 / 再加 / 只招 / 去掉。改不动就返回 None 交给别的分支。"""
    text = _normalize_num(text)
    fams = _families_in(text)
    if not fams:
        return None
    nums = re.findall(r"([0-9]+)\s*(?:个|人|名)", text)
    if not nums and not re.search(r"招|加|改|升|降|要|需|补|配|减|去掉|不招|取消|删掉|砍掉|别招", text):
        return None  # 只是提到了岗位族，不是在改条件
    n = int(nums[0]) if nums else None
    cur = [dict(p) for p in (ctx.get("positions") or [])]
    if not n and not any(tools.canonical_family(p.get("job_family")) in fams for p in cur):
        return None  # 说“设计改成高级”，但当前清单里没有这个岗位，别凭空加一个
    lv_word = next((k for k, _ in _LEVEL_WORDS if k in text), None)
    lv = next((v for k, v in _LEVEL_WORDS if k in text), None)

    if re.search(r"去掉|不招|取消|删掉|砍掉|别招", text):
        left = [p for p in cur if tools.canonical_family(p.get("job_family")) not in fams]
        if len(left) == len(cur):
            return None
        if not left:
            return "empty"
        return left

    restrict = re.search(r"只招|只要|只留", text) is not None
    nxt = [] if restrict else cur
    for short in fams:
        full = _FAMILY_FULL.get(short, short)
        hit = next((p for p in nxt if tools.canonical_family(p.get("job_family")) == short), None)
        if hit:
            if n:
                hit["headcount"] = n
            if lv:
                hit["level"] = lv
        else:
            nxt.append({"job_family": full, "headcount": n or 1, "level": lv or "L2"})
    return nxt


def _parse_onjob(text: str):
    """“在岗后端 30 人、前端 20 人”是在岗分布，不是招聘人数，别混。"""
    t = _normalize_num(text)
    m = re.search(r"在岗|现有|目前有|现有团队|全公司|公司有|老员工", t)
    if not m:
        return None
    clause = t[m.start():]  # 只看“在岗”这半句，别把前面的招人数字算进来
    pairs = {}
    for short in _families_in(clause):
        full = _FAMILY_FULL.get(short, short)
        hit = re.search(re.escape(short) + r"[^0-9]{0,6}([0-9]{1,5})\s*(?:人|名|位)?", clause) or \
            re.search(r"([0-9]{1,5})\s*(?:个|名|人)?\s*" + re.escape(short), clause)
        if hit:
            pairs[full] = int(hit.group(1))
    if not pairs:
        return None
    return {"headcount_by_family": pairs, "employees": sum(pairs.values())}


_DELTA_ONLY = r"只招|只要|只留|就招|就要|就留"
_DELTA_DEL = r"少招|少要|少个|减|去掉|不招|取消|删掉|砍掉|别招|撤掉|拿掉"
_DELTA_ADD = r"再加|再招|加招|多招|多要|补招|补到|补|增加|再来|添|加"
_DELTA_SET = r"改成|改到|调到|设成|定为|变成|缩到|压到"


def _parse_delta(text: str, ctx: dict):
    """改人数：加/减/设为/只留。返回 (positions|None, 说明|None, 追问|None)。"""
    t = _normalize_num(text)
    cur = [dict(p) for p in (ctx.get("positions") or [])]
    if re.search(r"预算|万|w|W|[0-9]\s*[kK]", t) and not re.search(r"人|个|名|位", t):
        return None, None, None  # 说的是钱，交给预算解析
    fams = [f for f in sorted(_families_in(t), key=lambda x: t.find(x) if x in t else 99)]
    _t_num = re.sub(r"[lL]\s*[1-4]", "", t)  # “改成 L3”里的 3 是职级，不是人数
    nums = [int(x) for x in re.findall(r"([0-9]{1,2})\s*(?:个|人|名|位)", _t_num)]
    if not nums and re.search(_DELTA_SET, t):
        m2 = re.search(r"(?:改成|改到|调到|设成|定为|变成|缩到|压到)(?!\s*[lL][1-4])[^0-9]{0,4}([0-9]{1,2})",
                       _t_num)
        nums = [int(m2.group(1))] if m2 else []
    n = nums[0] if nums else None
    # “加到/补到/改到”是设成，不是加，优先级要压在 add 前面
    if re.search(r"加到|补到|改到|调到|设成|定为|变成|缩到|压到", t):
        op = "set"
    elif re.search(_DELTA_ONLY, t):
        op = "only"
    elif re.search(_DELTA_DEL, t):
        op = "del"
    elif re.search(_DELTA_ADD, t):
        op = "add"
    elif re.search(_DELTA_SET, t):
        op = "set"
    else:
        return None, None, None
    if not cur and op in ("del",):
        return None, None, None

    def fam_key(name):
        return tools.canonical_family(name)

    if op == "only":
        if not fams:
            return None, None, "只留哪个岗？说个岗位名，比如“只留后端 2 人”。"
        full = _FAMILY_FULL.get(fams[0], fams[0])
        old = next((p for p in cur if fam_key(p.get("job_family")) == fams[0]), None)
        out = [{"job_family": full, "headcount": n or (old or {}).get("headcount") or 1,
                "level": (old or {}).get("level") or "L2"}]
        return out, None, None

    if op == "del":
        if not fams:
            if re.search(r"都|全部|每个|所有", t) and len(cur) >= 1:
                out = []
                for p in cur:
                    hc = p["headcount"] - (n or 1)
                    if hc > 0:
                        p["headcount"] = hc
                        out.append(p)
                return (out, None, None) if out else (None, None, "再减就没人了，至少留 1 个。")
            if len(cur) == 1:
                hc = cur[0]["headcount"] - (n or 1)
                if hc <= 0:
                    return None, None, "全砍掉就没有方案可算了，至少留 1 个人。"
                cur[0]["headcount"] = hc
                return cur, None, None
            return None, None, "砍哪个岗？说个岗位名，或者“都减 1 个”。"
        out = []
        for p in cur:
            if fam_key(p.get("job_family")) in fams:
                if n:
                    hc = p["headcount"] - n
                    if hc > 0:
                        p["headcount"] = hc
                        out.append(p)
                # 没给数字就是整族去掉
            else:
                out.append(p)
        if not out:
            return None, None, "全砍掉就没有方案可算了，至少留 1 个人。"
        if len(out) == len(cur) and not n:
            return None, None, ("现在方案里本来就没有" +
                                "、".join(_FAMILY_FULL.get(f, f) for f in fams) +
                                "，不用撤。要改人数直接说，比如“后端 2 人”。")
        return out, None, None

    if op == "add":
        if not fams:
            if len(cur) == 1:
                cur[0]["headcount"] += n or 1
                return cur, None, None
            return None, None, "加到哪个岗？说个岗位名，比如“再加 1 个后端”。"
        full = _FAMILY_FULL.get(fams[0], fams[0])
        hit = next((p for p in cur if fam_key(p.get("job_family")) == fams[0]), None)
        if hit:
            hit["headcount"] += n or 1
        else:
            cur.append({"job_family": full, "headcount": n or 1, "level": "L2"})
        return cur, None, None

    if op == "set":
        if not fams or not n:
            return None, None, None
        full = _FAMILY_FULL.get(fams[0], fams[0])
        hit = next((p for p in cur if fam_key(p.get("job_family")) == fams[0]), None)
        if hit:
            hit["headcount"] = n
        else:
            cur.append({"job_family": full, "headcount": n, "level": "L2"})
        return cur, None, None
    return None, None, None


def _parse_budget(text: str):
    text = _normalize_num(text)
    if re.search(r"人数|编制|几个人|招几|岗位数", text):
        return None  # “后端人数改成 2”“加到 3 人”说的是人，不是钱
    m = _BUDGET_RE.search(text)
    if not m:
        m = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*(万元|万|w|W)\s*(?:预算|封顶|以内)", text)
    if not m:
        return None
    if not m.group(2) and not re.search(r"预算|只有|就", text):
        return None  # 没单位又不是在说预算，多半是“改成 L3”“改成 2 人”
    v = float(m.group(1))
    unit = m.group(2)
    if unit in ("万", "万元", "w", "W"):
        return v * 10000
    if unit in ("k", "K", "千"):
        return v * 1000
    if unit == "元":
        return v
    # “预算改成 85” 这类省略单位的，按口语习惯当万元；上了五位数才当元
    return v if v >= 10000 else v * 10000


def _budget_patch(text: str, ctx: dict):
    """“预算加 10 万”“预算减 20 万”是增量，不是把预算设成 10 万。"""
    v = _parse_budget(text)
    if not v:
        return None
    if re.search(r"预算[^，。]{0,4}(加|涨|多)|加预算|涨预算|追加", text) and ctx.get("budget"):
        return float(ctx["budget"]) + v
    if re.search(r"预算[^，。]{0,4}(减|降|少|砍)|减预算|降预算|压预算", text) and ctx.get("budget"):
        return max(0.0, float(ctx["budget"]) - v)
    return v


def _explain_b(pack: dict, kind: str = "cheap") -> list[str]:
    by = {v["key"]: v for v in pack["variants"]}
    a, b = by.get("A"), by.get("B")
    if not a or not b:
        return ["这版没有降档方案：原始职级已经是最低档，或者只招 1 人。"]
    diff = round(a["total"] - b["total"], 1)
    if b.get("flat") or abs(diff) < 0.05:
        who = "、".join(b.get("flat_families") or []) or "这几个岗位"
        head = ("两版相等不是算错：" if kind == "equal" else "先纠正一句：B 没便宜，")
        out = [f"{head}A 和 B 都是 {a['total']} 万，差 {diff} 万。",
               f"原因是{who}在本地没有该职级的实测分位，降一档只能按同一口径折算，"
               f"职级降了、报价没降。"]
        c = by.get("C")
        tail = "省不下钱；要省钱只能减人（C 档）或换城市/放松要求重新要价。"
        if c and c.get("total", 0) < a["total"]:
            tail = (f"真能省钱的是 C 档：{c['total']} 万，省 {round(a['total'] - c['total'], 1)} 万，"
                    f"代价是少 {a['headcount'] - (c.get('headcount') or 0)} 人。")
        out.append("这种情况下“降档”只是换了称呼，" + tail)
        return out
    out = [f"A 花 {a['total']} 万，B 花 {b['total']} 万，差 {diff} 万。"]
    if b["equivalent"]:
        out.append(f"便宜的来源是降一档：人均从 {round(a['total'] / max(1, a['headcount']), 1)} 万"
                   f"降到 {round(b['total'] / max(1, b['headcount']), 1)} 万，人还是 "
                   f"{b['headcount']} 个。")
        out.append(f"代价是产出当量只有原来的 {round(b['equivalent'] * 100)}%，"
                   f"相当于少 {round((1 - b['equivalent']) * b['headcount'], 1)} 个人。")
    return out


_LLM_SYS = """你是职途智策的用人决策助手，正在跟 HR 或老板对话。规则：
1 只能使用给定的数字和结论，不许自己编价格、人数、分位或公司名；
2 用户问的数字在给定数据里没有，就直接说“这个数我现在没有”，并说明要补哪一项；
3 回答用中文口语，2 到 4 句，先给结论再给理由；不要复述整张表，不要用“综上所述”这类套话；
4 涉及取舍时，把代价讲出来（少几个人、产出当量、预算结余），不要只讲好处；
5 讲钱必须带上口径：看到“薪酬”里的现金建议价，就说“现金”，看到“每岗成本”里的全成本，就说“含社保的全成本”，两个数不许混着用；
6 比较两个岗位或两档时，优先用“每岗成本”里的单价和人数来讲，别只报总成本；
7 数据里有的都该用上：实测样本条数、P25/P50/P75、留人覆盖与支出、风险档、合规待办、缺什么；用户问什么就先答什么，别绕；
8 “待补数据”里出现的“后端 34 人、前端 18 人”是在岗分布的例子，不是样本条数，别当成样本量用；
9 “每岗成本”里的“全成本单价万元”和“薪酬”里的价格已经算好，直接引用，不要用总成本除人数自己再算一遍；
10 用户只问某个岗位的行情，就用“薪酬”里那个岗位的 P25/P50/P75 和“年现金建议价万元”回答，别说没有。
只输出 JSON：{"answer": "……", "points": ["……", "……"]}，points 最多 3 条，没有就返回空数组。"""


def _digest(pack: dict, ctx: dict) -> dict:
    """把当前方案压成模型能看懂的一小段，避免把整份 blocks 塞进去。"""
    rows = []
    for v in pack.get("variants") or []:
        rows.append({"档": v.get("key"), "做法": v.get("title"), "总成本万元": v.get("total"),
                     "预算结余万元": v.get("margin"), "招到人数": v.get("headcount"),
                     "留人覆盖人数": v.get("roster"), "结论": v.get("headline")})
    checks = [{"检查": c.get("skill"), "结论": c.get("result")} for c in (pack.get("checks") or [])]

    a = (pack.get("variants") or [{}])[0]
    blocks = a.get("blocks") or {}
    unit, ratio = [], 1.0
    if blocks:
        try:
            per, ratio = _unit_rows(blocks, ctx)
            unit = [{"岗位": r["fam"], "职级": r["level"], "人数": r["n"],
                     "年现金报价万元": round(r["cash"] / 10000, 1),
                     "全成本单价万元": round(r["all_in"] / 10000, 1),
                     "小计万元": round(r["sub"] / 10000, 1)} for r in per]
        except Exception:  # noqa: BLE001
            unit = []

    quotes = []
    for x in (blocks.get("salary_advice") or []):
        rng = x.get("offer_range") or []
        quotes.append({"岗位": x.get("job_family"), "年现金建议价万元": round(float(x.get("recommend") or 0) / 10000, 1),
                       "P25万元": round(rng[0] / 10000, 1) if len(rng) == 2 else None,
                       "P75万元": round(rng[1] / 10000, 1) if len(rng) == 2 else None,
                       "口径": x.get("market_percentile")})
    # 分位接口的样本量没进 salary_advice，这里补一次，模型才答得出“样本多少条”
    for q in quotes:
        try:
            ok, data, _ = unwrap_tool(tools.salary_percentile(
                q["岗位"], ctx.get("city") or "福州",
                next((p.get("level") for p in (ctx.get("positions") or [])
                      if tools.canonical_family(p.get("job_family") or "") == tools.canonical_family(q["岗位"])), "L2")))
            if ok and isinstance(data, dict):
                q["实测样本条数"] = data.get("sample_size")
                q["有效样本"] = data.get("n_eff")
                q["P50万元"] = data.get("p50")
        except Exception:  # noqa: BLE001 查不到就不给，不编
            pass

    b = blocks.get("budget") or {}
    exp = (blocks.get("risks") or {}).get("exposure") or {}
    comp = blocks.get("compliance") or {}
    todo = [i.get("name") for i in (comp.get("items") or []) if i.get("status") == "todo"]
    return {
        "条件": {"city": ctx.get("city"), "employees": ctx.get("employees"),
                 "预算万元": round(float(ctx.get("budget") or 0) / 10000, 1) if ctx.get("budget") else None,
                 "positions": ctx.get("positions")},
        "三档": rows,
        "薪酬": quotes,
        "每岗成本": unit,
        "雇主成本系数": round(ratio, 3) if unit else None,
        "钱": {"招聘万元": round(float(b.get("recruit") or 0) / 10000, 1),
               "留人调薪万元": round(float(b.get("adjust") or 0) / 10000, 1),
               "留人培训万元": round(float(b.get("retain") or 0) / 10000, 1),
               "总成本万元": round(float(b.get("total") or 0) / 10000, 1)},
        "风险": {"行业基线流失率": exp.get("annual_rate"),
                 "预计一年走人": exp.get("expected_leavers_total"),
                 "说明": exp.get("notice")},
        "合规待办": todo[:4],
        "检查项": checks,
        "待补数据": pack.get("assumptions") or [],
    }


def _digest_numbers(obj, out: set):
    if isinstance(obj, dict):
        for v in obj.values():
            _digest_numbers(v, out)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _digest_numbers(v, out)
    elif isinstance(obj, (int, float)) and not isinstance(obj, bool):
        out.add(round(float(obj), 1))
    elif isinstance(obj, str):
        for m in re.finditer(r"([0-9]+(?:\.[0-9]+)?)", obj):
            out.add(round(float(m.group(1)), 1))
    return out


def _answer_nums_ok(answer: str, digest: dict) -> bool:
    """报价类数字必须能在方案里原样找到；对不上就当模型编的，直接弃用。"""
    base = _digest_numbers(digest, set())
    pat = (r"(?:建议报价|报价|建议价|单价|年现金|现金价|全成本|P25|P50|P75)"
           r"[^0-9]{0,8}([0-9]+(?:\.[0-9]+)?)\s*万")
    for m in re.finditer(pat, answer):
        v = round(float(m.group(1)), 1)
        if any(abs(v - a) <= 0.15 for a in base):
            continue
        return False
    return True


def _llm_answer(text: str, ctx: dict, pack: dict) -> dict | None:
    """自由问答：模型答得上就用模型，答不上（没开、超预算、超时）返回 None 走规则。"""
    if not llm.available() or not pack:
        return None
    try:
        dg = _digest(pack, ctx)
        data = llm.chat_json(_LLM_SYS, json.dumps({"问题": text, "方案": dg},
                                                  ensure_ascii=False), use="studio_chat")
    except Exception:  # noqa: BLE001 模型层任何异常都不该把对话打断
        LOG.warning("studio 自由问答失败，回落规则")
        return None
    if not isinstance(data, dict):
        return None
    answer = str(data.get("answer") or "").strip()
    if not answer:
        return None
    if not _answer_nums_ok(answer, dg):
        LOG.warning("studio 模型答案里出现方案外的数字，重问一次：%s", answer[:80])
        try:
            data = llm.chat_json(_LLM_SYS + "\n11 上一版里有方案外的数字，这次只许照抄方案里的数，不许自己算新数。",
                                 json.dumps({"问题": text, "方案": dg}, ensure_ascii=False), use="studio_chat")
        except Exception:  # noqa: BLE001
            return None
        answer = str((data or {}).get("answer") or "").strip()
        if not answer or not _answer_nums_ok(answer, dg):
            return None
        pts = [str(x).strip() for x in (data.get("points") or []) if str(x).strip()][:3]
        return {"answer": answer, "points": pts}
    pts = [str(x).strip() for x in (data.get("points") or []) if str(x).strip()][:3]
    return {"answer": answer, "points": pts}


_PARSE_SYS = (
    "你是招聘需求抽取器。判断用户这句话是不是在“给一套新编制或改条件”，是就抽成 JSON，只输出 JSON。\n"
    '字段：is_requirement(布尔，纯提问/纯闲聊为 false)、reset_all(布尔，整句是新场景而非在当前基础上改)、'
    "city、positions([{job_family, headcount, level}])、budget_wan(数字，单位万元)、employees(数字，全公司在岗人数)。\n"
    "规矩：只抽用户明说的，没说的填 null，绝不补默认值；level 只能是 L1/L2/L3/L4，没提就 null；\n"
    "job_family 只能从这些里原样选：{fams}；city 只能从这些里选：{cities}；"
    "问句（多少钱、为什么、划不划算、有没有风险）一律 is_requirement=false。"
)


def _llm_parse(text: str, ctx: dict) -> dict | None:
    """规则读不动的整句，交给模型抽条件；抽出来的东西必须过白名单，过不了就丢。"""
    if not llm.available():
        return None
    sys_p = (_PARSE_SYS.replace("{fams}", "、".join(sorted(set(_FAMILY_FULL.values()))))
             .replace("{cities}", "、".join([c for c in _city_names() if c])))
    try:
        data = llm.chat_json(sys_p, json.dumps(
            {"用户这句": text,
             "当前条件": {k: ctx.get(k) for k in ("city", "budget", "positions", "employees")}},
            ensure_ascii=False), use="studio_parse")
    except Exception:  # noqa: BLE001
        LOG.warning("studio 语义解析失败，回落规则")
        return None
    if not isinstance(data, dict) or not data.get("is_requirement"):
        return None

    out: dict = {"positions": [], "reset_all": bool(data.get("reset_all"))}
    city = str(data.get("city") or "").strip()
    if city and city in _city_names():
        out["city"] = city
    for p in (data.get("positions") or [])[:6]:
        if not isinstance(p, dict):
            continue
        full = _FAMILY_FULL.get(tools.canonical_family(str(p.get("job_family") or "")))
        if not full:
            continue
        try:
            hc = int(p.get("headcount") or 0)
        except (TypeError, ValueError):
            continue
        if not 1 <= hc <= 50:
            continue
        lv = str(p.get("level") or "").upper()
        if lv not in ("L1", "L2", "L3", "L4"):
            lv = "L2"
        if any(x["job_family"] == full for x in out["positions"]):
            continue
        out["positions"].append({"job_family": full, "headcount": hc, "level": lv})
    try:
        bw = float(data.get("budget_wan") or 0)
        if 1 <= bw <= 5000:
            out["budget"] = bw * 10000
    except (TypeError, ValueError):
        pass
    try:
        emp = int(data.get("employees") or 0)
        if 10 <= emp <= 50000:
            out["employees"] = emp
    except (TypeError, ValueError):
        pass
    if not (out.get("city") or out["positions"] or out.get("budget")):
        return None
    return out


@bp.post("/chat")
def chat():
    body = _body()
    text = str(body.get("text") or "").strip()
    ctx = _clean_ctx(_norm_ctx(body.get("context") or {}))
    if not text:
        return api_err(E_PARAM_MISSING, "说一句就行")

    low = text.replace(" ", "")

    # 0 从头来
    if re.search(r"重来|重新开始|清空|换个场景", low):
        return api_ok({"intent": "reset", "reply": "好，从头来。说一句就行，比如“福州，招 3 个后端，预算 90 万”。",
                       "context": {}, "quick": ["福州，招 3 个后端，预算 90 万", "北京，招 4 个高级后端，预算 130 万"]},
                      "重来")

    # 1 导出 / 存档（前端接手后续弹层）
    if re.search(r"导出|下载|出报告|生成文档|给老板看", low):
        return api_ok({"intent": "export", "reply": "可以。先选这份给谁看——给老板只留结论和钱，给业务加 JD 和话术，给 HR 才是全套。",
                       "context": ctx, "quick": []}, "导出")

    # 2 两版差在哪：只认“B 相关”的问法，其他“为什么”交给自由问答
    if re.search(r"b方案|b档|b版|降档|降一档|便宜|差在哪|相差|相等|一样多|凭什么", low) \
            and not re.search(r"能不能|行不行|可以吗|也降|如果|假设|哪个好|该选", low):
        res = build_plans(ctx) if ctx.get("positions") and ctx.get("city") else None
        if not res or not res.get("ok"):
            return api_ok({"intent": "why", "reply": "先把城市和岗位说清楚，我才能把两版的账摊开给你看。",
                           "context": ctx, "quick": QUICK["positions"]}, "缺条件")
        lines = _explain_b(res, "equal" if re.search(r"相等|一样|相同|为什么.*等", low) else "cheap")
        return api_ok({"intent": "why", "reply": lines[0], "points": lines[1:],
                       "context": ctx, "quick": ["那按 B 存一版", "还是看 A"]}, "已解释")

    # 2.5 其余问句一律先让模型答，规则只在模型不可用时兜底
    _is_q = re.search(r"[?？]|吗|为什么|为啥|怎么|如何|多少|哪来|依据|区别|差异|差在|划算|值不值"
                      r"|建议|话术|合适|够不够|行不行|能不能|要不要|给不给|该不该|接不接|合不合"
                      r"|风险|稳不稳|贵|便宜|说服|几个|什么|哪些|有没有|靠不靠谱", text)
    _strong_cmd = re.search(r"改成|改到|砍到|调到|压到|降到|只招|只要|只留|去掉|不招|取消|删掉"
                            r"|砍掉|再加|也招|新增|补招|换成|重来", text)
    # 这几类规则算得比模型准，别让模型插手：行情价、样本依据、按岗拆账、比价
    _rule_owns = re.search(r"样本|哪来|依据|多少条|数据源|可靠|每人|人均|单价|每个岗|拆到人"
                           r"|各自|分别|差异|区别|哪个贵|更贵|话术|跟候选人说|招聘文案"
                           r"|风险|流失|走人|离职|稳不稳|候选人|开价|给不给|还价|该不该给|值不值"
                           r"|现在招几个|招几个|我的条件|什么条件", text) or (
        re.search(r"多少钱|什么价|报价|给多少|开多少|薪资水平|行情价|市场价|大概多少", text)
        and not re.search(r"候选人|他现在|对方|要我|开价|给不给|该不该|怎么谈|还价", text))
    if _is_q and not _strong_cmd and not _rule_owns and ctx.get("city") and ctx.get("positions"):
        _res = build_plans(ctx)
        if _res.get("ok"):
            _ans = _llm_answer(text, ctx, _res)
            if _ans:
                return api_ok({"intent": "llm", "reply": _ans["answer"], "points": _ans["points"],
                               "context": ctx,
                               "plans": {"variants": _res["variants"], "checks": _res["checks"],
                                         "errors": _res.get("errors") or []},
                               "quick": ["这版有什么风险？", "预算砍到 70 万", "怎么跟老板解释这版"]},
                              "模型回答")

    # 2.6 假设式问法（“如果只招一个后端行不行”）：算给看，但不改当前条件
    _hypo = re.search(r"如果|假如|要是|假设|换成|只招|砍到|降到", text) and \
        re.search(r"行不行|可以吗|好不好|会不会|吗|呢|[?？]", text)
    if _hypo and ctx.get("city") and ctx.get("positions") and not re.search(r"改成|就按|就这么定", text):
        _guess = _clean_ctx(_norm_ctx(dict(ctx)))
        _p = _parse_pos_edit(text, _guess)
        _b = _parse_budget(text)
        if _p:
            _guess["positions"] = _p
        if _b:
            _guess["budget"] = _b
        if _p or _b:
            _g = build_plans(_guess)
            if _g.get("ok"):
                _ans = _llm_answer(f"（假设条件，不是我已改）{text}", _guess, _g)
                _head = "右边先按你假设的条件摆一版，原方案没改："
                _a = (_ans or {}).get("answer") or ""
                _txt = _a or (f"按这版算是 {_g['variants'][0].get('total')} 万，"
                              f"预算{_g['variants'][0].get('margin')} 万结余。")
                _cmd = (f"{_guess.get('city')}，" +
                        "、".join(f"{p.get('headcount')} 个{p.get('job_family')}"
                                 for p in _guess.get("positions") or []) +
                        f"，预算 {float(_guess.get('budget') or 0) / 10000:g} 万")
                return api_ok({"intent": "hypo", "reply": f"{_head}{_txt}",
                               "points": (_ans or {}).get("points") or [],
                               "context": ctx,
                               "plans": {"variants": _g["variants"], "checks": _g["checks"],
                                         "errors": _g.get("errors") or []},
                               "quick": [_cmd, "还是按原计划"]}, "假设试算")

    # 2.7 改人数 / 记在岗分布：加、减、设为、只留、撤族，先在这里处理干净
    _onjob = _parse_onjob(text)
    if _onjob:
        _m = re.search(r"在岗|现有|目前有|现有团队|全公司|公司有|老员工", text)
        _head = text[:_m.start()] if _m else text  # 去掉在岗那半句，免得 30/20 被当成招聘人数
        _sc = _parse_scenario(_head, ctx) or {}
        _patch = dict(_onjob)
        if _sc.get("positions"):
            _patch["positions"] = _sc["positions"]
            if _sc.get("city"):
                _patch["city"] = _sc["city"]
        if _sc.get("budget"):
            _patch["budget"] = _sc["budget"]
        _pairs = "、".join(f"{k} {v} 人" for k, v in _onjob["headcount_by_family"].items())
        return _apply_and_reply(ctx, _patch, f"记下了：在岗 {_onjob['employees']} 人（{_pairs}）。")
    _pos, _note, _ask2 = _parse_delta(text, ctx)
    if _ask2:
        return api_ok({"intent": "slot", "reply": _ask2, "context": ctx,
                       "quick": ["再加 1 个后端", "都减 1 个"]}, "问清楚")
    if _pos:
        _patch2 = {"positions": _pos}
        _b2 = _budget_patch(text, ctx)
        if _b2:
            _patch2["budget"] = _b2  # “再加一个后端，预算加 10 万”这种双改要一起落
        return _apply_and_reply(ctx, _patch2,
                                "先按这个条件跑了一版。" if not (ctx.get("city") and ctx.get("positions")) else "改好了。")

    # 3 依据 / 数据哪来的
    if re.search(r"哪来|依据|样本|分位|数据源|多少条|可靠", low):
        _f = [x for x in _families_in(text) if x]
        fam = next((p for p in (ctx.get("positions") or [])
                    if _f and tools.canonical_family(p.get("job_family")) == _f[0]), None) or \
            (ctx.get("positions") or [{}])[0]
        ok, q, _ = unwrap_tool(tools.salary_percentile(fam.get("job_family") or "后端开发",
                                                       ctx.get("city") or "福州",
                                                       fam.get("level") or "L2"))
        if not ok or not isinstance(q, dict):
            return api_ok({"intent": "evidence", "reply": "这个城市这个岗位的分位没查到，我不编数。",
                           "context": ctx}, "无数据")
        reply = (f"{ctx.get('city')} · {fam.get('job_family')} · {fam.get('level')}："
                 f"P25 {q.get('p25')} 万 / P50 {q.get('p50')} 万 / P75 {q.get('p75')} 万，"
                 f"样本 {q.get('sample_size')} 条、有效 {q.get('n_eff')}。")
        note = q.get("note") or ""
        return api_ok({"intent": "evidence", "reply": reply, "points": [note] if note else [],
                       "context": ctx, "quick": ["那报价定多少合适？", "换一档职级看看"]}, "已给依据")

    # 3.5 问价：只问行情价，别顺手把条件改了；带“他开价/给不给/怎么谈”的属于谈判，走 3.52
    if re.search(r"多少钱|什么价|报价|给多少|开多少|薪资水平|行情价|市场价|大概多少", low) \
            and not re.search(r"预算|改到|改成|砍到|控制在|候选人|他现在|对方|要我|开价|给不给|该不该|怎么谈|还价", low):
        fams = _families_in(text) or \
            [tools.canonical_family((ctx.get("positions") or [{}])[0].get("job_family") or "")] or []
        city = next((c for c in _city_names() if c and c in text), None) or ctx.get("city")
        if fams and city:
            lv = next((v for k, v in _LEVEL_WORDS if k in text), None) or \
                ((ctx.get("positions") or [{}])[0].get("level")) or "L2"
            lines, pts = [], []
            for short in fams[:2]:
                full = _FAMILY_FULL.get(short, short)
                ok, q, _ = unwrap_tool(tools.salary_percentile(full, city, lv))
                if not ok or not isinstance(q, dict):
                    pts.append(f"{city}的{full}没查到分位，这个数我不编。")
                    continue
                n = q.get("sample_size") or q.get("n_eff") or 0
                lines.append(f"{city} · {full} · {lv}：P25 {q.get('p25')} 万 / P50 {q.get('p50')} 万 / "
                             f"P75 {q.get('p75')} 万，按 P50 报价就是 {q.get('p50')} 万"
                             f"（{'实测' if q.get('basis') == 'measured' else '按职级系数折算'}、有效样本 {n} 条）")
                if q.get("note"):
                    pts.append(str(q["note"]))
            if lines:
                return api_ok({"intent": "price", "reply": "；".join(lines) + "。",
                               "points": pts[:2], "context": ctx,
                               "quick": ["那按这个价改预算", "这个样本有多少条？"]}, "已给行情")

    # 3.52 谈薪判断：候选人开价 vs 这版的现金报价，给不给要有依据
    if re.search(r"候选人|对方|他要|他开|开价|还价|给不给|该不该给|要不要给|值不值|值这个价|贵不贵", text) and \
            re.search(r"[0-9]+\s*万", text) and ctx.get("city"):
        m = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*万", text)
        offer = float(m.group(1)) if m else 0
        _fl = [x for x in _families_in(text)] or \
              [tools.canonical_family((p.get("job_family") or "")) for p in (ctx.get("positions") or [])]
        lv = next((v for k, v in _LEVEL_WORDS if k in text), None) or \
            ((ctx.get("positions") or [{}])[0].get("level")) or "L2"
        lines, pts = [], []
        _res = build_plans(ctx)
        sa = {}
        if _res.get("ok"):
            sa = {x.get("job_family"): x for x in (_res["variants"][0]["blocks"].get("salary_advice") or [])}
        for short in _fl[:2]:
            full = _FAMILY_FULL.get(short, short)
            ok, q, _ = unwrap_tool(tools.salary_percentile(full, ctx["city"], lv))
            if not ok or not isinstance(q, dict):
                continue
            p25, p50, p75 = (float(q.get(k) or 0) for k in ("p25", "p50", "p75"))
            cash = float((sa.get(full) or {}).get("recommend") or 0) / 10000 or p50
            if offer >= p75:
                verdict = f"高于 P75（{p75:.1f} 万），属于溢价抢人"
                pts.append(f"给到 {offer:.1f} 万会拉高同岗 {lv} 的薪酬锚点，其他人要不要跟，得一起定。")
            elif offer >= p50:
                verdict = f"落在 P50–P75（{p50:.1f}–{p75:.1f} 万），中上，可以谈"
            elif offer >= p25:
                verdict = f"落在 P25–P50（{p25:.1f}–{p50:.1f} 万），低于中位，接的人少"
            else:
                verdict = f"低于 P25（{p25:.1f} 万），基本招不到"
            lines.append(f"{full} {lv}：候选人要 {offer:.1f} 万，{verdict}；这版现金报价 {cash:.1f} 万，"
                         f"P25 {p25:.1f} / P50 {p50:.1f} / P75 {p75:.1f} 万")
        if lines:
            return api_ok({"intent": "negotiate", "reply": "；".join(lines) + "。",
                           "points": pts[:2], "context": ctx,
                           "quick": ["那就按他要的价改预算", "这版有什么风险"]}, "谈薪判断")

    # 3.53 问现状：现在招几个、我的条件是什么，直接复述当前条件
    if re.search(r"现在招几个|招几个|我的条件|什么条件|条件是|目前的条件|当前条件|现在的条件", low):
        if not ctx.get("city") or not ctx.get("positions"):
            return api_ok({"intent": "info", "reply": "还没有条件，先说城市、招谁几个、预算多少。",
                           "context": ctx, "quick": QUICK["positions"]}, "缺条件")
        pos = _pos_line(ctx)
        b = float(ctx.get("budget") or 0) / 10000
        emp = ctx.get("employees")
        hbf = ctx.get("headcount_by_family")
        tail = ""
        if hbf:
            tail = "；在岗 " + "、".join(f"{k} {v} 人" for k, v in hbf.items())
        elif emp:
            tail = f"；在岗 {emp} 人，没有分岗分布"
        return api_ok({"intent": "info",
                       "reply": f"现在是 {ctx.get('city')}，{pos}，预算 {b:g} 万{tail}。",
                       "context": ctx, "quick": ["这版有什么风险", "B 为什么便宜"]}, "复述条件")

    # 3.55 招聘话术：数字必须跟方案一致，交给规则写，模型只负责润色会编数
    if re.search(r"话术|怎么跟候选人说|招聘文案|怎么开口|怎么介绍这(个岗|份)", low):
        if ctx.get("positions") and ctx.get("city"):
            res = build_plans(ctx)
            if res.get("ok"):
                a = res["variants"][0]
                sa = {x.get("job_family"): x for x in (a["blocks"].get("salary_advice") or [])}
                parts, pts = [], []
                for p in ctx["positions"]:
                    fam = p["job_family"]
                    x = sa.get(fam) or {}
                    rec = float(x.get("recommend") or 0) / 10000
                    rng = [float(v) / 10000 for v in (x.get("offer_range") or [])]
                    seg = f"{fam} {p['headcount']} 人（{p.get('level') or 'L2'}，年现金 {rec:.1f} 万）"
                    parts.append(seg)
                    if len(rng) == 2:
                        pts.append(f"{fam} 可讲区间 P25 {rng[0]:.1f} 万 / P75 {rng[1]:.1f} 万，"
                                   f"对外只报 {rec:.1f} 万，别把区间上限当承诺")
                reply = (f"招聘话术按 A 档写：{ctx.get('city')}，招 " + "、".join(parts) +
                         f"，一共 {a.get('headcount')} 人，含社保全成本 {a.get('total')} 万，"
                         f"预算 {float(ctx.get('budget') or 0) / 10000:g} 万"
                         f"{'，还剩 ' + str(a.get('margin')) + ' 万' if a.get('margin') else ''}。"
                         f"谈的时候报现金价，别拿含社保的数当薪资承诺。")
                return api_ok({"intent": "script", "reply": reply, "points": pts[:3], "context": ctx,
                               "quick": ["候选人要 20 万给不给？", "B 档话术怎么写", "这版有什么风险？"]},
                              "已给话术")

    # 3.6 拆到人：一次招几个不同岗位时，各自多少钱；比价也走这条，省得模型糊
    if re.search(r"每人|人均|单价|每个人|每个岗|拆到人|各自|分别|差异|区别|哪个贵|更贵", low) \
            and not re.search(r"改到|改成|砍到|只招|加到", low):
        if ctx.get("positions") and ctx.get("city"):
            res = build_plans(ctx)
            if res.get("ok"):
                a = res["variants"][0]
                rows, ratio = _unit_rows(a["blocks"], ctx)
                rows = [r for r in rows if r["n"] and r["cash"]]
                if rows:
                    seg = "；".join(
                        f"{r['fam']} {r['level']} {r['n']} 人：年现金报价 {r['cash'] / 10000:.1f} 万，"
                        f"全成本 {r['all_in'] / 10000:.1f} 万/人，小计 {r['sub'] / 10000:.1f} 万"
                        for r in rows)
                    b = (a["blocks"].get("budget") or {})
                    tail = ""
                    if b.get("retain") or b.get("adjust"):
                        tail = (f"另外留人调薪 {float(b.get('adjust') or 0) / 10000:.1f} 万、"
                                f"留人培训 {float(b.get('retain') or 0) / 10000:.1f} 万不摊到人头上，"
                                f"是花在在岗老员工身上的。")
                    return api_ok({"intent": "unit",
                                   "reply": f"A 档按人拆：{seg}。{tail}",
                                   "points": [
                                       f"全成本 = 现金报价 × {ratio:.2f}（含社保公积金等雇主成本，"
                                       f"用招聘总额 ÷ 现金合计反推，不是估的）",
                                       "报价是市场 P50 口径，谈定后按实际 offer 重算"],
                                   "context": ctx,
                                   "quick": ["B 档这个价能招到吗？", "这版有什么风险？", "预算砍 10 万"]},
                                  "已拆到人")

    # 4 风险 / 会不会走人
    if re.search(r"风险|流失|走人|离职|稳不稳", low):
        res = build_plans(ctx) if ctx.get("positions") and ctx.get("city") else None
        if not res or not res.get("ok"):
            return api_ok({"intent": "risk", "reply": "先把城市和岗位补齐，我才能算流失盘子。",
                           "context": ctx, "quick": QUICK["positions"]}, "缺条件")
        a = res["variants"][0]
        exp = ((a["blocks"].get("risks") or {}).get("exposure") or {})
        bud = a["blocks"].get("budget") or {}
        rate = round(float(exp.get("annual_rate") or 0) * 100, 2)
        staff = int(ctx.get("employees") or 0)
        head = (f"按行业基线 {rate}% 估，这套编制预计一年走 {exp.get('expected_leavers_total')} 人；"
                if rate else "你没给在岗和离职数据，自有流失率算不出来；")
        own = float(bud.get("adjust") or 0) + float(bud.get("retain") or 0)
        reply = (head + (f"在岗 {staff} 人里，留人这手只覆盖 {a['roster']} 人、花 {own / 10000:.1f} 万。"
                         if staff else f"留人这手覆盖 {a['roster']} 人、花 {own / 10000:.1f} 万。"))
        pts = []
        if exp.get("notice"):
            pts.append(str(exp["notice"]))
        if staff and a["roster"] < staff:
            pts.append(f"没被覆盖的 {staff - a['roster']} 人一旦走，省下的招聘结余会被重置招聘成本吃掉。")
        return api_ok({"intent": "risk", "reply": reply, "points": pts[:2], "context": ctx,
                       "quick": ["留人名单怎么定？", "那如果不留人呢？"]}, "已说明风险")

    # 5 改条件：整句新需求优先，其次才是预算 / 岗位 / 职级 / 城市
    scene = _parse_scenario(text, ctx)
    if scene and (scene["city"] or scene["budget"]):
        base = {} if scene["fresh"] else dict(ctx)
        if scene["city"]:
            base["city"] = scene["city"]
        base["positions"] = scene["positions"]
        if scene["budget"]:
            base["budget"] = scene["budget"]
        if scene["employees"]:
            base["employees"] = scene["employees"]
        new_ctx = _clean_ctx(base)
        miss = [k for k in DECISIVE if not new_ctx.get(k)]
        if miss:
            q = _next_question(new_ctx)
            hint = "明白了：" + _spec_line(new_ctx) + "。" if new_ctx.get("positions") else ""
            return api_ok({"intent": "slot", "reply": hint + q["text"], "context": new_ctx,
                           "missing": _missing(new_ctx), "question": q, "quick": q["quick"]}, "继续补")
        res = build_plans(new_ctx)
        if not res.get("ok"):
            return api_ok({"intent": "plan", "reply": f"这版算不出来：{res.get('message')}",
                           "context": new_ctx, "quick": ["改回上一版条件"]}, "推演失败")
        a = res["variants"][0]
        if new_ctx.get("headcount_by_family"):
            tail = ""
        elif new_ctx.get("employees"):
            tail = " 只有总人数、没有各岗位族在岗分布，留人预算先按 0 计。"
        else:
            tail = " 没给在岗人数和分布，留人这块先按 0 计。"
        return api_ok({"intent": "plan",
                       "reply": f"明白了：{_spec_line(new_ctx)}。" + a["headline"] + tail,
                       "context": new_ctx,
                       "plans": {"variants": res["variants"], "checks": res["checks"],
                                 "errors": res.get("errors") or []},
                       "quick": ["B 为什么便宜？", "这版有什么风险？", "预算砍 20 万再算"]}, "已重算")

    # 5.4 一口气点了两个岗位但没说人数：问一句，别猜
    _fams2 = sorted(_families_in(text), key=lambda f: text.find(f) if f in text else 99)
    if (len(_fams2) >= 2 and re.search(r"招|要|配|补|同时|都", text)
            and not re.search(r"\d", text) and not _parse_budget(text)
            and not re.search(r"贵|便宜|为什么|风险|多少|吗|？|\?|比", text)):
        names = "、".join(_FAMILY_FULL.get(f, f) for f in _fams2[:4])
        ex = "、".join(f"{_FAMILY_FULL.get(f, f)} 2 人" for f in _fams2[:2])
        return api_ok({"intent": "slot",
                       "reply": f"{names}一起招，各招几个？说个数就行，比如“{ex}”。",
                       "context": ctx, "quick": [ex, "各自 1 人"]}, "问人数")

    patch = {}
    budget = _budget_patch(text, ctx)
    if budget:
        patch["budget"] = budget
    pos_edit = _parse_pos_edit(text, ctx)
    pos_note = ""
    if pos_edit == "empty":
        return api_ok({"intent": "slot", "reply": "全去掉就没有方案可算了。留一个岗位，或者说个新的，比如“只招后端 2 人”。",
                       "context": ctx, "quick": ["只招后端 2 人", "改回上一版条件"]}, "改不动")
    if isinstance(pos_edit, list) and pos_edit:
        patch["positions"] = pos_edit
    res_body = intake(text)
    ok, got, _ = unwrap_tool(res_body)
    if ok and isinstance(got, dict):
        patch = _merge(patch, _norm_ctx(got.get("context") or {}))
    changed = any(patch.get(k) not in (None, "", [], {}) for k in ("budget", "positions", "city", "employees"))

    if changed:
        first = not (ctx.get("city") and ctx.get("positions"))
        new_ctx = _clean_ctx(_merge(ctx, patch))
        # 说清楚“现在到底按什么在算”，以最终条件为准，不拿中间态糊人
        pos_note = "现在招 " + _pos_line(new_ctx) + "。" if (new_ctx.get("positions") and not first) else ""
        miss = [k for k in DECISIVE if not new_ctx.get(k)]
        if miss:
            q = _next_question(new_ctx)
            return api_ok({"intent": "slot", "reply": "记下了。" + q["text"], "context": new_ctx,
                           "missing": _missing(new_ctx), "question": q, "quick": q["quick"]}, "继续补")
        res = build_plans(new_ctx)
        if not res.get("ok"):
            return api_ok({"intent": "plan", "reply": f"这版算不出来：{res.get('message')}",
                           "context": new_ctx, "quick": ["改回上一版条件"]}, "推演失败")
        a = res["variants"][0]
        bonus = ""
        if "budget" in patch and ctx.get("city") and ctx.get("positions"):
            try:
                prev = build_plans(ctx)
                pv = (prev.get("variants") or [{}])[0]
                pb = (pv.get("blocks") or {}).get("budget") or {}
                nb = (a.get("blocks") or {}).get("budget") or {}
                po = float(pb.get("adjust") or 0) + float(pb.get("retain") or 0)
                no = float(nb.get("adjust") or 0) + float(nb.get("retain") or 0)
                if abs(po - no) >= 5000:
                    bonus = (f"\n招聘人数没动，先压留人：留人支出 {po / 10000:.1f} 万 → {no / 10000:.1f} 万，"
                             f"覆盖 {pv.get('roster') or 0} 人 → {a.get('roster') or 0} 人。")
            except Exception:
                bonus = ""
        return api_ok({"intent": "plan",
                       "reply": ("先按这个条件跑了一版。" if first else "改好了。") + a["headline"] + bonus
                                + (("\n" + pos_note) if pos_note and not first else ""),
                       "context": new_ctx,
                       "plans": {"variants": res["variants"], "checks": res["checks"],
                                 "errors": res.get("errors") or []},
                       "quick": ["B 为什么便宜？", "18 万哪来的？", "这版有什么风险？"]}, "已重算")

    # 5.5 规则一条都没命中，但句子里确实在说人/城市：让模型抽一层，抽不干净就当没这回事
    if ctx.get("city") or _families_in(text) or any(c and c in text for c in _city_names()):
        smart = _llm_parse(text, ctx)
        if smart:
            fresh = bool(smart.get("city")) and smart["city"] != ctx.get("city")
            base = {} if fresh else dict(ctx)
            if smart.get("city"):
                base["city"] = smart["city"]
            if smart["positions"]:
                base["positions"] = smart["positions"]
            if smart.get("budget"):
                base["budget"] = smart["budget"]
            if smart.get("employees"):
                base["employees"] = smart["employees"]
            new_ctx = _clean_ctx(base)
            if all(new_ctx.get(k) for k in DECISIVE) and new_ctx != ctx:
                res = build_plans(new_ctx)
                if res.get("ok"):
                    a = res["variants"][0]
                    tail = ("" if new_ctx.get("headcount_by_family") else
                            (" 只有总人数、没有各岗位族在岗分布，留人预算先按 0 计。"
                             if new_ctx.get("employees") else " 没给在岗人数和分布，留人这块先按 0 计。"))
                    return api_ok({"intent": "plan",
                                   "reply": f"我理解成：{_spec_line(new_ctx)}。" + a["headline"] + tail,
                                   "context": new_ctx,
                                   "plans": {"variants": res["variants"], "checks": res["checks"],
                                             "errors": res.get("errors") or []},
                                   "quick": ["B 为什么便宜？", "这版有什么风险？", "预算砍到 70 万"]},
                                  "已重算")

    # 6 其余一律走自由问答：模型能用就用模型，用不了退回“报现状 + 追问”
    if ctx.get("city") and ctx.get("positions"):
        res = build_plans(ctx)
        if res.get("ok"):
            ans = _llm_answer(text, ctx, res)
            if ans:
                return api_ok({"intent": "llm", "reply": ans["answer"], "points": ans["points"],
                               "context": ctx,
                               "plans": {"variants": res["variants"], "checks": res["checks"],
                                         "errors": res.get("errors") or []},
                               "quick": ["这版有什么风险？", "预算砍到 70 万", "怎么跟老板解释这版"]},
                              "模型回答")
            a = res["variants"][0]
            return api_ok({"intent": "plan",
                           "reply": a["headline"] + "\n这句我没接住，换个问法：问哪一档、改哪个数、要什么材料都行。",
                           "context": ctx,
                           "plans": {"variants": res["variants"], "checks": res["checks"],
                                     "errors": res.get("errors") or []},
                           "quick": ["B 为什么便宜？", "预算砍到 70 万", "这版有什么风险？"]}, "已重算")

    # 缺条件时只问一句，别一次抛四五个问题
    q = _next_question(ctx)
    if q["key"]:
        return api_ok({"intent": "slot", "reply": q["text"], "context": ctx,
                       "missing": _missing(ctx), "question": q, "quick": q["quick"]}, "继续补")
    res = build_plans(ctx)
    if res.get("ok"):
        a = res["variants"][0]
        return api_ok({"intent": "plan", "reply": a["headline"] + " 想改哪一项？预算、人数、职级都可以直接说。",
                       "context": ctx,
                       "plans": {"variants": res["variants"], "checks": res["checks"],
                                 "errors": res.get("errors") or []},
                       "quick": ["预算砍到 70 万", "B 为什么便宜？", "这版有什么风险？"]}, "已重算")
    return api_ok({"intent": "plan", "reply": f"算不出来：{res.get('message')}", "context": ctx,
                   "quick": ["改回上一版条件"]}, "推演失败")
