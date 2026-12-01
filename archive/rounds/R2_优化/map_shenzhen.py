"""深圳开放数据「招聘岗位信息」→ 项目 19 字段契约。

来源：深圳市人力资源和社会保障局，无条件开放，前 10,000 条。
字段：岗位名称/序号/学历要求/招聘人数/薪资待遇/单位名称/详情
无城市字段（数据集限定深圳），city 统一写“深圳”；无发布时间，publish_time 留空。
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
import sys
from collections import Counter
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(r"C:\Users\Wu\Desktop\zhitu-zhice")
sys.path.insert(0, str(ROOT))
from src.collectors.parse_salary import parse_salary  # noqa: E402

SRC = ROOT / "data" / "raw" / "open" / "sz" / "招聘岗位信息_2920001100977.csv"
OUT_ALL = ROOT / "data" / "raw" / "r2" / "shenzhen_jobs.csv"
OUT_IT = ROOT / "data" / "raw" / "r2" / "shenzhen_it_jobs.csv"
REPORT = ROOT / "data" / "processed" / "r2" / "shenzhen_map_report.json"
CST = timezone(timedelta(hours=8))

CONTRACT = ["job_id", "source", "company", "job_title", "job_family", "city",
            "salary_min", "salary_max", "salary_months", "salary_raw", "salary_year",
            "work_year", "education", "skills", "jd_text", "company_size",
            "publish_time", "url", "crawl_time"]

FAMILY_RULES = [
    ("后端", ["java", "后端", "服务端", "golang", "python", "php", "c++", ".net",
              "node", "微服务", "开发工程师", "软件开发", "程序员", "架构师",
              "嵌入式", "游戏开发", "安卓", "ios开发", "计算机软件", "软件工程"]),
    ("前端", ["前端", "web前端", "h5", "小程序", "客户端", "flutter", "vue", "react"]),
    ("算法", ["算法", "机器学习", "深度学习", "人工智能", "大模型", "nlp",
              "计算机视觉", "数据挖掘", "算法工程师"]),
    ("数据", ["数据分析", "数据开发", "大数据", "数据仓库", "数仓", "etl",
              "bi工程", "数据治理", "报表开发", "数据专员"]),
    ("测试", ["测试工程", "软件测试", "自动化测试", "测试开发", "qa"]),
    ("运维", ["运维", "sre", "devops", "系统管理", "网络工程", "it支持",
              "基础设施", "网络运维", "信息通信"]),
    ("产品", ["产品经理", "产品运营", "产品专员", "产品助理", "产品策划"]),
]

# 职业大类名称没有信息量时（如「不便分类的其他从业人员」），用 JD 正文兜底归类
JD_KEYS = {
    "算法": ["算法", "模型", "机器学习", "深度学习", "nlp", "aigc", "大模型",
             "prompt工程", "推荐系统"],
    "前端": ["前端", "web项目", "页面", "vue", "react", "小程序", "h5"],
    "后端": ["后端", "服务端", "接口", "api", "数据库", "sql", "java", "python",
             "代码", "软件开发", "系统开发"],
    "数据": ["数据分析", "报表", "etl", "数仓", "数据清洗", "数据仓库"],
    "测试": ["测试用例", "缺陷", "自动化测试", "软件测试"],
    "运维": ["运维", "服务器", "linux", "网络协议", "部署", "防火墙"],
    "产品": ["产品需求", "原型", "交互设计", "产品规划"],
}

EDU_MAP = {
    "大学本科": "本科", "大学专科": "大专", "硕士研究生": "硕士",
    "博士研究生": "博士", "不限制": "不限", "无学历要求": "不限",
    "普通高中": "高中", "中等专科": "中专", "职业高中": "职高",
    "技工学校": "技校", "初中": "初中", "其他": "",
}


def classify(title: str, jd: str = "") -> str:
    t = title.lower()
    for fam, kws in FAMILY_RULES:
        if any(k.lower() in t for k in kws):
            return fam
    # 标题是职业大类（不便分类/其他专业人员/文职人员），改用 JD 正文兜底
    j = jd.lower()
    best, best_n = "其他", 0
    for fam, kws in JD_KEYS.items():
        n = sum(1 for k in kws if k in j)
        if n > best_n:
            best, best_n = fam, n
    return best if best_n >= 2 else "其他"


def norm_salary(raw: str) -> str | None:
    """把「7500-8333元/月」「10000-12999元」转成解析器认得的「7.5-8.333K」。"""
    s = raw.strip()
    if not s:
        return None
    if "面议" in s or "面谈" in s:
        return "面议"
    m = re.match(r"(\d+(?:\.\d+)?)\s*[-~至]\s*(\d+(?:\.\d+)?)\s*元", s)
    if m:
        lo, hi = float(m.group(1)), float(m.group(2))
        unit = "K" if lo >= 1000 or hi >= 1000 else ""
        if unit == "K":
            return f"{lo/1000:g}-{hi/1000:g}K"
        return f"{lo:g}-{hi:g}元"
    m2 = re.match(r"(\d+(?:\.\d+)?)\s*[-~至]\s*(\d+(?:\.\d+)?)", s)
    if m2:
        lo, hi = float(m2.group(1)), float(m2.group(2))
        return f"{lo/1000:g}-{hi/1000:g}K"
    return None


SKILL_VOCAB = ["Java", "Python", "C++", "Go", "JavaScript", "TypeScript", "React",
               "Vue", "Spring", "MySQL", "Redis", "Kafka", "Hadoop", "Spark", "Flink",
               "Hive", "Linux", "Docker", "Kubernetes", "Nginx", "TensorFlow",
               "PyTorch", "SQL", "MongoDB", "Elasticsearch", "HTML", "CSS", "Excel"]


def main():
    with SRC.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))

    recs, stat = [], Counter()
    now = datetime.now(CST).strftime("%Y-%m-%d %H:%M:%S")

    for i, row in enumerate(rows):
        title = (row.get("岗位名称") or "").strip()
        company = (row.get("单位名称") or "").strip()
        raw = (row.get("薪资待遇") or "").strip()
        jd = (row.get("详情") or "").replace("\r", " ").replace("\n", " ⏎ ").strip()
        sid = (row.get("序号") or "").strip() or str(i)

        if not title:
            stat["缺岗位名剔除"] += 1
            continue

        norm = norm_salary(raw)
        if norm is None:
            stat["薪资无法识别"] += 1
            lo = hi = None
            months, status = 0, "unparsed"
        else:
            lo, hi, months, status = parse_salary(norm)
            stat[f"解析_{status}"] += 1

        fam = classify(title, jd)
        stat[f"族_{fam}"] += 1

        edu = EDU_MAP.get((row.get("学历要求") or "").strip(), "")
        skills = "|".join(s for s in SKILL_VOCAB if re.search(re.escape(s), jd, re.I))

        mid = round((lo + hi) / 2, 2) if (lo is not None and hi is not None) else ""

        recs.append({
            "job_id": f"sz_{sid}",
            "source": "sz_opendata",
            "company": company,
            "job_title": title,
            "job_family": fam,
            "city": "深圳",
            "salary_min": lo if lo is not None else "",
            "salary_max": hi if hi is not None else "",
            "salary_months": months if status != "unparsed" else "",
            "salary_raw": raw,
            "salary_year": mid,
            "work_year": "",
            "education": edu,
            "skills": skills,
            "jd_text": jd[:2000],
            "company_size": "",
            "publish_time": "",
            "url": "https://opendata.sz.gov.cn/data/dataSet/toDataDetails/29200_01100977",
            "crawl_time": now,
        })

    # 去重：md5(company+title+city+raw)
    seen, uniq = set(), []
    for r in recs:
        h = hashlib.md5(f"{r['company']}{r['job_title']}{r['city']}"
                        f"{r['salary_raw']}".encode()).hexdigest()
        if h in seen:
            stat["重复"] += 1
            continue
        seen.add(h)
        uniq.append(r)

    def dump(path: Path, data: list[dict]):
        with path.open("w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=CONTRACT)
            w.writeheader()
            w.writerows(data)

    dump(OUT_ALL, uniq)
    it = [r for r in uniq if r["job_family"] != "其他"]
    dump(OUT_IT, it)

    rep = {
        "source_rows": len(rows),
        "written": len(uniq),
        "it_family_rows": len(it),
        "family_dist": dict(Counter(r["job_family"] for r in uniq).most_common()),
        "salary_filled": sum(1 for r in uniq if r["salary_year"] != ""),
        "salary_fill_rate": round(
            sum(1 for r in uniq if r["salary_year"] != "") / max(1, len(uniq)), 4),
        "stats": dict(stat.most_common()),
        "year_range": {
            "min": min((float(r["salary_year"]) for r in uniq if r["salary_year"] != ""),
                       default=None),
            "max": max((float(r["salary_year"]) for r in uniq if r["salary_year"] != ""),
                       default=None),
        },
    }
    REPORT.write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"读入 {len(rows)} 行 → 写 {len(uniq)} 条（其中 7 族 {len(it)} 条）")
    print("族分布:", rep["family_dist"])
    print(f"薪资可解析 {rep['salary_filled']} 条（{rep['salary_fill_rate']*100:.1f}%），"
          f"年化区间 {rep['year_range']['min']}–{rep['year_range']['max']} 万")
    print("统计:", rep["stats"])

    print("\n岗位名 Top 25：")
    for t, n in Counter(r["job_title"] for r in uniq).most_common(25):
        print(f"  {n:4d}  {t[:40]}")

    it_kw = ["工程", "技术", "软件", "网络", "信息", "计算机", "电子", "数据"]
    maybe = [r for r in uniq if r["job_family"] == "其他"
             and any(k in r["job_title"] for k in it_kw)]
    print(f"\n疑似技术类但未归类 {len(maybe)} 条，样例：")
    for r in maybe[:12]:
        print(f"   {r['job_title'][:30]} | {r['salary_raw']}")


if __name__ == "__main__":
    main()
