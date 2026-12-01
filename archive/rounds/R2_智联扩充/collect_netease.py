# -*- coding: utf-8 -*-
"""网易官网岗位采集器（公开接口，限速 + 熔断 + checkpoint 断点续采）"""
import csv
import json
import random
import time
import pathlib
import sys
from datetime import datetime

import requests

API = "https://hr.163.com/api/hr163/position/queryPage"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    "Content-Type": "application/json",
    "Referer": "https://hr.163.com/",
    "Origin": "https://hr.163.com",
}
ROOT = pathlib.Path(r"C:\Users\Wu\Desktop\zhitu-zhice")
OUT_CSV = ROOT / "data" / "raw" / "r1_web" / "netease_jobs.csv"
CKPT = ROOT / "data" / "raw" / "r1_web" / "netease_checkpoint.json"
SKILL_DICT = pathlib.Path(r"C:\Users\Wu\Desktop\职途智策_交付物\R1_合并\skill_dict_merged.csv")

FIELDS = ["job_id", "source", "company", "job_title", "job_family", "city",
          "salary_min", "salary_max", "salary_months", "salary_raw", "salary_year",
          "work_year", "education", "skills", "jd_text", "company_size",
          "publish_time", "url", "crawl_time"]

# 7 大岗位族关键词（按职能名匹配）
FAMILY_RULES = [
    ("算法", ["算法", "机器学习", "深度学习", "数据挖掘", "推荐", "视觉", "NLP", "语音"]),
    ("后端", ["后端", "服务端", "Java", "C++", "Go", "Python", "架构", "中间件", "数据库"]),
    ("前端", ["前端", "Web", "H5", "UI", "客户端", "iOS", "Android", "小程序"]),
    ("测试运维", ["测试", "运维", "SRE", "安全", "DBA", "部署"]),
    ("产品运营", ["产品", "运营", "策划", "增长", "用户研究"]),
    ("数据", ["数据", "BI", "统计", "风控", "报表"]),
    ("设计", ["设计", "视觉", "平面", "交互"]),
]


def load_skill_words():
    words = []
    if not SKILL_DICT.exists():
        return words
    with SKILL_DICT.open(encoding="utf-8-sig") as f:
        r = csv.DictReader(f)
        for row in r:
            for k in ("skill_std", "standard_word", "skill", "word", "标准词"):
                if k in row and row[k]:
                    words.append(row[k].strip())
                    break
    return words


def guess_family(post_type, name):
    text = f"{post_type or ''} {name or ''}"
    for fam, kws in FAMILY_RULES:
        if any(k.lower() in text.lower() for kw in kws for k in [kw]):
            return fam
    return "其他"


def extract_skills(text, words):
    if not text:
        return ""
    hit = [w for w in words if w and w.lower() in text.lower()]
    return "|".join(dict.fromkeys(hit))


def clean_city(names):
    if not names:
        return ""
    first = str(names[0]).strip()
    if not first:
        return ""
    for suf in ("市", "地区", "特别行政区"):
        if first.endswith(suf) and len(first) > len(suf) + 1:
            first = first[: -len(suf)]
    return first


def to_time(ms):
    try:
        return datetime.fromtimestamp(int(ms) / 1000).strftime("%Y-%m-%d")
    except (ValueError, TypeError, OSError):
        return ""


def fetch_page(page):
    r = requests.post(API, headers=HEADERS,
                      json={"currentPage": page, "pageSize": 100}, timeout=25)
    r.raise_for_status()
    data = r.json().get("data") or {}
    return data.get("list") or [], data.get("pages") or 0


def main():
    OUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    skills = load_skill_words()
    state = {"done_pages": 0, "rows": 0, "fail_streak": 0, "last_dt": ""}
    if CKPT.exists():
        state.update(json.loads(CKPT.read_text(encoding="utf-8")))

    start_page = state["done_pages"] + 1
    mode = "a" if OUT_CSV.exists() and state["done_pages"] > 0 else "w"
    f = OUT_CSV.open(mode, encoding="utf-8-sig", newline="")
    w = csv.DictWriter(f, fieldnames=FIELDS)
    if mode == "w":
        w.writeheader()

    total_pages = 0
    try:
        total_pages, _ = 0, 0
        lst, pages = fetch_page(1)
        total_pages = pages
        print(f"total_pages={total_pages}", flush=True)
        if start_page == 1:
            pass
    except Exception as e:
        print("probe_failed", e, flush=True)
        f.close()
        return

    skipped_no_city = 0
    for page in range(start_page, total_pages + 1):
        lst, _ = [], 0
        ok = False
        for attempt in range(3):
            try:
                lst, _ = fetch_page(page)
                ok = True
                break
            except Exception as e:
                print(f"page {page} attempt {attempt+1} err: {e}", flush=True)
                time.sleep(5 * (attempt + 1))
        if not ok:
            state["fail_streak"] += 1
            print(f"page {page} failed, streak={state['fail_streak']}", flush=True)
            if state["fail_streak"] >= 3:
                print("circuit breaker: 3 consecutive failures, stop 30min", flush=True)
                f.close()
                CKPT.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
                time.sleep(1800)
                return
            continue
        state["fail_streak"] = 0

        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        for item in lst:
            city = clean_city(item.get("workPlaceNameList"))
            if not city:
                skipped_no_city += 1
                continue
            req = item.get("requirement") or ""
            desc = item.get("description") or ""
            jd = (desc + "\n" + req).strip()
            row = {
                "job_id": f"netease_{item.get('id')}",
                "source": "netease_official",
                "company": "网易",
                "job_title": (item.get("name") or "").strip(),
                "job_family": guess_family(item.get("firstPostTypeName"), item.get("name")),
                "city": city,
                "salary_min": "",
                "salary_max": "",
                "salary_months": "",
                "salary_raw": "",
                "salary_year": "",
                "work_year": (item.get("reqWorkYearsName") or "").strip(),
                "education": (item.get("reqEducationName") or "").strip(),
                "skills": extract_skills(jd, skills),
                "jd_text": jd,
                "company_size": "",
                "publish_time": to_time(item.get("updateTime")),
                "url": "",
                "crawl_time": now,
            }
            w.writerow(row)
            state["rows"] += 1

        state["done_pages"] = page
        state["last_dt"] = now
        if page % 10 == 0:
            f.flush()
            CKPT.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
            print(f"progress {page}/{total_pages} rows={state['rows']}", flush=True)
        time.sleep(random.uniform(1.5, 3.0))

    f.close()
    CKPT.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    print(f"DONE pages={total_pages} rows={state['rows']} skipped_no_city={skipped_no_city}", flush=True)


if __name__ == "__main__":
    main()
