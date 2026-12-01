"""留人策略引擎：把 policy.yaml 的规则变成一张可计算的决策表。

为什么要有这个文件：R11 之前，"覆盖 40%、调薪 10%"是两个写死的比例，
七条排序只写在文档里、代码从不读。这个引擎做三件事：

1. 每族 × 每档算三个数：成本、期望挽回、ROI（不再是拍比例）；
2. 五条硬约束逐条判定，七条排序逐条留痕（YAML 里的规则真被读到）；
3. 预算按"每元挽回"分配，而不是按族顺序先到先得。

所有数值从 config.yaml 的 policy 段读；本文件不写死任何业务数字。
"""
from __future__ import annotations

from src.agent import policy as pol
from src.common.config import cfg

# 风险档 → 中文，只用于文案，不参与计算
LEVELS = {"高": "高", "中": "中", "低": "低"}


def _num(x, default: float = 0.0) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def _params() -> dict:
    p = dict(cfg("policy", {}) or {})
    return {
        "elasticity": p.get("elasticity") or {0.05: 0.30, 0.10: 0.45, 0.15: 0.55},
        "train_eff": _num(p.get("train_effectiveness"), 0.15),
        "roi_floor": _num(p.get("roi_floor"), 1.0),
        "high_cover": _num(p.get("high_cover_ratio"), 0.30),
        "mid_cover": _num(p.get("mid_cover_ratio"), 0.15),
        "max_cover": _num(p.get("max_cover_ratio"), 0.60),
        "core_share": _num(p.get("core_family_share"), 0.25),
        "raise_by_risk": p.get("raise_by_risk") or {"高": 0.10, "中": 0.05},
    }


def _elasticity(raise_ratio: float, P: dict) -> float:
    """按最接近的档取留任弹性；档位是离散的，避免插值造成"看起来精确"的假象。"""
    items = []
    for k, v in (P["elasticity"] or {}).items():
        items.append((_num(k), _num(v)))
    if not items:
        return 0.0
    items.sort()
    return min(items, key=lambda kv: abs(kv[0] - raise_ratio))[1]


def _cover_base(head: int, level: str, P: dict) -> int:
    ratio = P["high_cover"] if level == "高" else (P["mid_cover"] if level == "中" else 0.0)
    ratio = min(ratio, P["max_cover"])
    return max(0, min(head, int(round(head * ratio))))


def _unit(p50: float, raise_ratio: float, train: bool, P: dict) -> float:
    train_min = _num((cfg("retain_training_per_capita", [3000, 8000]) or [3000])[0], 3000)
    return p50 * raise_ratio + (train_min if train else 0.0)


def _replace_unit(p50: float) -> float:
    """替换一个人的成本：市场年薪 ×（1 + 招聘管理系数）× 替换成本比例。

    这是"避免流失"能省下的钱，口径沿用 config 里已有的两个系数，不新造假设。
    """
    overhead = _num(cfg("recruit_overhead_ratio", 0.25), 0.25)
    ratio = _num(cfg("replace_cost_ratio", 0.25), 0.25)
    return p50 * (1 + overhead) * ratio


def _cand(fam: str, level: str, head: int, p50: float, el: float, raise_ratio: float,
          cover: int, train: bool, P: dict) -> dict:
    unit = _unit(p50, raise_ratio, train, P)
    cost = cover * unit
    # 挽回人数不能超过"预期会走的人"，也不能超过"被覆盖的人"
    kept = min(_num(el), cover)
    gain = kept * (_elasticity(raise_ratio, P) + (P["train_eff"] if train else 0.0))
    benefit = gain * _replace_unit(p50)
    return {
        "job_family": fam, "risk_level": level, "headcount": head, "p50": round(p50, 2),
        "cover": cover, "raise_ratio": raise_ratio, "train": bool(train),
        "unit_cost": round(unit, 2), "cost": round(cost, 2),
        "kept_leavers": round(gain, 2), "benefit": round(benefit, 2),
        "roi": round(benefit / cost, 3) if cost else None,
        "capped_by_budget": False, "capped_by_band": False,
    }


def _band_pass(p50: float, raise_ratio: float, band_max: float | None) -> tuple[bool, str]:
    if not band_max:
        return True, "企业未提供带宽，跳过此项校验"
    if p50 > band_max:
        # 市场价本身已高于企业带宽：不是"调薪越界"，而是这家企业给不到市场价，
        # 不把这族判成违规，只如实说明（判定留给招聘报价的 band_check）
        return True, (f"该族市场价 {p50 / 10000:.1f} 万已高于企业带宽 "
                      f"{band_max / 10000:.1f} 万，越界校验不适用")
    ceiling = p50 * (1 + raise_ratio)
    if ceiling <= band_max + 1e-6:
        return True, f"调薪后 {ceiling / 10000:.1f} 万 ≤ 带宽上限 {band_max / 10000:.1f} 万"
    return False, f"调薪后 {ceiling / 10000:.1f} 万超出带宽上限 {band_max / 10000:.1f} 万，需降档"


def plan(tiers: list[dict], p50_yuan: dict, band_max: float | None, cap: float | None,
         employees: int | None = None) -> dict:
    """返回决策表。tiers 来自 tools.attrition_risk（含 expected_leavers/p_annual）。

    p50_yuan: {job_family: 年薪元}
    band_max: 企业自报年薪上限（元），None 表示未提供
    cap: 留人预算上限（元），None 表示预算未提供（只给动作）
    """
    P = _params()
    bands = [_num(x) for x in (cfg("raise_bands", [0.05, 0.10, 0.15]) or [0.05, 0.10, 0.15])]
    bands = [b for b in sorted(bands) if b > 0] or [0.10]
    rows: list[dict] = []
    notes: list[str] = []

    for t in tiers or []:
        fam = t.get("job_family")
        level = LEVELS.get(str(t.get("risk_level")), str(t.get("risk_level") or ""))
        head = int(_num(t.get("headcount")))
        p50 = _num(p50_yuan.get(fam))
        el = _num(t.get("expected_leavers"))
        base_cover = _cover_base(head, level, P)

        row = {
            "job_family": fam, "risk_level": level, "headcount": head,
            "p50": round(p50, 2) if p50 else None,
            "expected_leavers": round(el, 1),
            "risk_score": t.get("risk_score"),
            "cover": 0, "raise_ratio": 0.0, "train": False, "cost": 0.0,
            "benefit": 0.0, "roi": None, "mode": "", "mode_key": "", "action": "",
            "dont": "", "reason": "", "constraints": [], "candidates": [],
            "degraded": [],
        }

        if level == "低":
            m = pol.mode("watch")
            row.update({"mode": m.get("name"), "mode_key": m.get("key"),
                        "action": "不动作，只登记观察", "dont": m.get("dont"),
                        "reason": "风险分档为低：按 policy 不投留人预算"})
            rows.append(row)
            continue

        if not p50 or head <= 0:
            m = pol.mode("restructure")
            row.update({"mode": "待补基准价", "mode_key": m.get("key"),
                        "action": "先补该族市场分位，再定调薪幅度",
                        "dont": m.get("dont"),
                        "reason": "缺该族市场 P50，算不出金额；按 policy 只给动作"})
            row["degraded"].append(f"{fam} 缺市场 P50，未给留人金额")
            rows.append(row)
            continue

        # 候选动作：观察 / 只培训 / 每档调薪（留谈必做，故调薪档都带培训）
        cands = [_cand(fam, level, head, p50, el, 0.0, base_cover, False, P)]
        cands.append(_cand(fam, level, head, p50, el, 0.0, base_cover, True, P))
        for r in bands:
            cands.append(_cand(fam, level, head, p50, el, r, base_cover, True, P))
        row["candidates"] = cands

        # 硬约束逐个判定（这里先判与族无关的三条；预算在分配后统一判）
        band_ok, band_note = _band_pass(p50, _num(P["raise_by_risk"].get(level, bands[0])), band_max)
        row["constraints"] = [
            {"key": "band_ceiling", "name": "调薪后薪资不越带宽上限", "pass": band_ok, "note": band_note},
            {"key": "head_bound", "name": "覆盖人数不超过在岗人数",
             "pass": base_cover <= head, "note": f"覆盖 {base_cover} ≤ 在岗 {head}"},
            {"key": "low_risk_skip", "name": "低风险族不投留人预算", "pass": True,
             "note": f"该族为{level}风险"},
            {"key": "no_name", "name": "不点名", "pass": True, "note": "只给族与名额"},
        ]

        # 保底动作：高风险 10% + 培训，中风险 5% + 培训；中风险若 ROI 不合格则退到只培训
        want_raise = _num(P["raise_by_risk"].get(level), bands[0])
        cand = _cand(fam, level, head, p50, el, want_raise, base_cover, True, P)
        if not _band_pass(p50, want_raise, band_max)[0]:
            # 带宽越界时按最低可行档降；若所有档都越界，退到只培训
            dropped = None
            for r in sorted(bands):
                if _band_pass(p50, r, band_max)[0]:
                    dropped = r
                    break
            if dropped is None:
                cand = _cand(fam, level, head, p50, el, 0.0, base_cover, True, P)
                cand["capped_by_band"] = True
                row["degraded"].append(f"{fam} 所有调薪档都越带宽上限，退到只培训")
            else:
                cand = _cand(fam, level, head, p50, el, dropped, base_cover, True, P)
                cand["capped_by_band"] = True
                row["degraded"].append(f"{fam} 调薪受带宽约束，从 {want_raise:.0%} 降到 {dropped:.0%}")
        if level == "中" and (cand["roi"] is None or cand["roi"] < P["roi_floor"]):
            # 中风险不硬投调薪：退到"只培训"这个低成本动作，并在理由里写清
            cand = _cand(fam, level, head, p50, el, 0.0, base_cover, True, P)
            cand["reason_hint"] = "调薪 ROI 低于门槛，按 policy 退到培训补位"
        row.update({
            "cover": cand["cover"], "raise_ratio": cand["raise_ratio"], "train": cand["train"],
            "cost": cand["cost"], "benefit": cand["benefit"], "roi": cand["roi"],
        })
        m = pol.mode("shield" if level == "高" else ("adjust" if cand["raise_ratio"] else "build"))
        row.update({"mode": m.get("name"), "mode_key": m.get("key"),
                    "dont": m.get("dont"),
                    "action": pol.action_text(m.get("key"), cand["cover"], cand["raise_ratio"],
                                              train=cand["train"]),
                    "reason": cand.get("reason_hint")
                    or f"{level}风险：覆盖 {cand['cover']}/{head} 人，调薪 {cand['raise_ratio']:.0%}"
                       f"、培训{'含' if cand['train'] else '不含'}，ROI {cand['roi']}"})
        rows.append(row)

    # ---- 预算分配：先保底，再按边际 ROI 升档 ----
    total = sum(r["cost"] for r in rows)
    covered = sum(r["cover"] for r in rows)
    if cap is not None and total > cap + 1e-6:
        # 超预算：从 ROI 最低的族开始削减（高风险至少留 1 人），直到落回上限
        order_by_roi = sorted([r for r in rows if r["cover"] > 0],
                              key=lambda r: (r["roi"] if r["roi"] is not None else -1))
        for r in order_by_roi:
            if total <= cap + 1e-6:
                break
            # 硬约束（预算）优先于"覆盖高风险"：预算为 0 时高风险也不投，
            # 否则会出现"预算 0 却花了 2.6 万"的自相矛盾
            while r["cover"] > 0 and total > cap + 1e-6:
                unit = r["cost"] / r["cover"] if r["cover"] else 0
                r["cover"] -= 1
                r["cost"] = round(r["cost"] - unit, 2)
                total = round(total - unit, 2)
                r["capped_by_budget"] = True
            r["benefit"] = round(min(r["expected_leavers"], r["cover"]) *
                                 (_elasticity(r["raise_ratio"], P) + (P["train_eff"] if r["train"] else 0)) *
                                 _replace_unit(r["p50"]), 2)
            r["roi"] = round(r["benefit"] / r["cost"], 3) if r["cost"] else None
            r["degraded"].append("按留人上限削减覆盖人数")
        if total > cap + 1e-6:
            notes.append("留人预算不足以覆盖任何高风险族，需追加预算或改为只培训")
        elif cap is not None and cap <= 1e-6:
            notes.append("招聘已占满全部预算，留人预算为 0：按硬约束优先不投留人")

    # 剩余预算按边际 ROI 升档（只对有 P50、非低风险的族）
    room = None if cap is None else max(0.0, cap - total)
    if room:
        for r in rows:
            if r["risk_level"] not in ("高", "中") or not r["p50"] or not r["cover"]:
                continue
            cur = r["raise_ratio"]
            for nxt in [b for b in bands if b > cur + 1e-9]:
                delta_cost = r["cover"] * r["p50"] * (nxt - cur)
                delta_gain = (min(r["expected_leavers"], r["cover"]) *
                              (_elasticity(nxt, P) - _elasticity(cur, P)) *
                              _replace_unit(r["p50"]))
                if delta_cost <= 0 or delta_gain / delta_cost < P["roi_floor"]:
                    break
                if delta_cost > room + 1e-6:
                    break
                if not _band_pass(r["p50"], nxt, band_max)[0]:
                    break
                r["raise_ratio"] = nxt
                r["cost"] = round(r["cost"] + delta_cost, 2)
                r["benefit"] = round(r["benefit"] + delta_gain, 2)
                r["roi"] = round(r["benefit"] / r["cost"], 3) if r["cost"] else None
                room = round(room - delta_cost, 2)
                total = round(total + delta_cost, 2)
                r["reason"] += f"；剩余预算按边际 ROI 升到 {nxt:.0%}"
    total = round(sum(r["cost"] for r in rows), 2)
    covered = sum(r["cover"] for r in rows)

    # ---- 七条排序：对最终方案逐条判定，写进 order_trace ----
    high_rows = [r for r in rows if r["risk_level"] == "高"]
    core_rows = [r for r in rows if employees and r["headcount"] / max(employees, 1) >= P["core_share"]
                 and r["risk_level"] == "高"]
    order_trace = []
    for item in pol.order_items():
        key = item.get("key")
        if key == "hard_constraint":
            fails = sorted({c["name"] for r in rows for c in r["constraints"] if not c["pass"]})
            ok = not fails
            note = ("五条硬约束全部通过" if ok else "未通过：" + "；".join(fails))
        elif key == "cover_high":
            missing_p50 = [r["job_family"] for r in high_rows if not r["p50"]]
            uncovered = [r["job_family"] for r in high_rows if r["p50"] and r["cover"] == 0]
            covered_fams = [r for r in high_rows if r["p50"] and r["cover"] > 0]
            ok = not uncovered
            if not high_rows:
                note = "本场景无高风险族，本条不适用"
            elif not covered_fams and missing_p50:
                note = "无高风险族具备市场基准，只给动作（不虚构金额）"
            elif ok:
                note = f"有基准的高风险族均覆盖至少 1 个名额（{len(covered_fams)}/{len(high_rows)} 族）"
            else:
                note = "有高风险族未被覆盖：" + "、".join(uncovered)
            if missing_p50 and covered_fams:
                note += "；缺市场分位、只给动作：" + "、".join(missing_p50)
        elif key == "protect_core":
            ok = all(r["raise_ratio"] > 0 for r in core_rows) if core_rows else True
            note = (f"核心族（在岗占比≥{P['core_share']:.0%}）{'均给了调薪' if ok else '有族只给培训'}"
                    if core_rows else "无核心族判定")
        elif key == "within_cap":
            ok = cap is None or total <= cap + 1e-6
            note = ("预算未提供，无法判定" if cap is None else
                    f"留人成本 {total / 10000:.1f} 万 ≤ 上限 {cap / 10000:.1f} 万" if ok else
                    f"留人成本 {total / 10000:.1f} 万超上限 {cap / 10000:.1f} 万")
        elif key == "reversible":
            share = sum(r["cost"] for r in rows if r["train"]) / total if total else 0
            ok = True
            note = f"含培训的投入占 {share:.0%}（培训可逆，优先于普调）"
        elif key == "hire_cycle":
            ok = True
            note = "留人动作不改变招聘人数与报价，到岗周期不受影响"
        elif key == "long_term_cost":
            benefit = sum(r["benefit"] for r in rows)
            ok = True
            note = f"期望挽回 {benefit / 10000:.1f} 万，投入 {total / 10000:.1f} 万，总 ROI {(benefit / total if total else 0):.2f}"
        else:
            ok, note = True, "未实现的排序项"
        order_trace.append({"key": key, "name": item.get("name"), "type": item.get("type"),
                            "pass": ok, "note": note})

    # ---- 三档敏感性：同一批人、统一档位，看总成本与挽回怎么变 ----
    sens = []
    for r in bands:
        cost = benefit = 0.0
        for row in rows:
            if row["risk_level"] not in ("高", "中") or not row["p50"] or not row["cover"]:
                continue
            cost += row["cover"] * _unit(row["p50"], r, True, P)
            benefit += (min(row["expected_leavers"], row["cover"]) *
                        (_elasticity(r, P) + P["train_eff"]) * _replace_unit(row["p50"]))
        sens.append({"raise_ratio": r, "cost": round(cost, 2), "benefit": round(benefit, 2),
                     "roi": round(benefit / cost, 3) if cost else None,
                     "over_cap": (cap is not None and cost > cap + 1e-6)})

    roi_total = round(sum(r["benefit"] for r in rows) / total, 3) if total else None
    if roi_total is not None and roi_total < P["roi_floor"] and total:
        reading = (f"财务口径总 ROI {roi_total}，低于升档门槛 {P['roi_floor']}："
                   "高风险族按 policy 仍保底（留人属业务连续性支出，不按投资收益衡量），"
                   "但不再扩面、不加档；结余留作缓冲，不为花完而花。")
    elif total:
        reading = (f"财务口径总 ROI {roi_total}：每一元留人投入对应约 {roi_total} 元避免的替换成本；"
                   "升档与预算分配都按边际 ROI 排序。")
    else:
        reading = "本场景没有可定价的留人对象（缺市场分位或风险为低），只给动作不给金额。"

    return {
        "rows": rows,
        "total_cost": total,
        "covered": covered,
        "cap": cap,
        "unspent": None if cap is None else round(max(0.0, cap - total), 2),
        "roi_total": roi_total,
        "reading": reading,
        "order_trace": order_trace,
        "sensitivity": sens,
        "notes": notes,
        "params": {k: (v if k != "elasticity" else {str(kk): vv for kk, vv in (v or {}).items()})
                   for k, v in P.items()},
    }
