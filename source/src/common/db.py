"""决策日志：把"这次决定了什么"落成一张表，30/90 天后由 HR 回填真实结果。

为什么值得单独建表：
系统的数字全是事前测算。没有这张表，就没有"预测 vs 实际"的对照，
风险系数与报价永远只能用外部基准，也就永远无法证明这套东西越用越准。

三张表（sqlite，data/zhitu.db）：
  decisions   决策快照：企业、城市、方案、报价明细、总成本、覆盖人数、上下文
  executions  执行结果：30/90 天后 HR 填的实际到岗天数、实际离职人数、实际花费
  corrections 用户纠错：改了哪个字段、原来是什么、改成什么、为什么

纪律：接口层不做计算，只把回填的原始值存下来；校准计算在 src/common/calibration.py。
"""
from __future__ import annotations

import json
import sqlite3
import time
import uuid
from contextlib import contextmanager

from src.common.config import data_path

DB_PATH = data_path("zhitu.db")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS decisions (
  id TEXT PRIMARY KEY,
  ts TEXT NOT NULL,
  company TEXT, city TEXT, scenario TEXT,
  plan_label TEXT, total_cost REAL, budget REAL, margin REAL,
  headcount INTEGER, roster_covered INTEGER,
  expected_leavers REAL, risk_b REAL, risk_k REAL, advice_text TEXT,
  offers_json TEXT, context_json TEXT, degraded_json TEXT
);
CREATE TABLE IF NOT EXISTS executions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  decision_id TEXT NOT NULL,
  ts TEXT NOT NULL,
  horizon_days INTEGER,
  days_to_hire REAL, attrition INTEGER, spend REAL,
  note TEXT
);
CREATE TABLE IF NOT EXISTS corrections (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  decision_id TEXT,
  ts TEXT NOT NULL,
  field TEXT NOT NULL, old_value TEXT, new_value TEXT, reason TEXT
);
CREATE INDEX IF NOT EXISTS ix_exec_d ON executions(decision_id);
CREATE INDEX IF NOT EXISTS ix_corr_D ON corrections(decision_id);
"""


@contextmanager
def conn():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(DB_PATH))
    c.row_factory = sqlite3.Row
    try:
        c.executescript(_SCHEMA)
        yield c
        c.commit()
    finally:
        c.close()


def add_decision(payload: dict) -> dict:
    """存一份方案快照。只存摘要与报价明细，不存整块 blocks（那会让表迅速变大）。"""
    did = str(payload.get("id") or uuid.uuid4())
    ctx = payload.get("context") or {}
    offers = payload.get("offers") or []
    with conn() as c:
        c.execute(
            "INSERT OR REPLACE INTO decisions (id,ts,company,city,scenario,plan_label,total_cost,"
            "budget,margin,headcount,roster_covered,expected_leavers,risk_b,risk_k,advice_text,"
            "offers_json,context_json,degraded_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (did, time.strftime("%Y-%m-%dT%H:%M:%S"),
             payload.get("company") or ctx.get("company"), ctx.get("city"),
             payload.get("scenario"), payload.get("plan_label"),
             payload.get("total_cost"), payload.get("budget"), payload.get("margin"),
             payload.get("headcount"), payload.get("roster_covered"),
             payload.get("expected_leavers"), payload.get("risk_b"), payload.get("risk_k"),
             payload.get("advice_text"),
             json.dumps(offers, ensure_ascii=False),
             json.dumps(ctx, ensure_ascii=False),
             json.dumps(payload.get("degraded") or [], ensure_ascii=False)),
        )
    return {"id": did}


def list_decisions(limit: int = 20) -> list[dict]:
    with conn() as c:
        rows = c.execute(
            "SELECT d.*, "
            " (SELECT COUNT(*) FROM executions e WHERE e.decision_id=d.id) AS exec_n,"
            " (SELECT MAX(horizon_days) FROM executions e WHERE e.decision_id=d.id) AS last_horizon"
            " FROM decisions d ORDER BY d.ts DESC LIMIT ?", (int(limit),)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["offers"] = json.loads(d.pop("offers_json") or "[]")
            d["context"] = json.loads(d.pop("context_json") or "{}")
            d["degraded"] = json.loads(d.pop("degraded_json") or "[]")
        except ValueError:
            d["offers"], d["context"], d["degraded"] = [], {}, []
        out.append(d)
    return out


def get_decision(did: str) -> dict | None:
    for d in list_decisions(1000):
        if d["id"] == did:
            return d
    return None


def delete_decision(did: str) -> dict:
    """删一条决策记录，连带删它的回填与纠错。

    外键没开级联，必须自己删干净；否则执行的明细会变成找不到爹的孤儿行，
    后面 list_executions 还会照常返回，页面上就成了删不掉的幽灵记录。
    """
    with conn() as c:
        n_exec = c.execute("DELETE FROM executions WHERE decision_id=?", (did,)).rowcount
        n_corr = c.execute("DELETE FROM corrections WHERE decision_id=?", (did,)).rowcount
        n = c.execute("DELETE FROM decisions WHERE id=?", (did,)).rowcount
    return {"deleted": n, "executions": n_exec, "corrections": n_corr}


def clear_decisions() -> dict:
    """清空全部决策记录（演示前重来一遍用）。"""
    with conn() as c:
        n_exec = c.execute("DELETE FROM executions").rowcount
        n_corr = c.execute("DELETE FROM corrections").rowcount
        n = c.execute("DELETE FROM decisions").rowcount
    return {"deleted": n, "executions": n_exec, "corrections": n_corr}


def add_execution(decision_id: str, horizon_days: int, days_to_hire: float | None,
                  attrition: int | None, spend: float | None, note: str | None = None) -> dict:
    with conn() as c:
        cur = c.execute(
            "INSERT INTO executions (decision_id,ts,horizon_days,days_to_hire,attrition,spend,note)"
            " VALUES (?,?,?,?,?,?,?)",
            (decision_id, time.strftime("%Y-%m-%dT%H:%M:%S"), int(horizon_days),
             days_to_hire, attrition, spend, note),
        )
        return {"id": cur.lastrowid}


def list_executions(decision_id: str | None = None) -> list[dict]:
    with conn() as c:
        if decision_id:
            rows = c.execute("SELECT * FROM executions WHERE decision_id=? ORDER BY ts DESC",
                             (decision_id,)).fetchall()
        else:
            rows = c.execute("SELECT * FROM executions ORDER BY ts DESC LIMIT 50").fetchall()
    return [dict(r) for r in rows]


def add_correction(decision_id: str | None, field: str, old_value, new_value,
                   reason: str | None) -> dict:
    with conn() as c:
        cur = c.execute(
            "INSERT INTO corrections (decision_id,ts,field,old_value,new_value,reason)"
            " VALUES (?,?,?,?,?,?)",
            (decision_id, time.strftime("%Y-%m-%dT%H:%M:%S"), field,
             json.dumps(old_value, ensure_ascii=False) if not isinstance(old_value, str) else old_value,
             json.dumps(new_value, ensure_ascii=False) if not isinstance(new_value, str) else new_value,
             reason),
        )
        return {"id": cur.lastrowid}


def list_corrections(decision_id: str | None = None) -> list[dict]:
    with conn() as c:
        if decision_id:
            rows = c.execute("SELECT * FROM corrections WHERE decision_id=? ORDER BY ts DESC",
                             (decision_id,)).fetchall()
        else:
            rows = c.execute("SELECT * FROM corrections ORDER BY ts DESC LIMIT 50").fetchall()
    return [dict(r) for r in rows]


def stats() -> dict:
    with conn() as c:
        d = c.execute("SELECT COUNT(*) AS n FROM decisions").fetchone()["n"]
        e = c.execute("SELECT COUNT(*) AS n FROM executions").fetchone()["n"]
        k = c.execute("SELECT COUNT(*) AS n FROM corrections").fetchone()["n"]
    return {"decisions": d, "executions": e, "corrections": k}
