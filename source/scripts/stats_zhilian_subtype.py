# -*- coding: utf-8 -*-
"""统计 jd_sub_type 中 IT 相关职能名的实际取值，用于建精确映射表"""
import json
import pathlib
from _paths import ROOT, TABLE2
from collections import Counter

SRC = TABLE2
OUT = ROOT / "data" / "processed" / "r2" / "zhilian_subtype_it_stats.json"

KW = ["软件", "开发", "测试", "算法", "数据", "前端", "后端", "服务端", "运维", "java", "python",
      "工程师", "程序", "系统", "架构", "网络", "实施", "ui", "产品", "视觉", "交互", "设计",
      "安全", "嵌入式", "硬件", "通信", "人工智能", "机器学习", "大数据", "云计算", "游戏", "网页"]

hit = Counter()
allc = Counter()

with SRC.open(encoding="utf-8", errors="replace") as f:
    for line in f:
        p = line.rstrip("\n").split("\t")
        if len(p) < 18:
            continue
        sub = p[4].strip()
        if sub == "\\N" or not sub:
            continue
        allc[sub] += 1
        if any(k in sub.lower() for k in KW):
            hit[sub] += 1

out = {
    "it_related_total": sum(hit.values()),
    "it_related_values": len(hit),
    "all_values": len(allc),
    "top60": hit.most_common(60),
}
OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(out, ensure_ascii=False, indent=2)[:2500])
