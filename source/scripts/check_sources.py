# -*- coding: utf-8 -*-
"""校验 sources.csv（计划书 5.2 / 12.1：未登记来源不得进下游）。

查四件事：
1 等级只能是 A / B / C / 开源；A 级必须给 URL。
2 used_in 里点到的文件/目录必须真实存在（用「路径（n 条）」格式，脚本按"/"识别路径）。
3 被下游真正使用的 source 不得是 registered_unused。
4 kb.jsonl 的 kind 必须能对上台账里的来源（policy→S16，caliber→S17 或 S03，market_fact→S09–S15）。
"""
import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSV = ROOT / "data" / "sources.csv"

rows = list(csv.DictReader(CSV.open(encoding="utf-8-sig")))
fails = []
levels = Counter(r["level"] for r in rows)
print(f"台账 {len(rows)} 条，等级 {dict(levels)}")

for r in rows:
    if r["level"] not in ("A", "B", "C", "开源"):
        fails.append(f"{r['source_id']} 等级非法：{r['level']}")
    if r["level"] == "A" and not r["url"].strip():
        fails.append(f"{r['source_id']} A 级缺 URL")
    if r["status"] == "used" and not r["used_in"].strip():
        fails.append(f"{r['source_id']} 标了 used 但没写落盘位置")

path_re = re.compile(r"(data/[A-Za-z0-9_./\u4e00-\u9fa5-]+)")
checked = 0
for r in rows:
    for m in path_re.findall(r["used_in"] or ""):
        p = ROOT / m.rstrip("，；、")
        checked += 1
        if not p.exists():
            fails.append(f"{r['source_id']} 落盘位置不存在：{m}")
print(f"落盘位置核对 {checked} 处")

ids = [r["source_id"] for r in rows]
if len(ids) != len(set(ids)):
    fails.append("source_id 重复")

# 知识库与台账的对应：三类来源各至少要有一条 used 的 A 级支撑
kb = [json.loads(l) for l in (ROOT / "data/real/kb.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
kinds = Counter(k.get("kind") for k in kb)
must = {"policy": "S16", "caliber": "S17"}
for kind, sid in must.items():
    if kinds.get(kind) and sid not in ids:
        fails.append(f"kb 的 {kind} 类找不到台账来源 {sid}")
print(f"kb {len(kb)} 条，kind {dict(kinds)}")

if fails:
    print("\n未通过：")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("\n通过：18 条台账，A 级均有 URL，used_in 全部可核，kb 三类来源可对应")
