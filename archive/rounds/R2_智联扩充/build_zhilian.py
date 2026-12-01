# -*- coding: utf-8 -*-
"""智联天池数据 -> 19 字段契约表"""
import csv
import json
import pathlib
from datetime import datetime

SRC = pathlib.Path(r"C:\Users\Wu\Desktop\table2_jd.txt")
CITY_MAP = pathlib.Path(r"C:\Users\Wu\Desktop\zhitu-zhice\data\processed\r2\city_id_mapping.csv")
OUT_CSV = pathlib.Path(r"C:\Users\Wu\Desktop\zhitu-zhice\data\raw\r2\zhilian_jobs.csv")
OUT_IT = pathlib.Path(r"C:\Users\Wu\Desktop\zhitu-zhice\data\raw\r2\zhilian_it_jobs.csv")
OUT_REPORT = pathlib.Path(r"C:\Users\Wu\Desktop\zhitu-zhice\data\processed\r2\zhilian_map_report.json")

FIELDS = ["job_id", "source", "company", "job_title", "job_family", "city",
          "salary_min", "salary_max", "salary_months", "salary_raw", "salary_year",
          "work_year", "education", "skills", "jd_text", "company_size",
          "publish_time", "url", "crawl_time"]

WORK_YEAR_MAP = {
    "-1": "不限",
    "0": "无经验",
    "1": "1年以下",
    "103": "1-3年",
    "305": "3-5年",
    "510": "5-10年",
    "1099": "10年以上",
}

EDU_MAP = {
    "初中": "初中", "高中": "高中", "中专": "中专", "中技": "中专",
    "大专": "大专", "本科": "本科", "硕士": "硕士", "博士": "博士",
}

# jd_sub_type 精确白名单 -> 7 族（智联职能名是标准值，用精确匹配避免正文误命中）
EXACT_MAP = {
    "算法工程师": "算法", "机器学习工程师": "算法", "数据挖掘": "算法",
    "图像算法工程师": "算法", "自然语言处理": "算法", "人工智能": "算法",
    "Java开发工程师": "后端", "系统架构设计师": "后端", "数据库管理员": "后端",
    "C++开发工程师": "后端", "PHP开发工程师": "后端", "系统集成工程师": "后端",
    "嵌入式软件开发": "后端", "移动互联网开发": "后端", "手机软件开发工程师": "后端",
    ".NET开发工程师": "后端", "Python开发工程师": "后端", "Go开发工程师": "后端",
    "WEB前端开发": "前端", "IOS开发工程师": "前端", "Android开发工程师": "前端",
    "用户界面（UI）设计": "前端", "前端开发工程师": "前端",
    "软件测试": "测试运维", "系统测试": "测试运维", "游戏测试": "测试运维",
    "测试/可靠性工程师": "测试运维", "硬件测试": "测试运维",
    "IT技术支持/维护工程师": "测试运维", "计算机硬件维护工程师": "测试运维",
    "IT技术文员/助理": "测试运维", "运维工程师": "测试运维",
    "数据分析师": "数据", "数据运营": "数据", "大数据开发工程师": "数据",
    "数据开发工程师": "数据",
    "互联网产品专员/助理": "产品运营", "互联网产品经理/主管": "产品运营",
    "产品运营": "产品运营", "产品经理": "产品运营", "产品专员": "产品运营",
    "视觉设计": "设计", "交互设计师": "设计", "美术编辑/美术设计": "设计",
}


def guess_family(sub_type, jd):
    sub = (sub_type or "").strip()
    if sub in EXACT_MAP:
        return EXACT_MAP[sub]
    return "其他"


def load_city_map():
    m = {}
    with CITY_MAP.open(encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            if row["confidence"] in ("high", "medium") and row["top1_city"]:
                m[row["city_id"]] = row["top1_city"]
    return m


def parse_salary(min_s, max_s):
    try:
        mn, mx = int(min_s), int(max_s)
    except (TypeError, ValueError):
        return None
    if mn == 0 and mx == 0:
        return None
    if mx < mn:
        mn, mx = mx, mn
    if mn <= 0:
        mn = mx
    if mx <= 0 or mx > 200000:
        return None
    return mn, mx


def fmt_time(d):
    d = (d or "").strip()
    if len(d) == 8 and d.isdigit():
        return f"{d[:4]}-{d[4:6]}-{d[6:]}"
    return ""


def main():
    city_map = load_city_map()
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    stats = {"total": 0, "kept": 0, "drop_no_city": 0, "salary_ok": 0,
             "salary_unparsed": 0, "family_counter": {}, "year_counter": {}}
    OUT_CSV.parent.mkdir(parents=True, exist_ok=True)

    fout = OUT_CSV.open("w", encoding="utf-8-sig", newline="")
    fit = OUT_IT.open("w", encoding="utf-8-sig", newline="")
    w = csv.DictWriter(fout, fieldnames=FIELDS)
    w_it = csv.DictWriter(fit, fieldnames=FIELDS)
    w.writeheader()
    w_it.writeheader()

    with SRC.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            p = line.rstrip("\n").split("\t")
            if len(p) < 18:
                continue
            stats["total"] += 1
            cid = p[3].strip()
            city = city_map.get(cid, "")
            if not city:
                stats["drop_no_city"] += 1
                continue

            title = (p[1] or "").strip()
            sub = p[4].strip()
            if sub == "\\N":
                sub = ""
            jd = "\t".join(p[17:]).strip()

            sal = parse_salary(p[7], p[6])
            if sal:
                mn, mx = sal
                raw = f"{mn}-{mx}元/月"
                year = round((mn + mx) / 2 * 12 / 10000, 1)
                stats["salary_ok"] += 1
            else:
                mn = mx = raw = year = ""
                stats["salary_unparsed"] += 1

            fam = guess_family(sub, jd)
            stats["family_counter"][fam] = stats["family_counter"].get(fam, 0) + 1

            key_raw = p[12].strip()
            skills = ""
            if key_raw and key_raw != "null":
                skills = "|".join([k.strip() for k in key_raw.split("|") if k.strip()][:15])

            edu_raw = p[13].strip().replace("\\N", "")
            edu = EDU_MAP.get(edu_raw, "")

            d = parse_ts = fmt_time(p[8])
            stats["year_counter"][parse_ts[:4]] = stats["year_counter"].get(parse_ts[:4], 0) + 1

            row = {
                "job_id": p[0].strip(),
                "source": "zhilian_tianchi",
                "company": "未披露",
                "job_title": title,
                "job_family": fam,
                "city": city,
                "salary_min": mn,
                "salary_max": mx,
                "salary_months": 12 if sal else "",
                "salary_raw": raw,
                "salary_year": year,
                "work_year": WORK_YEAR_MAP.get(p[11].strip(), ""),
                "education": edu,
                "skills": skills,
                "jd_text": jd,
                "company_size": "",
                "publish_time": parse_ts,
                "url": "",
                "crawl_time": now,
            }
            w.writerow(row)
            if fam != "其他":
                w_it.writerow(row)
            stats["kept"] += 1

    fout.close()
    fit.close()

    stats["salary_parse_rate"] = round(stats["salary_ok"] / stats["kept"], 4) if stats["kept"] else 0
    stats["city_coverage"] = round(stats["kept"] / stats["total"], 4) if stats["total"] else 0
    OUT_REPORT.parent.mkdir(parents=True, exist_ok=True)
    OUT_REPORT.write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(stats, ensure_ascii=False, indent=2)[:1500])


if __name__ == "__main__":
    main()
