"""生成离线演示结果 static/demo_plan.json。

用途：现场演示或断网时，工作台页面 fetch 接口失败后回落到这份预存结果，
保证评审看到的是真渲染，而不是白屏。它只是兜底，不是主路径。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.agent import orchestrator  # noqa: E402
from src.common.config import cfg  # noqa: E402

S1 = {
    "employees": 118, "city": "福州", "budget": 900000,
    "positions": [{"job_family": "后端开发", "headcount": 3, "level": "L2"}],
    "salary_band": {"min": 150000, "max": 220000},
    "turnover_rate": 0.18,
    "headcount_by_family": {"后端开发": 30, "前端开发": 12, "软件测试": 8},
}


def main() -> None:
    res = orchestrator.run(S1)
    if not res.get("ok"):
        raise SystemExit(f"生成失败：{res.get('error')}")
    data = res["data"]
    steps = data.get("steps_used") or 0
    data["quality"] = {
        "steps_used": steps,
        "max_steps": int(cfg("max_steps", 6)),
        "step_ok": steps <= int(cfg("max_steps", 6)),
        "evidence_count": len((data.get("blocks") or {}).get("evidence") or []),
        "degraded_count": len(data.get("degraded") or []),
        "has_gap": bool(data.get("degraded")),
    }
    out = ROOT / "src" / "web" / "static" / "demo_plan.json"
    out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已写入 {out}（{steps} 步，{len(data['blocks'])} 块）")


if __name__ == "__main__":
    main()
