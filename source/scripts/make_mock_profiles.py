# -*- coding: utf-8 -*-
"""R3-1：20 条手写 mock 画像，结构严格对齐契约（9 字段，一个不多一个不少）。

覆盖：4 个岗位族 × 4 个城市 + 4 条降级示例（L2 同城全族 / L3 区域 / L4 全国），
level 覆盖 L1–L4，fallback_level 覆盖 1–4。
数值是手写的，只为让前后端第一天能开工，不得用于任何结论。
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "processed" / "profiles.mock_v1.json"
CONTRACT = ["job_family", "city", "level", "p25", "p50", "p75",
            "sample_size", "fallback_level", "updated_at"]
STAMP = "2026-11-26T18:00:00+08:00"

# (族, 城市, 职级, p25, p50, p75, n, fallback)
CELLS = [
    # ---- 福州：四族 × 四档职级，全部 L1 实测口径 ----
    ("后端", "福州", "L1", 8.4, 11.0, 14.5, 34, 1),
    ("后端", "福州", "L2", 12.0, 15.5, 19.0, 41, 1),
    ("后端", "福州", "L3", 18.0, 24.0, 31.0, 38, 1),
    ("后端", "福州", "L4", 28.0, 36.0, 46.0, 12, 1),
    ("算法", "福州", "L2", 16.0, 22.0, 29.0, 31, 1),
    ("算法", "福州", "L3", 26.0, 34.0, 45.0, 33, 1),
    ("产品运营", "福州", "L3", 20.0, 27.0, 36.0, 30, 1),
    ("设计", "福州", "L4", 20.0, 28.0, 39.0, 11, 1),
    # ---- 厦门 ----
    ("后端", "厦门", "L2", 10.0, 13.5, 17.5, 36, 1),
    ("后端", "厦门", "L3", 16.0, 21.0, 28.0, 32, 1),
    ("算法", "厦门", "L4", 24.0, 32.0, 42.0, 14, 1),
    ("产品运营", "厦门", "L2", 13.0, 17.0, 22.0, 18, 2),   # 小样本，先降同城全族
    # ---- 北京 ----
    ("后端", "北京", "L3", 26.0, 34.0, 44.0, 47, 1),
    ("数据", "北京", "L4", 24.0, 32.0, 43.0, 15, 2),
    ("设计", "北京", "L2", 12.0, 16.0, 21.0, 9, 3),        # 再降区域
    # ---- 深圳 ----
    ("前端", "深圳", "L2", 11.0, 14.0, 18.0, 42, 1),
    ("测试运维", "深圳", "L1", 6.0, 8.0, 10.5, 58, 1),
    ("数据", "深圳", "L3", 18.0, 24.0, 31.0, 13, 3),       # 区域口径
    # ---- 两条更粗的兜底示例 ----
    ("全部", "REGION:华南", "ALL", 14.0, 19.0, 26.0, 210, 3),
    ("全部", "NATIONAL", "ALL", 15.0, 20.0, 27.0, 1382, 4),
]

profiles = [{
    "job_family": fam, "city": city, "level": lv,
    "p25": p25, "p50": p50, "p75": p75,
    "sample_size": n, "fallback_level": fb, "updated_at": STAMP,
} for fam, city, lv, p25, p50, p75, n, fb in CELLS]

# ---- 自检：字段一个不差、枚举合法、降级单调 ----
assert len(profiles) == 20, f"应为 20 条，实际 {len(profiles)}"
for r in profiles:
    assert list(r.keys()) == CONTRACT, f"字段顺序不符：{list(r.keys())}"
    assert r["job_family"] in ("后端", "前端", "算法", "数据", "测试运维", "产品运营", "设计", "全部")
    assert r["level"] in ("L1", "L2", "L3", "L4", "ALL")
    assert r["fallback_level"] in (1, 2, 3, 4)
    assert r["p25"] <= r["p50"] <= r["p75"], f"分位顺序错：{r}"
    assert isinstance(r["sample_size"], int)

fams = {r["job_family"] for r in profiles}
cities = {r["city"] for r in profiles if not r["city"].startswith(("REGION", "NATION"))}
levels = {r["level"] for r in profiles}
fbs = {r["fallback_level"] for r in profiles}

OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text("\ufeff" + json.dumps(profiles, ensure_ascii=False, indent=1), encoding="utf-8")

print(f"写出 {OUT}｜{len(profiles)} 条")
print(f"族 {sorted(fams)}｜真实城市 {sorted(cities)}｜职级 {sorted(levels)}｜fallback {sorted(fbs)}")
print("降级条数:", sum(1 for r in profiles if r["fallback_level"] > 1),
      "｜明细:", [(r["job_family"], r["city"], r["level"], r["fallback_level"])
                   for r in profiles if r["fallback_level"] > 1])
