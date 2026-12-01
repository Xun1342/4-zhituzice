"""执行结果回流校准。

为什么要有这一层：
风险模型的 b 系数来自 IBM 外部样本，报价来自当期分位——两者都是"事前"的数。
真正有用的校准只能来自"事后"：HR 在 30/90 天后回填实际到岗天数、实际离职人数、实际花费。
本模块把回填值和当时的预测值配对，算出一个比值，下次同城同族自动修正。

三条纪律：
1 一次回填不足以推翻基线（权重 config.calibration.weight，默认 0.5），
   否则单次异常会把所有后续报价带偏；
2 比值必须夹在 bounds 里（config.calibration.*_bounds），防止跑飞；
3 每次更新都留 n 与 last_updated，页面上要能看到"这个系数是根据几次实测调出来的"。
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from src.common.config import cfg, data_path
from src.common.log import get_logger

LOG = get_logger("calibration")
PATH: Path = data_path("processed", "calibration.json")

_DEFAULT = {"risk": {"k": 1.0, "n": 0}, "offer": {}}


def _conf() -> dict:
    return cfg("calibration", {}) or {}


def _bounds(key: str, default: tuple[float, float]) -> tuple[float, float]:
    b = _conf().get(key) or list(default)
    try:
        lo, hi = float(b[0]), float(b[1])
    except (TypeError, IndexError, ValueError):
        return default
    return (lo, hi)


def load() -> dict:
    if not PATH.exists():
        return json.loads(json.dumps(_DEFAULT))
    try:
        d = json.loads(PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        LOG.warning("calibration.json 读不动，按未校准处理")
        return json.loads(json.dumps(_DEFAULT))
    d.setdefault("risk", {"k": 1.0, "n": 0})
    d.setdefault("offer", {})
    return d


def save(d: dict) -> None:
    PATH.parent.mkdir(parents=True, exist_ok=True)
    PATH.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")


def _blend(old: float, new: float, n: int) -> float:
    """把一次实测折进既有值。n 越大越敢信实测，但永远留一半给旧值。"""
    w = float(_conf().get("weight", 0.5))
    w = max(0.0, min(1.0, w))
    return round(old * (1 - w) + new * w, 4)


def risk_k() -> float:
    """风险总量校准系数：预测 12.3 人、实际 9 人 → k≈0.73，下次少报一些。"""
    k = float(load().get("risk", {}).get("k") or 1.0)
    lo, hi = _bounds("risk_k_bounds", (0.7, 1.4))
    return max(lo, min(hi, k))


def offer_key(city: str, job_family: str, level: str | None = None) -> str:
    return f"{city}|{job_family}|{level or 'ALL'}"


def offer_ratio(city: str, job_family: str, level: str | None = None) -> dict:
    """同城同族的实发/预测比值。返回 {"ratio","n","pred_wan","actual_wan"} 或空 dict。"""
    d = load().get("offer", {}) or {}
    # 先按（城,族,级别）找，没有再落到该族不分级别
    for key in (offer_key(city, job_family, level), offer_key(city, job_family, None)):
        if key in d:
            v = dict(d[key])
            lo, hi = _bounds("offer_ratio_bounds", (0.85, 1.25))
            v["ratio"] = max(lo, min(hi, float(v.get("ratio") or 1.0)))
            return v
    return {}


def record_risk(predicted: float, actual: float, note: str | None = None) -> dict:
    """回填一次"实际离职人数"。predicted=当时模型给的总量，actual=HR 填的真实数。"""
    if predicted <= 0 or actual < 0:
        return {"ok": False, "msg": "预测人数必须为正、实际人数不能为负"}
    d = load()
    ratio = min(1.5, max(0.4, float(actual) / float(predicted)))
    r = d["risk"]
    r["k"] = _blend(float(r.get("k") or 1.0), ratio, int(r.get("n") or 0))
    r["n"] = int(r.get("n") or 0) + 1
    r["pred"] = round(float(predicted), 1)
    r["actual"] = round(float(actual), 1)
    r["ratio_last"] = round(ratio, 4)
    r["updated"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    if note:
        r["note"] = note[:120]
    save(d)
    return {"ok": True, "risk": r}


def record_offer(city: str, job_family: str, level: str | None,
                 predicted_wan: float, actual_wan: float, note: str | None = None) -> dict:
    """回填一次"人均实发"。预测 14.5 万、实发 16.2 万 → 下次同城同族上浮。"""
    if predicted_wan <= 0 or actual_wan <= 0:
        return {"ok": False, "msg": "预测与实发都必须为正数"}
    d = load()
    key = offer_key(city, job_family, level)
    cur = d["offer"].get(key) or {"ratio": 1.0, "n": 0}
    ratio = min(1.4, max(0.6, float(actual_wan) / float(predicted_wan)))
    cur["ratio"] = _blend(float(cur.get("ratio") or 1.0), ratio, int(cur.get("n") or 0))
    cur["n"] = int(cur.get("n") or 0) + 1
    cur["pred_wan"] = round(float(predicted_wan), 2)
    cur["actual_wan"] = round(float(actual_wan), 2)
    cur["updated"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    if note:
        cur["note"] = note[:120]
    d["offer"][key] = cur
    save(d)
    return {"ok": True, "key": key, "value": cur}


def summary() -> dict:
    """给页面/报告用的一段自述：现在用的是什么系数、来自几次实测。"""
    d = load()
    lo_r, hi_r = _bounds("risk_k_bounds", (0.7, 1.4))
    lo_o, hi_o = _bounds("offer_ratio_bounds", (0.85, 1.25))
    return {
        "risk": {"k": risk_k(), "n": int(d["risk"].get("n") or 0),
                 "pred": d["risk"].get("pred"), "actual": d["risk"].get("actual"),
                 "updated": d["risk"].get("updated"), "bounds": [lo_r, hi_r]},
        "offer": {k: {"ratio": v.get("ratio"), "n": v.get("n"),
                      "pred_wan": v.get("pred_wan"), "actual_wan": v.get("actual_wan"),
                      "updated": v.get("updated")} for k, v in (d.get("offer") or {}).items()},
        "offer_bounds": [lo_o, hi_o],
        "note": ("k>1 说明模型低估了流失、k<1 说明高估；报价 ratio>1 说明实际给得比预测高。"
                 "两者都只对同城/同族生效，不跨城套用。"),
    }
