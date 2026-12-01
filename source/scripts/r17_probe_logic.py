# -*- coding: utf-8 -*-
"""R17 逻辑探针：空 positions / 全 1 人砍族 / 封顶口径。"""
import json
import os
import sys

os.environ.setdefault("ZHITU_DATASET", "real")
root = r"C:\Users\Wu\Desktop\zhitu-zhice"
sys.path.insert(0, root)
os.chdir(root)

from src.agent import orchestrator  # noqa: E402

BASE = {
    "city": "厦门", "budget": 600000, "positions": [
        {"job_family": "后端开发", "headcount": 2, "level": "L2"},
        {"job_family": "前端开发", "headcount": 1, "level": "L2"},
    ],
}


def run(ctx, tag):
    try:
        res = orchestrator.run(ctx)
        if not res.get("ok"):
            print(f"[{tag}] ERR {res.get('error')}")
            return None
        p = res.get("data") or {}
        bd = (p.get("blocks") or {}).get("budget") or {}
        sa = ((p.get("blocks") or {}).get("salary_advice") or [])
        print(f"[{tag}] steps={p.get('steps_used')} total={bd.get('total')} "
              f"degraded={len(p.get('degraded') or [])}")
        for s in sa:
            print(f"    {s.get('job_family')} rec={s.get('recommend')} mp={s.get('market_percentile')}")
        for h in ((p.get("blocks") or {}).get("hiring_plan") or []):
            print(f"    reason {h.get('job_family')} {h.get('level')}: {h.get('reason')}")
        return p
    except Exception as e:
        print(f"[{tag}] EXCEPTION {type(e).__name__}: {e}")
        return None


run(BASE, "A 基线 2+1")

LOW = json.loads(json.dumps(BASE))
LOW["positions"] = [dict(p, level="L1") for p in LOW["positions"]]
run(LOW, "B 降档 L1")

FEW = json.loads(json.dumps(BASE))
FEW["positions"] = FEW["positions"][:1]
run(FEW, "C 砍族 仅后端1人")

ONE = {"city": "厦门", "budget": 300000,
       "positions": [{"job_family": "后端开发", "headcount": 1, "level": "L2"}]}
run(ONE, "C2 单族1人")

EMPTY = {"city": "厦门", "budget": 300000, "positions": []}
run(EMPTY, "EMPTY 无岗位")
