"""R1 采集结果自检：三凭证、字段名、枚举、城市规范、空值率、抽检与原文一致性。

抽检不是"看起来像"，而是拿 PostId 回查接口，逐字比对职责正文前 40 字。
"""
from __future__ import annotations

import csv
import json
import random
import re
import time
from collections import Counter
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
CSV = ROOT / "data" / "raw" / "official" / "official_jobs.csv"
MANIFEST = ROOT / "data" / "raw" / "official" / "manifest.json"
FIELDS = ["job_id", "company", "job_title", "job_family", "city", "duty", "requirement",
          "skills", "publish_time", "url", "crawl_time", "raw_hash"]
FAMILIES = {"后端", "前端", "算法", "数据", "测试", "运维", "产品", "UI"}
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/124.0 Safari/537.36",
      "Referer": "https://careers.tencent.com/search.html"}


def main() -> int:
    rows = list(csv.DictReader(CSV.open(encoding="utf-8-sig")))
    mf = json.loads(MANIFEST.read_text(encoding="utf-8"))
    ok = True

    def chk(name: str, cond: bool, detail: str = "") -> None:
        nonlocal ok
        print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f"  ← {detail}" if not cond else ""))
        ok = ok and cond

    chk("1 字段名严格 12 列", list(rows[0].keys()) == FIELDS if rows else False)
    chk("2 manifest 条数 = CSV 行数", mf["total"] == len(rows), f"{mf['total']} vs {len(rows)}")

    empty_cell = sum(1 for r in rows for f in FIELDS if not (r.get(f) or "").strip())
    rate = empty_cell / (len(rows) * len(FIELDS))
    chk("3 空字段率 < 15%", rate < 0.15, f"{rate:.2%}")

    chk("4 job_family 全为枚举", all(r["job_family"] in FAMILIES for r in rows),
        str(Counter(r["job_family"] for r in rows)))
    chk("5 city 无『市』残留", all("市" not in r["city"] for r in rows),
        str([r["city"] for r in rows if "市" in r["city"]][:5]))
    chk("6 三凭证齐全", all(r["url"] and r["crawl_time"] and r["raw_hash"] for r in rows))
    chk("7 crawl_time 带时区", all(re.search(r"[+-]\d{2}:\d{2}$", r["crawl_time"]) for r in rows))
    chk("8 raw_hash 为 8 位十六进制", all(re.fullmatch(r"[0-9a-f]{8}", r["raw_hash"]) for r in rows))
    chk("9 job_id 无重复", len({r["job_id"] for r in rows}) == len(rows),
        f"重复 {len(rows) - len({r['job_id'] for r in rows})} 条")

    print("\n族分布:", dict(Counter(r["job_family"] for r in rows).most_common()))
    print("城市分布:", dict(Counter(r["city"] for r in rows).most_common(12)))
    print(f"城市总数: {len({r['city'] for r in rows})}；公司: {dict(Counter(r['company'] for r in rows))}")
    print("含福州的记录:", sum(1 for r in rows if r["city"] == "福州"))
    print("\n空值明细（占比）：")
    for f in FIELDS:
        n = sum(1 for r in rows if not (r.get(f) or "").strip())
        if n:
            print(f"  {f}: {n} 条（{n / len(rows):.1%}）")

    # 抽检：腾讯样本回查接口，逐字比对职责前 40 字
    print("\n抽检 10 条（回查接口比对职责正文）：")
    tg = [r for r in rows if r["company"] == "腾讯"]
    random.seed(20261124)
    sample = random.sample(tg, min(10, len(tg)))
    hit = 0
    for r in sample:
        try:
            d = requests.get("https://careers.tencent.com/tencentcareer/api/post/Query",
                             params={"keyword": "", "pageIndex": 1, "pageSize": 5,
                                     "language": "zh-cn", "area": "cn",
                                     "timestamp": int(time.time() * 1000)},
                             headers=UA, timeout=20).json()
            posts = ((d.get("Data") or {}).get("Posts") or [])
        except Exception:
            posts = []
        found = None
        for p in posts:
            if str(p.get("PostId")) == r["job_id"]:
                found = p
                break
        if found is None:
            # 用标题做关键词再查一次
            try:
                d = requests.get("https://careers.tencent.com/tencentcareer/api/post/Query",
                                 params={"keyword": r["job_title"][:10], "pageIndex": 1, "pageSize": 10,
                                         "language": "zh-cn", "area": "cn",
                                         "timestamp": int(time.time() * 1000)},
                                 headers=UA, timeout=20).json()
                for p in ((d.get("Data") or {}).get("Posts") or []):
                    if str(p.get("PostId")) == r["job_id"]:
                        found = p
                        break
            except Exception:
                pass
        if found is None:
            print(f"  ✗ {r['job_id']} 回查不到，跳过（不计入一致）")
        else:
            live = re.sub(r"\s+", "", str(found.get("Responsibility") or ""))
            mine = re.sub(r"\s+", "", r["duty"] or "")
            same = live[:40] == mine[:40]
            hit += 1 if same else 0
            print(f"  {'✓' if same else '✗'} {r['job_title'][:22]} …{mine[:26]} == 线上{live[:26]}")
        time.sleep(1.2)
    chk("10 抽检 10 条正文与线上一致", hit >= 8, f"一致 {hit}/10")

    print("\n结论:", "全部通过" if ok else "有不通过项，见上")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
