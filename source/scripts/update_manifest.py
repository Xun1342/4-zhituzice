"""把 zhiye 补采并入总 manifest，供 R1-5 使用。
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OFF = ROOT / "data" / "raw" / "official"

import csv


def load(p: Path) -> list[dict]:
    with p.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


man_path = OFF / "manifest.json"
man = json.loads(man_path.read_text(encoding="utf-8")) if man_path.exists() else {}
off = load(OFF / "official_jobs.csv")
zy = load(OFF / "zhiye_jobs.csv")
zs = json.loads((OFF / "zhiye_summary.json").read_text(encoding="utf-8"))
sal = load(OFF / "zhiye_salary.csv")

empty = {k: round(sum(1 for r in off + zy if not r.get(k)) / len(off + zy) * 100, 2)
         for k in ("job_title", "job_family", "city", "duty", "requirement", "skills",
                   "publish_time", "url")}

man["zhiye"] = {
    "collector": "src/collectors/zhiye.py（Selenium 渲染北森 zhiye，滚动加载 + 点标题开新窗取详情）",
    "rows": zs["zhiye_rows"],
    "by_company": zs["zhiye_by_company"],
    "by_city": zs["zhiye_by_city"],
    "by_family": zs["zhiye_by_family"],
    "dup_removed": zs["zhiye_dup_removed"],
    "short_duty_removed": zs["zhiye_short_duty_removed"],
    "salary_rows": len(sal),
    "salary_with_range": sum(1 for s in sal if s.get("salary_text")),
    "site_status": [
        {"company": "网龙", "site": "nd.zhiye.com", "list_cards": 15, "kept": 3,
         "note": "社招 15 个职位，软件岗仅 3 个，其余为游戏策划/美术/特效"},
        {"company": "星网锐捷", "site": "starnet.zhiye.com", "list_cards": 0, "kept": 0,
         "note": "页面明示『全部职位（共 0 个）』『暂时没有符合条件的职位』，公司当期无社招岗位，非采集失败"},
        {"company": "东软", "site": "neusoft-career.zhiye.com", "list_cards": 100, "kept": 20,
         "note": "社招共 468 个，滚动后取 100 个卡片，软件岗 20 条；部分 JD 原文极短已剔除"},
        {"company": "科大讯飞", "site": "iflytek.zhiye.com", "list_cards": 100, "kept": 25,
         "note": "岗位类别十余种，取前 100 个卡片，全部为技术/算法类"},
        {"company": "新大陆", "site": "newland.zhiye.com", "list_cards": 11, "kept": 1,
         "note": "社招 11 个，多为会计/电工/薪酬经理等非技术岗，软件岗仅 1 个测试开发"},
    ],
}
man["all"] = {
    "rows": len(off) + len(zy),
    "by_company": dict(Counter(r["company"] for r in off + zy)),
    "by_city": dict(Counter(r["city"] for r in off + zy)),
    "by_family": dict(Counter(r["job_family"] for r in off + zy)),
    "empty_field_rate_pct": empty,
    "fuzhou_rows": sum(1 for r in off + zy if r["city"] == "福州"),
}
man["total"] = len(off)   # 官方主表条数，check_r1.py 用这一项对账
man_path.write_text(json.dumps(man, ensure_ascii=False, indent=2), encoding="utf-8")
print(f"manifest 已更新：官方表 {len(off)} 条 + zhiye {len(zy)} 条 = {len(off) + len(zy)} 条，"
      f"福州 {man['all']['fuzhou_rows']} 条")
print(json.dumps(man["all"]["empty_field_rate_pct"], ensure_ascii=False))
