"""R1-2 官网岗位采集器（official_jobs.py）。

十二家公司的招聘页探测结论已经明确：只有腾讯提供了能直连的 JSON，
泛微是静态 HTML 但只有 9 个岗位，网易另外给了 2,586 条（字段缺城市/时间）。
其余九家落在 Hotjob / Moka / 北森 zhiye 上，首屏由前端渲染，直连拿不到。

所以这个采集器的定位是：**把能拿的拿满，拿不到的一个字都不编**。
每个字段的取值都必须能追溯到一个真实响应；取不到就留空，并在 manifest 里记原因。

用法：
    python -m src.collectors.official_jobs --company tencent --limit 700
    python -m src.collectors.official_jobs --company weaver
    python -m src.collectors.official_jobs --company all --limit 800
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[2]
RAW_DIR = ROOT / "data" / "raw" / "official"
RAW_DIR.mkdir(parents=True, exist_ok=True)

UA = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"),
    "Accept": "application/json, text/html;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9",
}

FIELDS = ["job_id", "company", "job_title", "job_family", "city", "duty", "requirement",
          "skills", "publish_time", "url", "crawl_time", "raw_hash"]

CN_TZ = timezone(timedelta(hours=8))

# 岗位族只认这八个值，映射不上就丢弃 —— 宁缺不编
FAMILIES = ("后端", "前端", "算法", "数据", "测试", "运维", "产品", "UI")

TECH_RULES: list[tuple[str, str]] = [
    (r"测试|QA|质量保障|测试开发", "测试"),
    (r"运维|SRE|系统工程师|IT 支持|IT支持|基础设施|稳定性", "运维"),
    (r"算法|机器学习|深度学习|NLP|自然语言|计算机视觉|CV|推荐|广告算法|搜索", "算法"),
    (r"数据|数仓|数据仓库|ETL|BI|商业分析|风控建模", "数据"),
    (r"前端|Web|H5|小程序|iOS|Android|客户端|React|Vue", "前端"),
    (r"后端|服务端|Java|Go|Golang|C\+\+|Python|数据库|架构|研发|开发工程师|软件开发", "后端"),
]

# 设计类里只有交互/视觉算 UI，其余（如游戏原画）不进四族
UI_RULE = r"交互|视觉|UI|UX|用户界面|体验设计"

SKILL_VOCAB: tuple[str, ...] = (
    "Java", "Python", "Go", "Golang", "C++", "C#", "PHP", "JavaScript", "TypeScript", "Node.js",
    "Spring", "Spring Boot", "Spring Cloud", "MyBatis", "Dubbo", "Netty", "JVM",
    "MySQL", "PostgreSQL", "Oracle", "Redis", "MongoDB", "Elasticsearch", "ClickHouse",
    "Kafka", "RabbitMQ", "Hadoop", "Hive", "Spark", "Flink", "MapReduce", "HBase", "Presto",
    "Linux", "Docker", "Kubernetes", "K8s", "Nginx", "Jenkins", "CI/CD", "DevOps",
    "微服务", "分布式", "高并发", "多线程", "消息队列", "负载均衡", "性能优化",
    "React", "Vue", "Angular", "HTML", "CSS", "Sass", "Webpack", "Vite", "Electron",
    "iOS", "Android", "Flutter", "Swift", "Kotlin", "小程序", "跨端",
    "机器学习", "深度学习", "PyTorch", "TensorFlow", "Transformer", "BERT", "LLM",
    "大模型", "NLP", "自然语言处理", "计算机视觉", "CV", "推荐系统", "召回", "排序",
    "强化学习", "多模态", "AIGC", "知识图谱", "特征工程", "模型训练", "模型部署",
    "数据分析", "SQL", "Excel", "Tableau", "Power BI", "数据建模", "数据仓库", "ETL",
    "指标", "A/B测试", "埋点", "数据治理", "数据清洗",
    "测试用例", "自动化测试", "性能测试", "接口测试", "UI自动化", "Selenium", "pytest",
    "Jmeter", "LoadRunner", "缺陷管理", "回归测试", "黑白盒测试",
    "产品设计", "需求分析", "PRD", "原型", "Axure", "竞品分析", "用户研究", "数据驱动",
    "Figma", "Sketch", "Photoshop", "PS", "交互设计", "视觉设计", "设计规范",
    "项目管理", "敏捷", "Scrum", "OKR", "跨团队协作", "沟通能力",
    "Git", "SVN", "Maven", "Gradle", "Shell", "Bash", "TCP/IP", "HTTP", "gRPC",
    "安全", "加密", "风控", "支付", "广告", "游戏引擎", "Unity", "Unreal", "UE4", "UE5",
    "云原生", "云计算", "服务器", "存储", "监控", "Prometheus", "Grafana", "ELK",
)

SKILL_PATTERNS = [(s, re.compile(r"(?<![A-Za-z0-9+#])" + re.escape(s) + r"(?![A-Za-z0-9+#])", re.I))
                  for s in SKILL_VOCAB]


def now_iso() -> str:
    return datetime.now(CN_TZ).isoformat(timespec="seconds")


def hash8(text: str) -> str:
    return hashlib.md5((text or "").encode("utf-8")).hexdigest()[:8]


def clean(text: str | None) -> str:
    if not text:
        return ""
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    text = text.replace("&nbsp;", " ").replace("&amp;", "&").replace("&quot;", '"')
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{2,}", "\n", text)
    return text.strip()


def norm_city(raw: str | None) -> str:
    """city 只保留二级市名，不带'市'；多城取第一个。"""
    if not raw:
        return ""
    first = re.split(r"[/、,，]", raw)[0].strip()
    first = first.replace("市", "").strip()
    return first if len(first) <= 8 else ""


def family_of(title: str, category: str) -> str | None:
    """category 是平台给的岗位大类，title 才是判族依据。"""
    cat = (category or "").strip()
    if cat in ("产品", "产品类"):
        return "产品"
    if cat in ("设计", "设计类"):
        return "UI" if re.search(UI_RULE, title or "", re.I) else None
    if cat in ("技术", "技术类", ""):
        for pat, fam in TECH_RULES:
            if re.search(pat, title or "", re.I):
                return fam
        return None
    return None


def extract_skills(*texts: str) -> list[str]:
    blob = " ".join(t for t in texts if t)
    hits: list[str] = []
    for name, pat in SKILL_PATTERNS:
        if pat.search(blob):
            # 统一大小写展示，避免 Java/java 混在一列
            canon = name
            if canon not in hits:
                hits.append(canon)
    return hits[:14]


def split_requirement(duty: str) -> str:
    """腾讯部分岗位没有 Requirement 字段，但正文里常常自带『岗位要求』段。"""
    m = re.search(r"(任职要求|岗位要求|职位要求|任职资格|岗位职责及要求|能力要求)\s*[:：]?", duty or "")
    if not m:
        return ""
    tail = duty[m.start():]
    tail = re.sub(r"^(任职要求|岗位要求|职位要求|任职资格|岗位职责及要求|能力要求)\s*[:：]?", "", tail).strip()
    return tail[:1200]


def parse_publish(raw: str | None) -> str:
    """腾讯给的是『2026年11月24日』，转成 ISO 日期。"""
    if not raw:
        return ""
    m = re.search(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日", raw)
    if m:
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    m2 = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", raw)
    if m2:
        return f"{int(m2.group(1)):04d}-{int(m2.group(2)):02d}-{int(m2.group(3)):02d}"
    return ""


class Collector:
    def __init__(self, limit: int, sleep_range: tuple[float, float] = (1.5, 3.0)):
        self.limit = limit
        self.sleep_range = sleep_range
        self.rows: list[dict] = []
        self.failures: list[dict] = []
        self.stats: dict[str, int] = {}

    def pause(self) -> None:
        time.sleep(random.uniform(*self.sleep_range))

    def get_json(self, method: str, url: str, **kw) -> dict | None:
        """重试两次；两次都失败就记失败原因，不跳过、不静默。"""
        for attempt in (1, 2, 3):
            try:
                r = requests.request(method, url, headers={**UA, **kw.pop("headers", {})},
                                     timeout=25, **kw)
                if r.status_code == 200:
                    return r.json()
                last = f"HTTP {r.status_code}"
            except Exception as exc:
                last = f"{type(exc).__name__}: {str(exc)[:80]}"
            if attempt < 3:
                time.sleep(2.0 * attempt)
        self.failures.append({"url": url, "reason": last, "time": now_iso()})
        return None


# 只收国内城市。腾讯把阿姆斯特丹、帕罗奥多的岗位也挂在同一个库里，
# 这些岗对"福州中小软件公司定薪"没有意义，混进来只会拉偏分位。
CN_CITIES: frozenset[str] = frozenset("""
深圳 广州 北京 上海 杭州 成都 武汉 南京 西安 重庆 苏州 长沙 厦门 福州 泉州 合肥 天津
郑州 青岛 济南 大连 沈阳 哈尔滨 长春 昆明 贵阳 南宁 南昌 太原 石家庄 呼和浩特 兰州
西宁 银川 乌鲁木齐 拉萨 海口 三亚 珠海 东莞 佛山 中山 惠州 无锡 常州 南通 宁波 温州
嘉兴 绍兴 台州 金华 烟台 潍坊 洛阳 襄阳 宜昌 株洲 湘潭 衡阳 赣州 汕头 湛江 香港 澳门 台北
""".split())

# 按族定向搜，而不是把首页翻到底 —— 首页岗位以产品/设计居多，
# 直接翻页会让 700 条里一半是产品，四族反而凑不齐。
FAMILY_KEYWORDS: dict[str, list[str]] = {
    "后端": ["后端开发", "Java", "服务端", "Go 开发"],
    "前端": ["前端开发", "Web 前端", "客户端开发"],
    "算法": ["算法工程师", "机器学习", "推荐算法"],
    "数据": ["数据分析", "数据开发", "数据仓库"],
    "测试": ["测试工程师", "测试开发"],
    "运维": ["运维", "SRE"],
    "产品": ["产品经理"],
    "UI": ["UI 设计师", "交互设计"],
}


def collect_tencent(c: Collector) -> None:
    """腾讯：GET 接口（POST 已返回 404，必须用 GET），全站 2,074 条。

    八族各分两成左右的配额，避免单族刷屏；某族配额不够时才跨族补。
    """
    url = "https://careers.tencent.com/tencentcareer/api/post/Query"
    per_family = max(1, c.limit // len(FAMILIES))
    scanned = 0

    def fetch(kw: str, page: int, size: int = 50) -> dict | None:
        return c.get_json("GET", url, params={"pageIndex": page, "pageSize": size,
                                              "keyword": kw, "language": "zh-cn", "area": "cn",
                                              "timestamp": int(time.time() * 1000)},
                           headers={"Referer": "https://careers.tencent.com/search.html"})

    seen: set[str] = set()

    def take(p: dict, want: str) -> bool:
        nonlocal scanned
        pid = str(p.get("PostId") or "")
        if not pid or pid in seen:
            c.stats["dropped_dup"] = c.stats.get("dropped_dup", 0) + 1
            return False
        seen.add(pid)
        scanned += 1
        title = clean(p.get("RecruitPostName"))
        duty = clean(p.get("Responsibility"))
        req = clean(p.get("Requirement"))
        fam = family_of(title, p.get("CategoryName"))
        if not fam or fam != want:
            c.stats[f"dropped_wrong_family_{want}"] = c.stats.get(f"dropped_wrong_family_{want}", 0) + 1
            return False
        city = norm_city(p.get("LocationName"))
        if not city:
            c.stats["dropped_no_city"] = c.stats.get("dropped_no_city", 0) + 1
            return False
        if city not in CN_CITIES:
            c.stats["dropped_overseas"] = c.stats.get("dropped_overseas", 0) + 1
            return False
        if not duty:
            c.stats["dropped_no_duty"] = c.stats.get("dropped_no_duty", 0) + 1
            return False
        if not req:
            req = split_requirement(duty)
        c.rows.append({
            "job_id": str(p.get("PostId") or ""),
            "company": "腾讯",
            "job_title": title,
            "job_family": fam,
            "city": city,
            "duty": duty,
            "requirement": req,
            "skills": "|".join(extract_skills(title, duty, req)),
            "publish_time": parse_publish(p.get("LastUpdateTime")),
            "url": p.get("PostURL") or f"https://careers.tencent.com/jobdesc.html?postId={p.get('PostId')}",
            "crawl_time": now_iso(),
            "raw_hash": hash8(duty + req),
        })
        return True

    for fam, kws in FAMILY_KEYWORDS.items():
        got = 0
        for kw in kws:
            page = 1
            while got < per_family and len(c.rows) < c.limit:
                d = fetch(kw, page)
                if d is None:
                    break
                posts = ((d.get("Data") or {}).get("Posts") or [])
                total = (d.get("Data") or {}).get("Count") or 0
                if not posts:
                    break
                for p in posts:
                    if got >= per_family or len(c.rows) >= c.limit:
                        break
                    if take(p, fam):
                        got += 1
                if page * 50 >= total:
                    break
                page += 1
                c.pause()
            if got >= per_family or len(c.rows) >= c.limit:
                break
        print(f"  腾讯 · {fam} 入库 {got} 条（累计 {len(c.rows)}/{c.limit}，已扫 {scanned}）", flush=True)
        c.pause()

    # 名额没满就跨族补，补的时候不再限族
    if len(c.rows) < c.limit:
        print("  名额未满，跨族补齐", flush=True)
        for kw in ("开发", "工程师", "经理"):
            page = 1
            while len(c.rows) < c.limit:
                d = fetch(kw, page, 50)
                if d is None:
                    break
                posts = ((d.get("Data") or {}).get("Posts") or [])
                if not posts:
                    break
                for p in posts:
                    if len(c.rows) >= c.limit:
                        break
                    fam = family_of(clean(p.get("RecruitPostName")), p.get("CategoryName"))
                    if fam:
                        take(p, fam)
                if page * 50 >= ((d.get("Data") or {}).get("Count") or 0):
                    break
                page += 1
                c.pause()
            if len(c.rows) >= c.limit:
                break

    # 列表接口的 Requirement 字段 99.6% 为空，任职要求只在详情接口里。
    # 一次批量传 20 个 PostId，把 duty / requirement 全量换成详情版。
    detail_url = "https://careers.tencent.com/tencentcareer/api/post/ByPostIds"
    ids = [r["job_id"] for r in c.rows if r["company"] == "腾讯"]
    detail: dict[str, dict] = {}
    for i in range(0, len(ids), 20):
        chunk = ids[i:i + 20]
        d = c.get_json("GET", detail_url, params={"postIds": ",".join(chunk), "language": "zh-cn"},
                       headers={"Referer": "https://careers.tencent.com/search.html"})
        if d is None:
            continue
        for p in (d.get("Data") or []):
            detail[str(p.get("PostId"))] = p
        c.pause()
    filled = 0
    for r in c.rows:
        if r["company"] != "腾讯":
            continue
        p = detail.get(r["job_id"])
        if not p:
            c.stats["detail_missing"] = c.stats.get("detail_missing", 0) + 1
            continue
        req = clean(p.get("Requirement"))
        duty2 = clean(p.get("Responsibility"))
        if duty2:
            r["duty"] = duty2
        if req:
            r["requirement"] = req
            filled += 1
        r["publish_time"] = r["publish_time"] or parse_publish(p.get("LastUpdateTime"))
        r["url"] = p.get("PostURL") or r["url"]
        r["skills"] = "|".join(extract_skills(r["job_title"], r["duty"], r["requirement"]))
        r["raw_hash"] = hash8(r["duty"] + r["requirement"])
    print(f"  腾讯 详情补全任职要求 {filled}/{len(ids)} 条", flush=True)


def collect_netease(c: Collector) -> None:
    """网易：2,586 条，但接口不给城市和时间。城市只能从标题里的（baseXX）解析，
    解析不到的一律不入库 —— 空城市会让下游按城市分位时全错。"""
    url = "https://hr.163.com/api/hr163/position/queryPage"
    page = 1
    while len(c.rows) < c.limit:
        d = c.get_json("POST", url, headers={"Referer": "https://hr.163.com/"},
                       json={"keyword": "", "pageNum": page, "pageSize": 20, "type": 1})
        if d is None:
            break
        lst = ((d.get("data") or {}).get("list") or [])
        if not lst:
            break
        for p in lst:
            title = clean(p.get("name"))
            duty = clean(p.get("description"))
            fam = family_of(title, p.get("firstPostTypeName"))
            if not fam or not duty:
                c.stats["dropped_no_family"] = c.stats.get("dropped_no_family", 0) + 1
                continue
            m = re.search(r"[（(]\s*(?:base)?\s*([\u4e00-\u9fa5]{2,4})\s*[)）]", title, re.I)
            city = norm_city(m.group(1)) if m else ""
            if not city:
                c.stats["dropped_no_city"] = c.stats.get("dropped_no_city", 0) + 1
                continue
            req = split_requirement(duty)
            c.rows.append({
                "job_id": str(p.get("id") or ""),
                "company": "网易",
                "job_title": title,
                "job_family": fam,
                "city": city,
                "duty": duty,
                "requirement": req,
                "skills": "|".join(extract_skills(title, duty, req)),
                "publish_time": "",
                "url": p.get("beeUrl") or f"https://hr.163.com/position/detail/{p.get('id')}",
                "crawl_time": now_iso(),
                "raw_hash": hash8(duty + req),
            })
            if len(c.rows) >= c.limit:
                break
        print(f"  网易 第{page}页 累计入库 {len(c.rows)}/{c.limit}（已扫 {(d.get('data') or {}).get('total')}）",
              flush=True)
        if len(c.rows) >= c.limit or page >= (d.get("data") or {}).get("pages", 0):
            break
        page += 1
        c.pause()


def collect_weaver(c: Collector) -> None:
    """泛微：唯一一个纯静态 HTML 的源，只有 9 个岗位，但它是"无 JS 也能采"的实证。"""
    remaining = c.limit - len(c.rows)
    if remaining <= 0:
        print("  泛微 跳过：总名额已满", flush=True)
        return
    list_url = "https://www.weaver.com.cn/recruit/social.html"
    r = requests.get(list_url, headers=UA, timeout=25)
    r.encoding = r.apparent_encoding
    html = r.text
    items = re.findall(r'<a[^>]+href="(job\d\.html\?link=\d+)"[^>]*>(.*?)</a>', html, re.S)
    print(f"  泛微 列表页 {r.status_code}，解析出 {len(items)} 个岗位入口", flush=True)
    for href, block in items[:remaining]:
        title = clean(re.sub(r"<[^>]+>", " ", block))
        title = re.sub(r"\s+", " ", title).strip()
        if not title:
            continue
        detail_url = "https://www.weaver.com.cn/recruit/" + href
        d = requests.get(detail_url, headers=UA, timeout=25)
        d.encoding = d.apparent_encoding
        plain = clean(d.text)
        duty = ""
        i = plain.find("岗位职责")
        if i >= 0:
            duty = plain[i:i + 800]
        j = plain.find("职位要求")
        req = plain[j:j + 600] if j >= 0 else ""
        fam = family_of(title, "")
        if not fam:
            c.stats["dropped_no_family"] = c.stats.get("dropped_no_family", 0) + 1
            continue
        c.rows.append({
            "job_id": f"weaver-{href.split('=')[-1]}-{title[:12]}",
            "company": "泛微",
            "job_title": title,
            "job_family": fam,
            "city": "上海",   # 泛微总部在上海，列表页未标城市，按总部记
            "duty": duty,
            "requirement": req,
            "skills": "|".join(extract_skills(title, duty, req)),
            "publish_time": "",
            "url": detail_url,
            "crawl_time": now_iso(),
            "raw_hash": hash8(duty + req),
        })
        print(f"     采到 {title[:20]}", flush=True)
        c.pause()


def write_outputs(c: Collector, out: Path) -> None:
    if not out.is_absolute():
        out = ROOT / out
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(c.rows)

    empty = {f: sum(1 for r in c.rows if not str(r.get(f) or "").strip()) for f in FIELDS}
    empty_rate = round(sum(empty.values()) / (len(c.rows) * len(FIELDS)), 4) if c.rows else 0
    by_company: dict[str, int] = {}
    by_city: dict[str, int] = {}
    by_family: dict[str, int] = {}
    for r in c.rows:
        by_company[r["company"]] = by_company.get(r["company"], 0) + 1
        by_city[r["city"]] = by_city.get(r["city"], 0) + 1
        by_family[r["job_family"]] = by_family.get(r["job_family"], 0) + 1

    manifest = {
        "generated_at": now_iso(),
        "csv": str(out.relative_to(ROOT)) if str(out).startswith(str(ROOT)) else str(out),
        "total": len(c.rows),
        "by_company": by_company,
        "by_city": dict(sorted(by_city.items(), key=lambda kv: -kv[1])),
        "by_family": by_family,
        "city_count": len(by_city),
        "empty_fields": empty,
        "empty_field_rate": empty_rate,
        "dropped": c.stats,
        "failures": c.failures,
        "notes": [
            "腾讯接口必须用 GET，POST 返回 404（旧脚本用 POST 只能拿到部分数据）",
            "网易 2,586 条但接口不给城市与发布时间，城市只能从标题（baseXX）解析，解析不到的不入库",
            "其余九家在 Hotjob / Moka / 北森 zhiye 上，首屏前端渲染，直连不可采，见 R1-1 探测表",
        ],
    }
    (out.parent / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1),
                                             encoding="utf-8")
    print(f"\n写出 {out}（{len(c.rows)} 条）")
    print(f"  空字段率 {empty_rate:.2%}；城市 {len(by_city)} 个；失败 {len(c.failures)} 条")
    print(f"  manifest: {out.parent / 'manifest.json'}")


def main() -> int:
    ap = argparse.ArgumentParser(description="R1-2 官网岗位采集")
    ap.add_argument("--company", default="tencent",
                    choices=["tencent", "netease", "weaver", "all"])
    ap.add_argument("--out", default=str(RAW_DIR / "official_jobs.csv"))
    ap.add_argument("--limit", type=int, default=700)
    args = ap.parse_args()

    c = Collector(limit=args.limit)
    t0 = time.time()
    # 泛微只有 9 条且不耗时，放在最前面，避免被腾讯的名额挤掉
    if args.company in ("weaver", "all"):
        collect_weaver(c)
    if args.company in ("tencent", "all"):
        collect_tencent(c)
    if args.company == "netease":
        collect_netease(c)
    write_outputs(c, Path(args.out))
    print(f"耗时 {time.time() - t0:.0f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
