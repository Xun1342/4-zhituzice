# -*- coding: utf-8 -*-
"""策略校验：十个场景逐个跑推演，断言留人策略的硬约束与排序规则真的生效。

这不是"看输出像不像"，是把 policy.yaml 里写的规则落成可执行的断言：
1 成本不超留人上限；2 覆盖不超在岗；3 低风险不投钱；4 调薪档只能在 config 的档位里；
5 调薪后薪资不越带宽（市场价已高于带宽时跳过）；6 高风险族（有基准价）必须覆盖；
7 同一输入两次结果完全一致；8 敏感性的成本随档位单调上升。

用法：python scripts/policy_check.py      退出码 0 表示全过
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.agent import orchestrator  # noqa: E402
from src.agent.scenarios import SCENARIOS  # noqa: E402
from src.common.config import cfg  # noqa: E402


def _bands() -> list[float]:
    return sorted(float(x) for x in (cfg("raise_bands", [0.05, 0.10, 0.15]) or []))


def check_scene(s: dict, bands: list[float]) -> list[str]:
    bad: list[str] = []
    ctx = s["context"]
    res = orchestrator.run(ctx, {})
    if not res.get("ok"):
        return [f"{s['id']} 推演失败：{(res.get('error') or {}).get('message')}"]
    st = (res["data"]["blocks"] or {}).get("strategy") or {}
    rows = st.get("rows") or []
    cap = st.get("cap")
    band_max = float((ctx.get("salary_band") or {}).get("max") or 0) or None
    total = sum(float(r.get("cost") or 0) for r in rows)

    if cap is not None and total > float(cap) + 1e-6:
        bad.append(f"成本 {total / 10000:.1f} 万 超上限 {float(cap) / 10000:.1f} 万")
    for r in rows:
        fam = r.get("job_family")
        head = int(r.get("headcount") or 0)
        cover = int(r.get("cover") or 0)
        if cover > head:
            bad.append(f"{fam} 覆盖 {cover} > 在岗 {head}")
        if r.get("risk_level") == "低" and float(r.get("cost") or 0) > 1e-6:
            bad.append(f"{fam} 低风险却投了 {r.get('cost')}")
        rr = float(r.get("raise_ratio") or 0)
        if rr and not any(abs(rr - b) < 1e-9 for b in bands):
            bad.append(f"{fam} 调薪档 {rr} 不在 config 档位 {bands}")
        p50 = float(r.get("p50") or 0)
        if p50 and band_max and p50 <= band_max:
            if p50 * (1 + rr) > band_max + 1e-6:
                bad.append(f"{fam} 调薪后 {p50 * (1 + rr) / 1e4:.1f} 万 越带宽上限 {band_max / 1e4:.1f} 万")
        if r.get("risk_level") == "高" and p50 and cover == 0:
            # 预算全被招聘占满（或不足一人成本）时，硬约束优先于覆盖，不算违规
            unit = p50 * (rr or 0.10) + 3000
            if cap is None or float(cap) >= unit - 1e-6:
                bad.append(f"{fam} 高风险且有基准价，却未被覆盖")

    # 无在岗/无风险输入的场景（S9/S10）：strategy 允许为空，只要求有说明
    if not rows:
        if not st.get("reading"):
            bad.append("空策略表缺少说明（reading）")
        return bad

    # 确定性：同输入再跑一次，策略表逐字相等
    res2 = orchestrator.run(ctx, {})
    st2 = (res2["data"]["blocks"] or {}).get("strategy") or {}
    if json.dumps(st, sort_keys=True, ensure_ascii=False) != json.dumps(st2, sort_keys=True, ensure_ascii=False):
        bad.append("同一输入两次策略表不一致（不可复现）")

    # 敏感性：档位齐全，成本随档位单调不减
    sens = st.get("sensitivity") or []
    if len(sens) != len(bands):
        bad.append(f"敏感性档位数 {len(sens)} ≠ config 档位数 {len(bands)}")
    prev = -1.0
    for x in sens:
        c = float(x.get("cost") or 0)
        if c < prev - 1e-6:
            bad.append("敏感性成本未随档位单调上升")
            break
        prev = c
    return bad


def main() -> int:
    bands = _bands()
    fails = 0
    print(f"策略校验：{len(SCENARIOS)} 个场景，档位 {bands}")
    for s in SCENARIOS:
        bad = check_scene(s, bands)
        if bad:
            fails += 1
            print(f"[FAIL] {s['id']} {s.get('name')}")
            for b in bad:
                print("       - " + b)
        else:
            print(f"[PASS] {s['id']} {s.get('name')}")
    print(f"\n{len(SCENARIOS) - fails}/{len(SCENARIOS)} 通过")
    return 0 if fails == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
