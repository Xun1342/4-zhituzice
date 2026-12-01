"""R1-1 入口探测 v2：12 家官网的招聘入口到底能不能直接请求。

v1 把"主页里出现职位二字"当成可采，结果把金蝶的产品页、泛微/网龙的主页都判成了招聘页，
这是典型的假阳性。v2 加两道硬门槛：
1 页面必须是招聘页——URL 或 <title> 里出现 招聘/careers/job/join/人才 才算；
2 页面里要能数出 >=3 条具体岗位标题（含 工程师/开发/经理/测试/算法/设计 等词的短文本），
   并把前三条写进证据列，供人工抽查。数不出来就是栏目页或产品页，不算。

已知的第三方 ATS 入口（Moka / 旺才 Hotjob / 腾讯自建 API）单列，属于"上一轮已确认、本轮复核"。

运行：python scripts/r1_1_probe.py
"""
from __future__ import annotations

import csv
import json
import re
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests

OUT_DIR = Path(r"C:\Users\Wu\Desktop\职途智策_交付物\R1")
CST = timezone(timedelta(hours=8))

COMPANIES = {
    "腾讯": ["https://www.tencent.com", "https://careers.tencent.com"],
    "用友": ["https://www.yonyou.com", "http://career.yonyou.com"],
    "金蝶": ["https://www.kingdee.com", "https://app.mokahr.com/campus-recruitment/kingdeehr/166565"],
    "科大讯飞": ["https://www.iflytek.com"],
    "东软": ["https://www.neusoft.com"],
    "中科软": ["http://www.sinosoft.com.cn"],
    "软通动力": ["https://www.isoftstone.com", "https://career.isoftstone.com"],
    "泛微": ["https://www.weaver.com.cn"],
    "网龙": ["http://www.nd.com.cn"],
    "新大陆": ["https://www.newlandcomputer.com"],
    "星网锐捷": ["https://www.star-net.cn"],
    "顶点软件": ["http://www.apexsoft.com.cn",
                 "https://wecruit.hotjob.cn/SU62d669e0bef57c0f7dbabacf/pb/social.html"],
}

# 已知公开接口（上一轮确认过，本轮直接复核）
KNOWN_API = {
    "腾讯": ("https://careers.tencent.com/tencentcareer/api/post/Query?timestamp={ts}"
             "&countryId=&cityId=&bgIds=&productId=&categoryId=&parentCategoryId=&attrId="
             "&keyword=&pageIndex=1&pageSize=10&language=zh-cn&area=cn"),
}

HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"),
    "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9",
}
LINK_KEYS = re.compile(r"招聘|人才|加入我们|careers?|jobs?|join|zhaopin|recruit|talent|hiring", re.I)
RECRUIT_MARKS = re.compile(r"招聘|人才|加入我们|career|job|join|zhaopin|recruit|hiring", re.I)
TITLE_PAT = re.compile(r"工程师|开发|经理|专员|主管|设计师|测试|运营|算法|数据分析|架构师|实习生|顾问")
RENDER_MARKS = ("__NUXT__", "window.__", "enable JavaScript", "enable javascript",
                "webpackJsonp", "__NEXT_DATA__")
LOGIN_MARKS = ("请先登录", "登录后查看", "立即登录", "sign in", "log in")
NAV_NOISE = re.compile(r"首页|关于|联系|隐私|条款|登录|注册|English|中文|更多|查看全部|网站地图")


def now() -> str:
    return datetime.now(CST).isoformat(timespec="seconds")


def fetch(url: str) -> dict:
    t0 = time.time()
    try:
        r = requests.get(url, headers=HEADERS, timeout=12, allow_redirects=True)
        return {"url": url, "final_url": r.url, "status": r.status_code,
                "ctype": r.headers.get("content-type", ""), "text": r.text,
                "bytes": len(r.content), "ms": int((time.time() - t0) * 1000), "err": None}
    except Exception as exc:  # noqa: BLE001
        return {"url": url, "final_url": url, "status": None, "ctype": "", "text": "",
                "bytes": 0, "ms": int((time.time() - t0) * 1000),
                "err": f"{type(exc).__name__}: {str(exc)[:70]}"}


def page_title(html: str) -> str:
    m = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
    return (m.group(1).strip()[:60] if m else "")


def job_titles(html: str) -> list[str]:
    """从页面里挑出像岗位名的短文本，作为"这是招聘列表页"的硬证据。"""
    texts = re.findall(r">([^<>{}]{3,40})<", html)
    out: list[str] = []
    for t in texts:
        s = re.sub(r"\s+", " ", t).strip()
        if len(s) < 3 or NAV_NOISE.search(s) or TITLE_PAT.search(s) is None:
            continue
        if s not in out:
            out.append(s)
    return out


def extract_links(base: str, html: str) -> list[str]:
    host = urlparse(base).netloc.replace("www.", "")
    out: list[str] = []
    for raw in re.findall(r'href=["\']([^"\']{2,200})["\']', html):
        if raw.startswith(("javascript:", "#", "mailto:", "tel:")):
            continue
        u = urljoin(base, raw)
        if urlparse(u).netloc.replace("www.", "") != host:
            continue
        if LINK_KEYS.search(u) and u not in out:
            out.append(u)
    return out[:4]


def classify(hit: dict) -> tuple[str, str, list[str]]:
    if hit["err"]:
        return "unreachable", hit["err"], []
    body = hit["text"] or ""
    status = hit["status"]
    if status in (401, 403):
        return "need_login", f"HTTP {status}", []
    if status and status >= 500:
        return "unreachable", f"HTTP {status}", []
    if "json" in hit["ctype"].lower() or body.lstrip()[:1] in ("{", "["):
        keys: list[str] = []
        try:
            obj = json.loads(body)
            keys = list(obj)[:5] if isinstance(obj, dict) else ["<list>"]
        except Exception:
            pass
        return "json_api", f"JSON {hit['bytes']}B，顶层键 {keys}", []
    if any(m in body for m in LOGIN_MARKS):
        return "need_login", "页面要求登录后查看", []

    titles = job_titles(body)
    title_tag = page_title(body)
    is_recruit = bool(RECRUIT_MARKS.search(hit["final_url"]) or RECRUIT_MARKS.search(title_tag))
    if is_recruit and len(titles) >= 3:
        return "static_html", f"招聘页「{title_tag}」，岗位标题 {len(titles)} 条：{titles[:3]}", titles[:3]
    if any(m in body for m in RENDER_MARKS) or (is_recruit and len(titles) < 3 and hit["bytes"] > 20000):
        return "needs_render", f"招聘页但正文为 JS 骨架（标题 {len(titles)} 条），{hit['bytes']}B", titles[:3]
    if not is_recruit:
        return "not_recruit_page", f"非招聘页「{title_tag}」，不采", []
    return "needs_render", f"招聘页但岗位标题仅 {len(titles)} 条，{hit['bytes']}B", titles[:3]


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    rows: list[dict] = []
    rank = {"json_api": 0, "static_html": 1, "needs_render": 2,
            "need_login": 3, "not_recruit_page": 4, "unreachable": 5}

    for company, seeds in COMPANIES.items():
        best: dict | None = None
        candidates = list(seeds)
        if company in KNOWN_API:
            candidates.insert(0, KNOWN_API[company].format(ts=int(time.time() * 1000)))
        for seed in seeds[:1]:
            hit = fetch(seed)
            time.sleep(1.0)
            if hit["status"] == 200 and "html" in hit["ctype"].lower():
                for link in extract_links(hit["final_url"], hit["text"]):
                    if link not in candidates:
                        candidates.append(link)

        found_api = False
        for url in candidates:
            hit = fetch(url)
            time.sleep(1.2)
            kind, ev, titles = classify(hit)
            row = {"company": company, "url": hit["final_url"] or url, "page_type": kind,
                   "status": hit["status"], "bytes": hit["bytes"],
                   "fields": ("job_title/city/duty/publish_time/url" if kind == "json_api"
                              else "job_title/city/duty（视页面结构）" if kind == "static_html"
                              else "—"),
                   "need_login": "是" if kind == "need_login" else "否",
                   "conclusion": "可采" if kind in ("json_api", "static_html") else "放弃",
                   "evidence": ev, "sample_titles": " | ".join(titles), "probe_time": now()}
            if best is None or rank[kind] < rank[best["page_type"]]:
                best = row
            if kind == "json_api":
                found_api = True
                break
            if kind == "static_html":
                break      # 已找到可采入口，不再打站
        rows.append(best or {"company": company, "url": seeds[0], "page_type": "unreachable",
                             "status": None, "bytes": 0, "fields": "—", "need_login": "否",
                             "conclusion": "放弃", "evidence": "无任何响应",
                             "sample_titles": "", "probe_time": now()})

    csv_path = OUT_DIR / "R1-1_入口探测表.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["company", "url", "page_type", "status", "bytes",
                                          "fields", "need_login", "conclusion", "evidence",
                                          "sample_titles", "probe_time"])
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k) for k in w.fieldnames})

    ok = [r for r in rows if r["conclusion"] == "可采"]
    print(f"探测完毕：{len(ok)}/{len(rows)} 家可采")
    for r in rows:
        print(f"  {r['company']:<6} {r['page_type']:<16} {r['conclusion']}  {r['url'][:55]}")
        if r["sample_titles"]:
            print(f"         样例：{r['sample_titles'][:90]}")
    print(f"输出：{csv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
