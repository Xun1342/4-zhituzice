"""配置唯一入口。任何模块要参数都从这里取，不许自己 open config.yaml，
更不许在代码里写死数字（计划书 5.9.3）。
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "config.yaml"


class ConfigError(RuntimeError):
    pass


@lru_cache(maxsize=1)
def get_config() -> dict:
    if not CONFIG_PATH.exists():
        raise ConfigError(f"配置文件不存在：{CONFIG_PATH}")
    with CONFIG_PATH.open("r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    required = [
        "replace_cost_ratio", "raise_bands", "time_to_hire_weeks", "budget_split",
        "max_steps", "tool_timeout_sec", "percentile_min_sample", "llm_temperature",
    ]
    missing = [k for k in required if k not in cfg]
    if missing:
        raise ConfigError(f"config.yaml 缺少必需键：{missing}")
    return cfg


def cfg(key: str, default=None):
    return get_config().get(key, default)


def data_path(*parts: str) -> Path:
    """统一拼数据路径，避免三个人各写一套相对路径。

    三种布局都要认：
    - 本地开发目录（src/ 与 data/ 同级，ROOT/data 存在）
    - GitHub 仓库（源码在 source/，数据在仓库根 data/，ROOT/data 不存在）
    - 显式指定：ZHITU_DATA_DIR 指向数据根目录
    """
    env = os.environ.get("ZHITU_DATA_DIR")
    if env:
        base = Path(env)
    else:
        local = ROOT / "data"
        repo = ROOT.parent / "data"
        # 用“仓库根同时存在 source/src 与 data/processed”判定，避免某个脚本临时
        # 在 source/ 下建了空 data/ 就把整个数据层切走。
        if (repo / "processed").is_dir() and (ROOT.parent / "source" / "src").is_dir():
            base = repo
        elif local.is_dir():
            base = local
        else:
            base = repo
    return base.joinpath(*parts)
