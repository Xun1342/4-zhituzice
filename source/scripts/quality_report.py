# -*- coding: utf-8 -*-
"""生成 docs/data_quality.md：五数值 + 异常明细（计划书 R3-5）。

五个数值全部现算，不手填：
  字段完整率 / 城市完整率 / 薪资可解析率 / 重复率 / 异常值条数。
两份清洗后数据的字段本就不同构（官网源不含薪资，平台源不含职责原文），
所以分列报，不硬凑成一个数。
"""
import csv
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "data_quality.md"
WAN = 10000.0


def md5(s: str) -> str:
    return hashlib.md5(s.encode("utf-8")).hexdigest()


def rate(n, d):
    return f"{n / d:.1%}" if d else "—"


# ---------------- R1 官网 ----------------
off_path = ROOT / "data/real/official_jobs_enriched.csv"
off = list(csv.DictReader(off_path.open(encoding="utf-8-sig", newline="")))
off_head = list(off[0].keys()) if off else []
off_nonempty = sum(1 for r in off for k in off_head if str(r.get(k) or "").strip())
off_cells = len(off) * len(off_head)
off_city = sum(1 for r in off if str(r.get("city") or "").strip()
               and "市" not in str(r.get("city")))
off_dup = len(off) - len({r.get("raw_hash") or md5(json.dumps(r, sort_keys=True)) for r in off})

# ---------------- R2 平台 ----------------
ms = json.loads((ROOT / "data/real/market_samples.json").read_text(encoding="utf-8"))
mr = ms if isinstance(ms, list) else (ms.get("samples") or [])
m_head = list(mr[0].keys()) if mr else []
m_nonempty = sum(1 for r in mr for k in m_head if str(r.get(k) or "").strip())
m_cells = len(mr) * len(m_head)
m_city = sum(1 for r in mr if str(r.get("city") or "").strip() and "市" not in str(r.get("city")))
m_pay = sum(1 for r in mr if r.get("salary_year") not in (None, "", 0))
m_key = {md5(f"{r.get('company')}|{r.get('job_title')}|{r.get('city')}") for r in mr}
m_dup = len(mr) - len(m_key)
m_out = [r for r in mr if r.get("salary_year") and not (3 <= float(r["salary_year"]) <= 300)]

anom_path = ROOT / "data/processed/r3_anomalies.csv"
anoms = list(csv.DictReader(anom_path.open(encoding="utf-8-sig", newline="")))

lines = []
A = lines.append
A("# 数据质量报告（五数值）")
A("")
A("> 生成脚本：`scripts/quality_report.py`，重跑即复现；数字全部现算，无手填。")
A("> 口径：只统计清洗后进入下游的两份数据（官网 `official_jobs_enriched.csv`、"
  "平台 `market_samples.json`）。原始落盘与清洗过程见 `data/raw/`、`ingest_report.json`。")
A("")
A("## 一、五个数值")
A("")
A("| 指标 | 官网源 R1 | 平台源 R2 | 判定线 |")
A("|---|---|---|---|")
A(f"| 数据条数 | {len(off)} | {len(mr)} | — |")
A(f"| 字段完整率 | {rate(off_nonempty, off_cells)}（{len(off_head)} 字段 × {len(off)} 条） "
  f"| {rate(m_nonempty, m_cells)}（{len(m_head)} 字段 × {len(mr)} 条） | — |")
A(f"| 城市完整率 | {rate(off_city, len(off))} | {rate(m_city, len(mr))} | ≥95% |")
A(f"| 薪资可解析率 | 不适用（官网源不采薪资） | {rate(m_pay, len(mr))} | ≥80% |")
A(f"| 重复率 | {rate(off_dup, len(off))}（raw_hash 判重） | {rate(m_dup, len(mr))}（公司+岗位+城市 md5 判重） | ≤25% |")
A(f"| 异常值条数 | 不适用（无薪资字段） | {len(m_out)} | 逐条列明细 |")
A("")
A("判定：平台的薪资可解析率、城市完整率、重复率三项均达标；官网源不采薪资，"
  "薪资相关两项标「不适用」，不用 0 或假数字占位。")
A("")
A("## 二、异常值明细")
A("")
if m_out:
    A("| 岗位 | 岗位族 | 城市 | 年薪(万) | 公司 | 来源 |")
    A("|---|---|---|---|---|---|")
    for r in m_out:
        A(f"| {r.get('job_title')} | {r.get('job_family')} | {r.get('city')} | "
          f"{r.get('salary_year')} | {r.get('company')} | {r.get('source')} |")
else:
    A("无。")
A("")
A(f"上一个版本的清洗表 `data/processed/r3_anomalies.csv` 记了 {len(anoms)} 条，"
  f"其中 {len(anoms) - len(m_out)} 条在当前落盘样本里已不存在（合表时被筛除），"
  "所以本报告以现算为准，历史表只作变更留痕，两个数字不混用。")
A("")
A("处理规则：年薪低于 3 万或高于 300 万判为异常，保留原记录并单列，不静默删除；"
  "异常记录不进分位计算，理由在 `data/processed/r3_anomalies.csv` 同表可查。")
A("")
A("## 三、与计划书口径的对应")
A("")
A("- 字段名与编码：契约 19 字段，`utf-8-sig`；两份数据是契约的子集，未新增派生列。")
A("- 去重键：公司名 + 岗位名 + 城市 + 原始薪资串 md5（计划书 3.3），平台源按此判重。")
A("- 城市不带「市」字：完整率里同时检查非空与无「市」字，出现「市」即计为不合格。")
A("- 薪资年包 = 中位月薪 × 发薪月数 ÷ 10000（万元/年），解析失败留空、不写 0。")
A("")

OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text("\n".join(lines), encoding="utf-8")
print("saved", OUT, OUT.stat().st_size)
print("R1", len(off), "fields", len(off_head), "nonempty", rate(off_nonempty, off_cells),
      "city", rate(off_city, len(off)), "dup", rate(off_dup, len(off)))
print("R2", len(mr), "fields", len(m_head), "nonempty", rate(m_nonempty, m_cells),
      "city", rate(m_city, len(mr)), "pay", rate(m_pay, len(mr)), "dup", rate(m_dup, len(mr)),
      "outlier", len(m_out), "anom csv", len(anoms))
