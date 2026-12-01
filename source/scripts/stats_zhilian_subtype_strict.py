# -*- coding: utf-8 -*-
"""严格口径统计智联 IT 职能名（排除 设计/工程师/网络 等泛词误命中）"""
import json
import pathlib
from _paths import ROOT, TABLE2
from collections import Counter

SRC = TABLE2
OUT = ROOT / "data" / "processed" / "r2" / "zhilian_subtype_it_strict.json"

STRICT_KW = ["软件", "程序", "java", "python", "前端", "后端", "服务端", "算法",
             "数据分析", "数据开发", "大数据", "测试", "运维", "实施顾问", "互联网",
             "ui", "web", "ios", "android", "嵌入式", "系统集成", "架构", "机器学习",
             "人工智能", "云计算", "游戏开发", "信息安全", "网络安全", "数据库", "it技术",
             "计算机", "php", "c++", ".net", "go语言", "unity", "运维工程师"]

hit = Counter()
with SRC.open(encoding="utf-8", errors="replace") as f:
    for line in f:
        p = line.rstrip("\n").split("\t")
        if len(p) < 18:
            continue
        sub = p[4].strip()
        if sub in ("\\N", "") or not sub:
            continue
        low = sub.lower()
        if any(k in low for k in STRICT_KW):
            hit[sub] += 1

out = {"strict_total": sum(hit.values()), "values": len(hit), "top80": hit.most_common(80)}
OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(out, ensure_ascii=False, indent=2)[:3000])
