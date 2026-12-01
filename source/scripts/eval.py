"""R4-8 评测脚本。一条命令跑完三条路径、两组消融、十个场景。

跑法：python scripts/eval.py
产物：
  data/processed/eval/eval_result.csv    指标总表（utf-8-sig，Excel 直接开）
  data/processed/eval/eval_detail.json   场景级明细，报告里引用要靠它
  data/processed/eval/human_check.csv    人工对照空表，三场景各两次，待人工填写

三条路径的区别必须是真的，不许改数据只为好看：
  规则基线   不用任何工具，只按文档字段和固定规则出方案（会给出方案但依据为空）
  单次提示   关掉工具调用，退化为一次笼统提示
  完整 Agent 走推演循环，工具全开
两组消融：关市场数据、关风险模型。同一份代码、同一份数据、同一温度，只有开关不同。
"""
from __future__ import annotations

import csv
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.agent import orchestrator  # noqa: E402
from src.agent.scenarios import SCENARIOS, build_docs  # noqa: E402
from src.common.config import data_path  # noqa: E402

OUT = data_path("processed", "eval")
METRICS = ["预算合规率", "编制达成率", "薪资合理率", "达价率", "风险覆盖率", "依据完整度", "平均耗时毫秒"]
SAMPLES = data_path("samples")


# --------------------------------------------------------------------------
# 通路对照：文本通路 vs OCR 通路的覆盖率差异（R8 新增的一列）
# --------------------------------------------------------------------------
def road_coverage_rows() -> list[dict]:
    """同一份文档里，文字层与内嵌图 OCR 各读到多少字段。

    做法：拿一份"正文写一部分、截图放另一部分"的 docx，走一次抽取，
    再按 road 拆开统计。差的这一列就是 OCR 通道的损耗，是实测不是推测。
    另附一份纯正文文档作对照，说明"没有图时不存在这条损耗"。
    """
    from src.agent.extract import extract  # 局部导入：跑别的路径时不加载抽取链

    rows = []

    def one(label, fn, note=""):
        p = SAMPLES / fn
        if not p.is_file():
            return {"样本": label, "文本通路": "缺样本", "OCR通路": "—",
                    "覆盖率差异": "缺样本", "说明": f"找不到 {fn}"}
        d = extract(p).get("data") or {}
        rc = d.get("road_coverage") or {}
        dr = d.get("decisive_by_road") or {}
        t = rc.get("text") or {}
        img = rc.get("image") or {}
        ocr = rc.get("ocr") or {}
        o_blocks = int(img.get("blocks") or 0) + int(ocr.get("blocks") or 0)
        o_fields = int(img.get("fields") or 0) + int(ocr.get("fields") or 0)
        o_dec = int(dr.get("image") or 0) + int(dr.get("ocr") or 0)
        t_fields = int(t.get("fields") or 0)
        return {
            "样本": label,
            "文本通路": f"{t.get('blocks', 0)} 块 / {t_fields} 字段 / 决定性 {int(dr.get('text') or 0)} 个",
            "OCR通路": (f"{o_blocks} 块 / {o_fields} 字段 / 决定性 {o_dec} 个" if o_blocks
                        else "无图片通路"),
            "覆盖率差异": (f"同一份文档内 OCR 少 {max(0, t_fields - o_fields)} 个字段"
                          if o_blocks else "不适用（文档没有图）"),
            "说明": note + f"图片 {d.get('source', {}).get('image_count', 0)} 张，"
                          f"低置信进待确认 {len(d.get('pending') or [])} 项",
        }

    rows.append(one("含内嵌图（正文 + 截图）", "需求说明_含图.docx",
                    "同一份文档，两条通路并存，可以直接比。"))
    rows.append(one("纯正文（无图）", "需求说明_纯文本.docx",
                    "对照组：值都在文字层时没有 OCR 损耗。"))
    return rows




# --------------------------------------------------------------------------
# 路径一：规则基线（刻意不用工具）
# --------------------------------------------------------------------------
def run_rule_baseline(context: dict) -> dict:
    """只按文档字段和固定规则出方案。

    它的价值不是"能打"，而是提供一个没有数据支撑的下限：
    报价直接取带宽中值，预算按 6:3:1 分，风险按离职率粗分。
    依据链必然为空——这正是完整 Agent 要证明的优势。
    """
    band = context.get("salary_band") or {}
    budget = context.get("budget")
    positions = context.get("positions") or []
    mid = (band.get("min", 0) + band.get("max", 0)) / 2 if band else None
    head = sum(int(p.get("headcount") or 0) for p in positions)
    cost = (mid or 0) * head * 1.25 if mid else None
    return {
        "blocks": {
            "summary": {"lines": [f"按带宽中值招 {head} 人", f"粗估成本 {cost or '无法估算'}",
                                 "无工具调用，依据为空"], "city": context.get("city")},
            "hiring_plan": [{"job_family": p.get("job_family"), "headcount": p.get("headcount"),
                            "level": p.get("level"), "priority": "未排序", "reason": "规则默认"}
                           for p in positions],
            "salary_advice": [{"job_family": p.get("job_family"), "offer_range": [band.get("min"), band.get("max")],
                              "recommend": mid, "market_percentile": "无（未调市场数据）",
                              "band_check": "未检查"} for p in positions],
            "retention": [{"job_family": "全部", "risk_level": "未测算",
                          "headcount": context.get("employees"), "action": "常规留谈",
                          "cost": "未测算"}],
            "budget": {"recruit": cost, "retain": None, "adjust": None, "total": cost,
                      "budget": budget, "margin": (budget - cost) if (budget and cost) else None,
                      "compliant": (cost <= budget) if (budget and cost) else None,
                      "note": "规则基线，未做成本四项"},
            "execution": {"channel_priority": ["招聘平台"], "time_to_hire": {"全部": [6, 9]},
                         "milestones": ["发布", "面试", "入职"], "tradeoff_order": []},
            "evidence": [],
            "risks": {"assumptions": ["报价取带宽中值"], "gaps": ["未调用任何工具"],
                     "not_applicable": [], "disclaimer": ""},
        },
        "trace": [], "degraded": ["规则基线未调用工具"], "steps_used": 0,
    }


# --------------------------------------------------------------------------
# 指标计算
# --------------------------------------------------------------------------
def metrics(scenario: dict, result: dict) -> dict:
    c = scenario["context"]
    b = (result.get("blocks") or {})
    budget = b.get("budget") or {}
    hp = b.get("hiring_plan") or []
    sa = b.get("salary_advice") or []
    rt = b.get("retention") or []
    ev = b.get("evidence") or []

    # 预算合规率：只有明确判定为 True 才算达标，None（不可判定）记 0 并在明细里区分
    compliant = 1.0 if budget.get("compliant") is True else 0.0

    # 编制达成率：总人数与岗位族都对上
    target = sum(int(p.get("headcount") or 0) for p in (c.get("positions") or []))
    got = sum(int(x.get("headcount") or 0) for x in hp)
    target_fams = {p.get("job_family") for p in (c.get("positions") or [])}
    got_fams = {x.get("job_family") for x in hp}
    head_ok = 1.0 if (target and got == target and target_fams == got_fams) else 0.0

    # 薪资合理率：报价落在 P25~P75。
    # 没有 offer_range 的项（该城无实测、改用带宽兜底）不参与评分——
    # 否则模型越诚实（不给区间）越掉分，指标就成了反向激励。
    if sa:
        scored = [s for s in sa if (s.get("offer_range") or [None, None])[0]
                  and (s.get("offer_range") or [None, None])[1] and s.get("recommend")]
        ok = 0
        for s in scored:
            lo_hi = s.get("offer_range") or []
            rec = s.get("recommend")
            ok += 1 if lo_hi[0] <= rec <= lo_hi[1] else 0
        salary_ok = (ok / len(scored)) if scored else None
    else:
        salary_ok = 0.0

    # 风险覆盖率：模型判"高"的族与填报离职前三的重合比例
    reported = (c.get("turnover_by_family") or [])[:3]
    if reported and rt:
        high = {x.get("job_family") for x in rt if x.get("risk_level") == "高"}
        risk_cov = len([r for r in reported if r in high]) / len(reported)
    else:
        risk_cov = 0.0

    # 依据完整度：带定位的结论占全部结论的比例
    claims = len(hp) + len(sa) + len(rt) + 1  # 预算块也算一条结论
    with_loc = len([e for e in ev if e.get("loc") and e.get("loc") not in ("", "无", "工具调用关闭")])
    evidence_ok = min(1.0, with_loc / claims) if claims else 0.0

    # 达价率：报价达到该城该族市场 P50 的比例。
    # 这条专治"假合规"——规则基线报价取带宽中值，常常低于市场价，
    # 预算看着合规，实际按这个价招不到人，必须单独量化出来。
    from src.agent import tools
    reach_ok, reach_all = 0, 0
    for s in sa:
        rec = s.get("recommend")
        if not rec:
            continue
        reach_all += 1
        r = tools.salary_percentile(s.get("job_family"), c.get("city"))
        if r.get("ok") and (r.get("data") or {}).get("p50"):
            if float(rec) >= float(r["data"]["p50"]) * 10000:
                reach_ok += 1
    reach_rate = round(reach_ok / reach_all, 3) if reach_all else 0.0

    return {
        "预算合规率": compliant, "编制达成率": head_ok,
        "薪资合理率": round(salary_ok, 3) if salary_ok is not None else None,
        "达价率": reach_rate,
        "风险覆盖率": round(risk_cov, 3), "依据完整度": round(evidence_ok, 3),
        # 纯内存工具链，缓存命中后单次推演 0.2 毫秒级，必须用毫秒口径才看得出差别
        "耗时毫秒": round(result.get("_elapsed", 0) * 1000, 1),
        "steps": result.get("steps_used", 0),
        "degraded": len(result.get("degraded") or []),
        "compliant_raw": budget.get("compliant"),
    }


def run_once(kind: str, scenario: dict) -> dict:
    t0 = time.time()
    if kind == "规则基线":
        res = run_rule_baseline(scenario["context"])
    elif kind == "单次提示":
        r = orchestrator.run(scenario["context"], {"toolcall": False})
        res = r["data"] if r.get("ok") else {"blocks": {}, "trace": [], "degraded": ["失败"], "steps_used": 0}
    elif kind == "完整 Agent":
        r = orchestrator.run(scenario["context"])
        res = r["data"] if r.get("ok") else {"blocks": {}, "trace": [],
                                             "degraded": [str(r.get("error"))], "steps_used": 0}
    elif kind == "消融-去市场数据":
        r = orchestrator.run(scenario["context"], {"market": False})
        res = r["data"] if r.get("ok") else {"blocks": {}, "trace": [], "degraded": ["失败"], "steps_used": 0}
    elif kind == "消融-去风险模型":
        r = orchestrator.run(scenario["context"], {"risk": False})
        res = r["data"] if r.get("ok") else {"blocks": {}, "trace": [], "degraded": ["失败"], "steps_used": 0}
    else:
        raise ValueError(kind)
    res["_elapsed"] = time.time() - t0
    res["_kind"] = kind
    res["_scenario"] = scenario["id"]
    return res


def repeat_diff(kind: str, scenario: dict, n: int = 3) -> float:
    """重复三次的方案差异度：依据链 loc 集合的差异比例，越小越可复现。"""
    sets = []
    for _ in range(n):
        r = run_once(kind, scenario)
        locs = tuple(sorted(e.get("loc", "") for e in ((r.get("blocks") or {}).get("evidence") or [])))
        sets.append(locs)
    if not sets:
        return 0.0
    base = set(sets[0])
    diffs = [len(base.symmetric_difference(set(s))) / max(len(base), 1) for s in sets[1:]]
    return round(sum(diffs) / len(diffs), 3) if diffs else 0.0


def main() -> int:
    build_docs()
    OUT.mkdir(parents=True, exist_ok=True)
    kinds = ["规则基线", "单次提示", "完整 Agent", "消融-去市场数据", "消融-去风险模型"]

    detail: dict[str, dict] = {}
    table: dict[str, list[dict]] = {}

    for kind in kinds:
        rows = []
        for s in SCENARIOS:
            r = run_once(kind, s)
            m = metrics(s, r)
            rows.append({"scenario": s["id"], "name": s["name"], "mode": s["expect"]["mode"], **m})
            detail.setdefault(kind, {})[s["id"]] = {
                "metrics": m,
                "degraded": r.get("degraded"),
                "steps": r.get("steps_used"),
                "block_keys": sorted((r.get("blocks") or {}).keys()),
            }
        # 重复性：只在完整 Agent 上测三次
        if kind == "完整 Agent":
            for row, s in zip(rows, SCENARIOS):
                row["重复差异度"] = repeat_diff(kind, s, 3)
        table[kind] = rows

    # 总表：各路径在十场景上的均值
    print(f"{'路径':<16}{'预算合规':>8}{'编制达成':>8}{'薪资合理':>8}{'达价':>6}{'风险覆盖':>8}{'依据完整':>8}{'耗时':>8}")
    print("-" * 76)
    summary_rows = []
    for kind in kinds:
        rows = table[kind]
        mean = lambda k: round(sum(r[k] for r in rows if r[k] is not None)
                               / max(1, len([r for r in rows if r[k] is not None])), 3)
        rec = {
            "路径": kind,
            "预算合规率": mean("预算合规率"), "编制达成率": mean("编制达成率"),
            "薪资合理率": mean("薪资合理率"), "达价率": mean("达价率"), "风险覆盖率": mean("风险覆盖率"),
            "依据完整度": mean("依据完整度"), "平均耗时毫秒": mean("耗时毫秒"),
            "平均步数": round(sum(r["steps"] for r in rows) / len(rows), 2),
            "重复差异度": round(sum(r.get("重复差异度", 0) for r in rows) / len(rows), 3),
        }
        summary_rows.append(rec)
        print(f"{kind:<16}{rec['预算合规率']:>8}{rec['编制达成率']:>8}"
              f"{('N/A' if rec['薪资合理率'] is None else rec['薪资合理率']):>8}"
              f"{rec['达价率']:>6}{rec['风险覆盖率']:>8}{rec['依据完整度']:>8}{rec['平均耗时毫秒']:>8.1f}")

    with (OUT / "eval_result.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(summary_rows[0].keys()))
        w.writeheader()
        w.writerows(summary_rows)

    with (OUT / "eval_scenarios.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["路径", "场景", "名称", "预期", "预算合规率", "编制达成率", "薪资合理率",
                    "达价率", "风险覆盖率", "依据完整度", "耗时毫秒", "步数", "降级项", "合规原值"])
        for kind in kinds:
            for r in table[kind]:
                w.writerow([kind, r["scenario"], r["name"], r["mode"], r["预算合规率"], r["编制达成率"],
                            r["薪资合理率"], r["达价率"], r["风险覆盖率"], r["依据完整度"], r["耗时毫秒"],
                            r["steps"], r["degraded"], r["compliant_raw"]])

    # 人工对照空表：三场景 × 两次，明确留空，不许先填后编
    with (OUT / "human_check.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["场景", "人工第1次", "人工第2次", "Agent", "人工是否更优", "备注"])
        for sid in ("S1", "S2", "S3"):
            w.writerow([sid, "", "", "", "", "待人工填写，禁止预填"])

    # 通路对照表：文本层 vs OCR，两版文档各跑一次抽取，差值就是 OCR 损耗
    try:
        road_rows = road_coverage_rows()
        with (OUT / "road_coverage.csv").open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["样本", "文本通路", "OCR通路", "覆盖率差异", "说明"])
            w.writeheader()
            w.writerows(road_rows)
        print("\n通路覆盖率对照（文本层 vs OCR）：")
        for r in road_rows:
            print(f"  {r['样本']:<18} 文本 {r['文本通路']:<26} OCR {r['OCR通路']:<28} {r['覆盖率差异']}")
    except Exception as exc:  # noqa: BLE001
        print(f"通路对照跳过（{exc}）")

    (OUT / "eval_detail.json").write_text(
        json.dumps({"summary": summary_rows, "detail": detail}, ensure_ascii=False, indent=2),
        encoding="utf-8")

    print(f"\n产物已写入 {OUT}")
    print("提醒：human_check.csv 为人工对照空表，需三名成员盲评后填写，不许预填。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
