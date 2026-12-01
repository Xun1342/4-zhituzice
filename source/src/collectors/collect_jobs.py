"""R2-3 招聘岗位采集器（主源：牛客校招/社招/实习三入口）。

设计约束（对齐项目 R2-3 规格）：
- 6 城 × 7 族 = 42 组合为 stage1 最小集；stage2 用同族多关键词扩量；
- 站内 page 参数无效（实测分页不生效），改用「同族多关键词 + 三入口」扩量，
  等效于同一组合的多页覆盖，且每次请求间隔 1.5–3.0s 随机；
- 单站点滑动窗口 ≤300 次/小时；
- 连续 3 次失败熔断 30 分钟并落盘 checkpoint；
- checkpoint 支持断点续采，去重键 md5(company+job_title+city+salary_raw)；
- 输出严格 19 字段、utf-8-sig；解析失败不写 0，salary_* 置空并标 unparsed。

运行：
    python -m src.collectors.collect_jobs --stage stage1
    python -m src.collectors.collect_jobs --stage stage2
    python -m src.collectors.collect_jobs --stage stage3
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
import re
import sys
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.collectors.parse_salary import parse_salary, in_sane_range  # noqa: E402

CONTRACT = [
    "job_id", "source", "company", "job_title", "job_family", "city",
    "salary_min", "salary_max", "salary_months", "salary_raw", "salary_year",
    "work_year", "education", "skills", "jd_text", "company_size",
    "publish_time", "url", "crawl_time",
]

RAW_DIR = ROOT / "data" / "raw" / "r2"
RAW_DIR.mkdir(parents=True, exist_ok=True)
CKPT = RAW_DIR / "checkpoint.json"
OUT_CSV = RAW_DIR / "nowcoder_jobs.csv"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
CST = timezone(timedelta(hours=8))

CITIES = ["北京", "上海", "深圳", "杭州", "广州", "福州"]

FAMILIES = {
    "后端": ["Java", "后端开发", "Python"],
    "前端": ["前端", "Web前端", "React"],
    "算法": ["算法", "机器学习", "推荐算法"],
    "数据": ["数据分析", "数据开发", "大数据"],
    "测试": ["测试", "自动化测试", "软件测试"],
    "运维": ["运维", "运维开发", "系统运维"],
    "产品": ["产品经理", "产品运营", "产品"],
}

ENTRIES = {
    "school": "https://www.nowcoder.com/jobs/school/jobs",
    "fulltime": "https://www.nowcoder.com/jobs/fulltime/center",
    "intern": "https://www.nowcoder.com/jobs/intern/center",
}

# stage4/5 用的扩展关键词表：同族细分词，用于在城市维度上做组合扩量
FAMILY_KW_BIG = {
    "后端": ["Java", "Java开发", "后端", "后端开发", "Python", "Go", "Golang",
             "C++", "C语言", "PHP", "Node.js", "服务端", "微服务", "Spring",
             "架构师", "中间件"],
    "前端": ["前端", "Web前端", "React", "Vue", "小程序", "移动端", "Android",
             "iOS", "Flutter", "前端开发", "H5", "客户端", "跨端"],
    "算法": ["算法", "机器学习", "深度学习", "NLP", "计算机视觉", "推荐算法",
             "搜索算法", "大模型", "LLM", "数据挖掘", "语音识别", "风控算法"],
    "数据": ["数据分析", "数据开发", "大数据", "数据仓库", "ETL", "BI",
             "数据科学", "报表开发", "数仓", "数据治理", "数据标注"],
    "测试": ["测试", "测试开发", "自动化测试", "性能测试", "功能测试",
             "接口测试", "安全测试", "QA", "测试工程师"],
    "运维": ["运维", "运维开发", "SRE", "DevOps", "系统运维", "网络运维",
             "云平台", "Kubernetes", "数据库运维", "IT支持"],
    "产品": ["产品经理", "产品运营", "产品", "产品助理", "B端产品",
             "C端产品", "商业化产品", "数据产品", "AI产品", "策略产品"],
}

RATE_LIMIT = 300       # 次/小时/站点
RATE_WINDOW = 3600
FAIL_LIMIT = 3
COOLDOWN = 1800        # 30 分钟
GAP = (1.5, 3.0)


# ---------------------------------------------------------------- 基础设施
class Checkpoint:
    def __init__(self, path: Path):
        self.path = path
        self.data = {
            "done": [],            # 已完成的任务键
            "seen": [],            # 已写入的 md5
            "fail_streak": 0,
            "cooldown_until": 0,
            "req_window": [],      # 请求时间戳
            "rows_written": 0,
            "requests_total": 0,
        }
        if path.exists():
            try:
                self.data.update(json.loads(path.read_text(encoding="utf-8")))
            except Exception:
                pass
        self.seen = set(self.data["seen"])
        self.done = set(self.data["done"])

    def save(self):
        self.data["seen"] = list(self.seen)
        self.data["done"] = list(self.done)
        self.path.write_text(
            json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")

    # ---- 限流
    def acquire(self):
        now = time.time()
        win = [t for t in self.data["req_window"] if now - t < RATE_WINDOW]
        if len(win) >= RATE_LIMIT:
            wait = RATE_WINDOW - (now - win[0]) + random.uniform(5, 15)
            print(f"[限流] 窗口内已达 {len(win)} 次，等待 {wait/60:.1f} 分钟")
            time.sleep(wait)
            now = time.time()
            win = [t for t in self.data["req_window"] if now - t < RATE_WINDOW]
        win.append(now)
        self.data["req_window"] = win
        self.data["requests_total"] = self.data.get("requests_total", 0) + 1

    # ---- 熔断
    def trip_if_needed(self):
        if self.data["fail_streak"] >= FAIL_LIMIT:
            self.data["cooldown_until"] = time.time() + COOLDOWN
            self.data["fail_streak"] = 0
            self.save()
            raise SystemExit(
                f"[熔断] 连续 {FAIL_LIMIT} 次失败，已冻结 30 分钟并保存断点；"
                "请稍后重跑同一 stage 续采。")

    def check_cooldown(self):
        remain = self.data["cooldown_until"] - time.time()
        if remain > 0:
            raise SystemExit(f"[熔断中] 还需等待 {remain/60:.1f} 分钟")


# ---------------------------------------------------------------- 抓取
def fetch(entry: str, keyword: str | None, city: str | None, ckpt: Checkpoint) -> list[dict]:
    ckpt.check_cooldown()
    ckpt.acquire()
    params = {}
    if keyword:
        params["search"] = keyword
    if city:
        params["city"] = city
    url = ENTRIES[entry]
    try:
        r = requests.get(url, params=params, headers={
            "User-Agent": UA,
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Referer": "https://www.nowcoder.com/jobs/recommend/campus",
        }, timeout=25)
        if r.status_code != 200:
            ckpt.data["fail_streak"] += 1
            print(f"  ! HTTP {r.status_code}")
            ckpt.trip_if_needed()
            return []
        jobs = extract_jobs(r.text)
        ckpt.data["fail_streak"] = 0
        return jobs
    except SystemExit:
        raise
    except Exception as exc:
        ckpt.data["fail_streak"] += 1
        print(f"  ! {type(exc).__name__}: {exc}")
        ckpt.trip_if_needed()
        return []
    finally:
        time.sleep(random.uniform(*GAP))   # 随机抖动，禁固定 sleep


def extract_jobs(html: str) -> list[dict]:
    """从 SSR 的 window.__INITIAL_STATE__ 中提取岗位节点。"""
    m = re.search(r"window\.__INITIAL_STATE__\s*=\s*", html)
    if not m:
        return []
    start, depth, i, in_str, esc = m.end(), 0, m.end(), False, False
    while i < len(html):
        ch = html[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    break
        i += 1
    try:
        root = json.loads(html[start:i + 1])
    except Exception:
        return []
    out = []

    def walk(n):
        if isinstance(n, dict):
            if n.get("jobName") and "jobCity" in n:
                out.append(n)
            for v in n.values():
                walk(v)
        elif isinstance(n, list):
            for v in n:
                walk(v)

    walk(root)
    return merge_by_id(out)


def merge_by_id(nodes: list[dict]) -> list[dict]:
    """SSR 中同一岗位会出现「外层卡片节点」与「内层 data 节点」两份，
    字段互补；按 id 合并，取并集，避免同一条岗位被写两次。"""
    merged: dict = {}
    order: list = []
    for n in nodes:
        flat = {k: v for k, v in n.items() if k != "data"}
        if isinstance(n.get("data"), dict):
            for k, v in n["data"].items():
                if k not in flat or not flat.get(k):
                    flat[k] = v
        jid = flat.get("id")
        if not jid:
            continue
        if jid not in merged:
            merged[jid] = flat
            order.append(jid)
        else:
            for k, v in flat.items():
                if (not merged[jid].get(k)) and v not in (None, "", [], {}):
                    merged[jid][k] = v
    return [merged[j] for j in order]


# ---------------------------------------------------------------- 映射
def clean_city(raw: str) -> str:
    """只保留二级市名，去“市”，多城市取第一个。"""
    if not raw:
        return ""
    first = re.split(r"[,，、/|]", str(raw))[0].strip()
    first = first.replace("市", "").replace("特别行政区", "")
    return first


def parse_jd(node: dict) -> tuple[str, str]:
    """返回 (jd_text, skills)。ext 内是 JSON，含 requirements / infos。"""
    raw = node.get("ext") or ""
    req = info = ""
    try:
        ext = json.loads(raw) if isinstance(raw, str) and raw.strip().startswith("{") else {}
        req = ext.get("requirements") or ""
        info = ext.get("infos") or ""
    except Exception:
        pass
    jd = "\n".join(x for x in (info, req) if x).strip()
    return jd, req


SKILL_VOCAB = [
    "Java", "Python", "C++", "Go", "JavaScript", "TypeScript", "React", "Vue",
    "Spring", "MySQL", "Redis", "Kafka", "Hadoop", "Spark", "Flink", "Hive",
    "Linux", "Docker", "Kubernetes", "Nginx", "TensorFlow", "PyTorch",
    "SQL", "MongoDB", "Elasticsearch", "SpringBoot", "MyBatis", "HTML", "CSS",
]


def extract_skills(jd: str) -> str:
    hits = [s for s in SKILL_VOCAB if re.search(re.escape(s), jd, re.I)]
    return "|".join(hits)


def salary_of(node: dict) -> tuple[str, float | int | None, float | int | None, int, str]:
    """优先 salaryShow 原文；回退 salaryMin/salaryMax 拼接。返回 raw 与解析结果。"""
    raw = (node.get("salaryShow") or node.get("salaryText") or "").strip()
    if not raw:
        mn, mx = node.get("salaryMin"), node.get("salaryMax")
        if mn and mx:
            unit = "K" if node.get("salaryType") in (1, 2, None) else "元"
            raw = f"{mn}-{mx}{unit}"
    if not raw:
        return "", None, None, 0, "unparsed"
    lo, hi, months, status = parse_salary(raw)
    return raw, lo, hi, months, status


def s(v) -> str:
    return str(v).strip() if v is not None else ""


def to_record(node: dict, family: str, entry: str, city_hint: str | None) -> dict | None:
    city = clean_city(s(node.get("jobCity")) or city_hint or "")
    if not city:                      # 缺城市直接剔除，不做全国默认
        return None

    job_id = node.get("id") or (node.get("data") or {}).get("id")
    title = s(node.get("jobName"))
    if not job_id or not title:
        return None

    company = (s(node.get("companyNameText")) or s(node.get("companyName"))
               or s((node.get("company") or {}).get("companyName"))
               or s((node.get("data") or {}).get("companyName")))

    raw, lo, hi, months, status = salary_of(node)
    jd, req = parse_jd(node)
    if not jd:
        jd = s(node.get("jobStrength"))

    ts = node.get("createTime") or node.get("updateTime")
    publish = ""
    if isinstance(ts, (int, float)) and ts > 0:
        publish = datetime.fromtimestamp(ts / 1000, CST).strftime("%Y-%m-%d")

    edu = ""
    work_year = ""

    mid = None
    if lo is not None and hi is not None:
        mid = round((lo + hi) / 2, 2)

    return {
        "job_id": f"nk_{job_id}",
        "source": f"nowcoder_{entry}",
        "company": company,
        "job_title": title,
        "job_family": family,
        "city": city,
        "salary_min": lo if lo is not None else "",
        "salary_max": hi if hi is not None else "",
        "salary_months": months if status != "unparsed" else "",
        "salary_raw": raw,
        "salary_year": mid if mid is not None else "",
        "work_year": work_year,
        "education": edu,
        "skills": extract_skills(jd),
        "jd_text": jd.replace("\r", " ").replace("\n", " ⏎ ")[:2000],
        "company_size": s(node.get("scale")) or s(node.get("companyScale")),
        "publish_time": publish,
        "url": f"https://www.nowcoder.com/jobs/detail/{job_id}",
        "crawl_time": datetime.now(CST).strftime("%Y-%m-%d %H:%M:%S"),
    }


def dedupe(rec: dict) -> str:
    key = f"{rec['company']}{rec['job_title']}{rec['city']}{rec['salary_raw']}"
    return hashlib.md5(key.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- 任务编排
def build_tasks(stage: str) -> list[tuple[str, str, str | None, str | None, str]]:
    """返回 (task_key, entry, keyword, city, family)。"""
    tasks = []
    if stage == "stage1":
        for city in CITIES:
            for fam, kws in FAMILIES.items():
                tasks.append((f"s1|{city}|{fam}|{kws[0]}", "school", kws[0], city, fam))
    elif stage == "stage2":
        for city in CITIES:
            for fam, kws in FAMILIES.items():
                for kw in kws[1:]:
                    tasks.append((f"s2|{city}|{fam}|{kw}", "school", kw, city, fam))
    elif stage == "stage3":
        for entry in ("fulltime", "intern"):
            for fam, kws in FAMILIES.items():
                for kw in kws[:2]:
                    tasks.append((f"s3|{entry}|{fam}|{kw}", entry, kw, None, fam))
    elif stage == "stage4":            # 细分关键词 × 全国（不传 city）
        for fam, kws in FAMILY_KW_BIG.items():
            for kw in kws:
                tasks.append((f"s4|{fam}|{kw}", "school", kw, None, fam))
    elif stage == "stage5":            # 细分关键词 × 6 城
        for city in CITIES:
            for fam, kws in FAMILY_KW_BIG.items():
                for kw in kws:
                    tasks.append((f"s5|{city}|{fam}|{kw}", "school", kw, city, fam))
    else:
        raise SystemExit(f"未知 stage: {stage}")
    return tasks


def run(stage: str, limit: int | None):
    ckpt = Checkpoint(CKPT)
    tasks = build_tasks(stage)
    todo = [t for t in tasks if t[0] not in ckpt.done]
    print(f"[{stage}] 任务 {len(tasks)} 个，待采 {len(todo)} 个，"
          f"已完成 {len(tasks)-len(todo)} 个，已有记录 {len(ckpt.seen)} 条")

    new_file = not OUT_CSV.exists()
    f = OUT_CSV.open("a", newline="", encoding="utf-8-sig")
    w = csv.DictWriter(f, fieldnames=CONTRACT)
    if new_file:
        w.writeheader()

    added = dup = drop = unparsed = 0
    try:
        for n, (key, entry, kw, city, fam) in enumerate(todo, 1):
            if limit and n > limit:
                print(f"[暂停] 达到本次上限 {limit} 个任务，断点已保存")
                break
            print(f"[{n}/{len(todo)}] {key}")
            jobs = fetch(entry, kw, city, ckpt)
            got = 0
            for node in jobs:
                rec = to_record(node, fam, entry, city)
                if rec is None:
                    drop += 1
                    continue
                h = dedupe(rec)
                if h in ckpt.seen:
                    dup += 1
                    continue
                if rec["salary_year"] == "":
                    unparsed += 1
                ckpt.seen.add(h)
                w.writerow(rec)
                got += 1
                added += 1
            f.flush()
            print(f"    解析 {len(jobs)} 条 → 新增 {got} 条")
            ckpt.done.add(key)
            ckpt.data["rows_written"] = added
            ckpt.save()
    except KeyboardInterrupt:
        print("[中断] 用户中断，checkpoint 已保存")
    finally:
        f.close()
        ckpt.save()

    print(f"\n[{stage}] 新增 {added} 条，重复 {dup} 条，缺字段剔除 {drop} 条，"
          f"薪资待解析 {unparsed} 条")
    print(f"累计去重记录 {len(ckpt.seen)} 条，Cumulative 请求 {ckpt.data['requests_total']} 次")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", default="stage1",
                    choices=["stage1", "stage2", "stage3", "stage4", "stage5"])
    ap.add_argument("--limit", type=int, default=None,
                    help="本次最多跑几个任务（分批执行用）")
    args = ap.parse_args()
    run(args.stage, args.limit)


if __name__ == "__main__":
    main()
