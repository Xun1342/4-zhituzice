# -*- coding: utf-8 -*-
"""统一路径解析：所有脚本不得再写死 C:\\Users\\Wu

优先级：
  1. 环境变量 ZT_ROOT / ZT_DELIV / ZT_TABLE2（跨机器移植时用这个）
  2. 按本文件位置推导：ROOT = 工程根（zhitu-zhice）
  3. DELIV 默认为工程根的兄弟目录「职途智策_交付物」

用法：
    from _paths import ROOT, DELIV, DATA, require
"""
import os
import pathlib

ROOT = pathlib.Path(os.environ.get("ZT_ROOT") or "").resolve() if os.environ.get("ZT_ROOT") \
    else pathlib.Path(__file__).resolve().parents[1]

DELIV = pathlib.Path(os.environ.get("ZT_DELIV") or "").resolve() if os.environ.get("ZT_DELIV") \
    else (ROOT.parent / "职途智策_交付物")

DATA = ROOT / "data"

# 智联天池原始表（287MB，不入交付包；缺失时给出明确路径提示）
TABLE2 = pathlib.Path(os.environ.get("ZT_TABLE2") or "").resolve() if os.environ.get("ZT_TABLE2") \
    else (ROOT.parent / "table2_jd.txt")


def require(path, what="文件"):
    """存在性检查，缺失时给出可执行的指引而不是让程序崩在深处"""
    p = pathlib.Path(path)
    if not p.exists():
        raise FileNotFoundError(
            f"缺少{what}：{p}\n"
            f"  解决方式：设置环境变量指向真实位置，例如\n"
            f"    set ZT_ROOT=<工程根目录>\n"
            f"    set ZT_DELIV=<交付物目录>\n"
            f"    set ZT_TABLE2=<智联原始表 table2_jd.txt 路径>"
        )
    return p
