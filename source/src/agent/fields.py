"""字段定义层（B1）：读 fields.yaml，给抽取器、追问器、语义补全共用。

为什么单独一层：字段名、类型、必填档、追问文案、抽取提示原来写在 extract.py 里，
企业文档换一版就得改代码。外置后三处（规则抽取 / 追问 / LLM 语义补全）读同一份定义，
改字段只改 yaml，代码不需要动。

约束（check() 会真的断言，不是注释）：
  1) key 唯一；
  2) 表 5 的五个决定性字段必须在（employees/city/positions/budget/salary_band）；
  3) 追问只允许问 decisive，且文案不得含数字（生成式改写也会拿这条去校验）。
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import yaml

from src.common.log import get_logger

LOG = get_logger("fields")
PATH = Path(__file__).with_name("fields.yaml")
DECISIVE_KEYS = ("employees", "city", "positions", "budget", "salary_band")
TIERS = ("decisive", "corrective", "bonus", "semantic", "derived")
_FALLBACK = {
    "version": 1,
    "fields": [{"key": k, "label": k, "type": "str", "tier": "decisive",
                "ask": "", "hint": ""} for k in DECISIVE_KEYS],
    "question_policy": {"max_per_round": 3, "max_chars": 40},
}


@lru_cache(maxsize=1)
def load() -> dict:
    try:
        with PATH.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    except (OSError, yaml.YAMLError) as exc:      # 读不动就退到最小集，绝不让主链崩
        LOG.warning("fields.yaml 读不动（%s），退回内置五字段", exc)
        return dict(_FALLBACK)
    if not data.get("fields"):
        LOG.warning("fields.yaml 没有 fields，退回内置五字段")
        return dict(_FALLBACK)
    return data


def specs() -> list[dict]:
    return [f for f in (load().get("fields") or []) if isinstance(f, dict) and f.get("key")]


@lru_cache(maxsize=1)
def fields() -> dict[str, dict]:
    return {f["key"]: f for f in specs()}


def key(name: str) -> dict:
    return fields().get(name) or {"key": name, "label": name, "type": "str",
                                  "tier": "bonus", "hint": "", "ask": ""}


def labels() -> dict[str, str]:
    return {f["key"]: str(f.get("label") or f["key"]) for f in specs()}


def by_tier(tier: str) -> list[str]:
    """按 yaml 里的顺序返回该档字段，保证命中口径的分母与展示顺序都不乱。"""
    return [f["key"] for f in specs() if f.get("tier") == tier]


def questions() -> dict[str, str]:
    """追问文案：只取 decisive 且有 ask 的，缺文案的不硬问。"""
    return {f["key"]: str(f["ask"]) for f in specs()
            if f.get("tier") == "decisive" and f.get("ask")}


def semantic_targets() -> dict[str, str]:
    """语义字段的描述（给提示词用一句话说明），取 hint 的首句，避免提示词过长。"""
    out = {}
    for f in specs():
        if not (f.get("semantic") or f.get("tier") == "semantic"):
            continue
        h = str(f.get("desc") or f.get("hint") or "")
        out[f["key"]] = (h.split("；")[0] or f"{f.get('label')}")[:40]
    return out


def hint(name: str) -> str:
    return str(key(name).get("hint") or "")


def prompt_lines(tiers: tuple[str, ...] = ("decisive", "semantic")) -> str:
    """拼成提示词里的字段清单：`字段（类型）：抽取提示`。"""
    lines = []
    for f in specs():
        if f.get("tier") not in tiers:
            continue
        lines.append(f"- {f['key']}（{f.get('type')}，{f.get('unit') or '无单位'}）：{f.get('hint') or ''}")
    return "\n".join(lines)


def question_policy() -> dict:
    return load().get("question_policy") or {"max_per_round": 3, "max_chars": 40}


def extract_policy() -> dict:
    return load().get("extract_policy") or {}


def check() -> list[str]:
    """返回问题清单，空列表表示定义自洽。启动即跑，坏定义早暴露。"""
    errs: list[str] = []
    fs = specs()
    if not fs:
        return ["fields.yaml 没有任何字段"]
    keys = [f["key"] for f in fs]
    dup = sorted({k for k in keys if keys.count(k) > 1})
    if dup:
        errs.append(f"字段 key 重复：{dup}")
    for k in DECISIVE_KEYS:
        if k not in fields():
            errs.append(f"缺决定性字段：{k}")
    for f in fs:
        if f.get("tier") not in TIERS:
            errs.append(f"{f['key']} 的 tier 非法：{f.get('tier')}")
        if f.get("tier") == "decisive" and not f.get("ask"):
            errs.append(f"{f['key']} 是 decisive 但没有 ask 文案")
        if f.get("ask") and re.search(r"[0-9０-９]", str(f["ask"])):
            errs.append(f"{f['key']} 的 ask 含数字，追问会踩『不许出现数字』的约束")
    if not (0 < int(question_policy().get("max_per_round") or 0) <= 5):
        errs.append("question_policy.max_per_round 必须在 1–5")
    return errs
