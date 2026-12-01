"""留存策略规则层：读 policy.yaml，决定用哪种动作模式、动作文案怎么写。

规则来源是 skills/retention-strategy/SKILL.md，转成 policy.yaml 后代码只负责选模式，
不再把"留谈 + 调薪 10% + 培训"这种口径写死在 Python 里。
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml

from src.common.log import get_logger

LOG = get_logger("policy")
PATH = Path(__file__).with_name("policy.yaml")


@lru_cache(maxsize=1)
def load() -> dict:
    try:
        with PATH.open("r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    except (OSError, yaml.YAMLError) as exc:
        LOG.warning("policy.yaml 读不动（%s），退回内置最小规则", exc)
        return {"modes": [{"key": "shield", "name": "保关键人", "action": "定向调薪",
                           "dont": "不全员普调"}], "disclaimer": "留人金额是测算值，最终由 HR 决定"}


def modes() -> list[dict]:
    return list(load().get("modes") or [])


def mode(key: str) -> dict:
    for m in modes():
        if m.get("key") == key:
            return m
    return {"key": key, "name": key, "action": "", "dont": ""}


def choose(risk_level: str | None, capped: bool = False, has_p50: bool = True,
           budget_pressure: bool = False) -> dict:
    """按 SKILL 的优先级挑一个模式，返回该模式全字段（含 action/dont）。

    判定顺序照 SKILL 的第 1–4 条：先看硬约束（预算是否吃紧），再看风险档，
    再看有没有基准价（没有基准就只能给动作，不能给金额）。
    """
    lv = str(risk_level or "")
    if budget_pressure:
        return mode("tight")
    if lv == "低":
        return mode("watch")
    if not has_p50:
        # "改招相邻族"是答非所问——真正缺的是基准价，先把缺什么说清楚
        m = dict(mode("restructure"))
        m["name"] = "待补基准价"
        m["action"] = "先补该族市场分位，再定调薪幅度"
        return m
    if capped:
        return mode("build")
    return mode("shield")


def action_text(mode_key: str, cover: int, raise_ratio: float | None,
                train: bool = True) -> str:
    """把模式与数字拼成一句可执行动作，口径跟随 policy 的"不做什么"。"""
    m = mode(mode_key)
    if mode_key == "watch":
        return "不动作，只登记观察"
    if not cover:
        return f"{m.get('name')}：{m.get('action') or '先补基准价'}"
    s = "留谈"
    s += f" + 覆盖 {cover} 人"
    if raise_ratio:
        s += f"调薪 {raise_ratio:.0%}"
    if train:
        s += " + 培训"
    return s


def disclaimer() -> str:
    return str(load().get("disclaimer") or "留人金额是测算值，最终由 HR 决定")


def order() -> list[str]:
    return [str(x.get("name") if isinstance(x, dict) else x) for x in (load().get("order") or [])]


def order_items() -> list[dict]:
    """七条排序的结构化版本（key/name/type），policy_engine 按它逐条判定。"""
    return [x for x in (load().get("order") or []) if isinstance(x, dict)]


def hard_constraints() -> list[dict]:
    return [x for x in (load().get("hard_constraints") or []) if isinstance(x, dict)]
