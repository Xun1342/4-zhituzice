"""R1-3 北森 zhiye 渲染采集器：福州四家（网龙、星网锐捷、东软、科大讯飞、新大陆）。

为什么单独一个文件：这五家的列表与详情都在前端渲染，requests 拿不到（见 R1-1 探测表），
只能用无头浏览器。好在它们共用北森同一套模板，一套解析逻辑能复用五家。

额外价值：zhiye 的列表卡片上直接标了年薪区间（如 40W-60W 元/年），
这是腾讯、网易给不了的。薪资另存一张附表，主表仍严格 12 字段。

用法：
    python -m src.collectors.zhiye --limit 6                # 每家最多 6 条，先试
    python -m src.collectors.zhiye --limit 40 --company 网龙
"""
from __future__ import annotations

import argparse
import csv
import re
import time
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.edge.options import Options

from src.collectors.official_jobs import (FAMILIES, FIELDS, clean, extract_skills,
                                          family_of, hash8, now_iso)

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / "data" / "raw" / "official"

SITES: dict[str, tuple[str, str]] = {
    # 公司名 → (zhiye 子域名, 总部城市)
    "网龙": ("nd", "福州"),
    "星网锐捷": ("starnet", "福州"),
    "东软": ("neusoft-career", "沈阳"),
    "科大讯飞": ("iflytek", "合肥"),
    "新大陆": ("newland", "福州"),
}


def make_driver() -> webdriver.Edge:
    o = Options()
    for a in ("--headless=new", "--disable-gpu", "--no-sandbox", "--window-size=1440,1800",
              "--lang=zh-CN"):
        o.add_argument(a)
    return webdriver.Edge(options=o)


def parse_city(text: str) -> str:
    """"福建省·福州市" → "福州"；"北京市" → "北京"。"""
    m = re.search(r"[\u4e00-\u9fa5]{2,6}·([\u4e00-\u9fa5]{2,6})", text)
    if m:
        return m.group(1).replace("市", "")
    m2 = re.search(r"(?:^|\s)([\u4e00-\u9fa5]{2,5}市)", text)
    if m2:
        return m2.group(1).replace("市", "")
    return ""


def parse_salary(text: str) -> tuple[str, str]:
    """"50W-80W 元/年" → ("50-80", "年")；"13K-16K 元/月" → ("15.6-19.2", "月")。

    返回 (年薪区间文本(万), 原始计价周期)，换算统一到"万元/年"便于后续定价。
    """
    if not text:
        return "", ""
    nums = re.findall(r"(\d+(?:\.\d+)?)\s*([WwKk])", text)
    if not nums:
        return "", ""
    period = "月" if "元/月" in text else ("天" if "元/天" in text else "年")
    vals = []
    for v, u in nums[:2]:
        x = float(v) / 10 if u in "Kk" else float(v)
        if period == "月":
            x *= 12
        elif period == "天":
            x = x * 250 / 10
        vals.append(round(x, 1))
    return "-".join(f"{v:g}" for v in vals), period


def load_cards(d: webdriver.Edge, rounds: int = 4) -> list:
    """滚动到底触发增量加载，卡片数不再增长则停。"""
    xp = "//*[contains(@class,'STListItemContent')]"
    cards = d.find_elements(By.XPATH, xp)
    n = len(cards)
    for _ in range(rounds):
        d.execute_script("window.scrollTo(0, document.body.scrollHeight);")
        time.sleep(2.2)
        cards = d.find_elements(By.XPATH, xp)
        if len(cards) <= n:
            break
        n = len(cards)
    d.execute_script("window.scrollTo(0, 0);")
    time.sleep(0.6)
    return cards


def split_sections(body: str) -> tuple[str, str]:
    """按『工作职责 / 任职资格』切两段。"""
    i = body.find("工作职责")
    j = body.find("任职资格")
    if j < 0:
        j = body.find("任职要求")
    if i < 0 or j < 0 or j <= i:
        return "", ""
    duty = body[i + 4:j].strip()
    tail = body[j + 4:]
    for stop in ("立即投递", "收藏", "©"):
        k = tail.find(stop)
        if k > 0:
            tail = tail[:k]
    return duty, tail.strip()


def collect_site(company: str, corp: str, city_default: str, limit: int,
                 rows: list[dict], salaries: list[dict], failures: list[dict],
                 dropped: list[dict]) -> None:
    d = make_driver()
    got = 0
    try:
        d.get(f"https://{corp}.zhiye.com/social/jobs")
        time.sleep(8)
        cards = load_cards(d)
        if not cards:
            # 兜底：极少数站点只显示薪资标签不放通用容器
            for e in d.find_elements(By.XPATH, "//*[contains(text(),'元/年')]"):
                try:
                    cards.append(e.find_element(By.XPATH, "./../.."))
                except Exception:
                    continue
        print(f"  {company}: 列表卡片 {len(cards)} 个", flush=True)
        if not cards:
            failures.append({"company": company, "url": f"https://{corp}.zhiye.com/social/jobs",
                             "reason": "列表页渲染后无岗位卡片", "time": now_iso()})
            return

        for idx, card in enumerate(cards):
            if got >= limit:
                break
            try:
                lines = [x.strip() for x in (card.text or "").split("\n") if x.strip()]
            except Exception:
                continue
            if len(lines) < 3:
                continue
            title = lines[0]
            # 岗位族只用标题就能判；判不出（游戏策划/美术/销售/会计等）直接跳过，省一次详情开销
            fam = family_of(title, "")
            if not fam:
                dropped.append({"company": company, "job_title": title,
                                "reason": "非软件岗或族判不出"})
                continue
            salary_line = next((x for x in lines if "元/年" in x or "元/月" in x
                                or "元/天" in x or re.search(r"\d+\s*[WKk]\s*-", x)), "")
            city = parse_city(card.text or "") or city_default
            m_pub = re.search(r"(\d{4}-\d{2}-\d{2})", card.text or "")
            publish_time = m_pub.group(1) if m_pub else ""
            main_handle = d.current_window_handle
            clicked = False
            for xp in (f".//*[normalize-space(text())='{title}']", "./*[1]"):
                try:
                    el = card.find_element(By.XPATH, xp)
                    d.execute_script("arguments[0].scrollIntoView({block:'center'});", el)
                    time.sleep(0.4)
                    d.execute_script("arguments[0].click();", el)
                    clicked = True
                    break
                except Exception:
                    continue
            if not clicked:
                failures.append({"company": company, "url": f"{corp}/{title}", "reason": "详情点击失败",
                                 "time": now_iso()})
                continue
            time.sleep(4)
            url = ""
            body = ""
            try:
                if len(d.window_handles) > 1:
                    d.switch_to.window(d.window_handles[-1])
                url = d.current_url
                body = d.find_element(By.TAG_NAME, "body").text
                if len(d.window_handles) > 1:
                    d.close()
                    d.switch_to.window(main_handle)
                else:
                    d.get(f"https://{corp}.zhiye.com/social/jobs")
                    time.sleep(5)
                    continue
            except Exception as exc:
                failures.append({"company": company, "url": url, "reason": f"{type(exc).__name__}",
                                 "time": now_iso()})
                try:
                    if len(d.window_handles) > 1:
                        d.close()
                    d.switch_to.window(main_handle)
                except Exception:
                    pass
                continue

            duty, req = split_sections(body)
            jid = ""
            m = re.search(r"jobAdId=([0-9a-f\-]+)", url)
            if m:
                jid = m.group(1)
            if not duty:
                failures.append({"company": company, "url": url, "reason": "详情页无工作职责段",
                                 "time": now_iso()})
                continue
            rows.append({
                "job_id": jid or f"{corp}-{hash8(title)}",
                "company": company,
                "job_title": title,
                "job_family": fam,
                "city": city,
                "duty": clean(duty),
                "requirement": clean(req),
                "skills": "|".join(extract_skills(title, duty, req)),
                "publish_time": publish_time,
                "url": url,
                "crawl_time": now_iso(),
                "raw_hash": hash8(duty + req),
            })
            annual, period = parse_salary(salary_line)
            salaries.append({"job_id": jid or f"{corp}-{hash8(title)}", "company": company,
                             "job_title": title, "city": city, "salary_text": salary_line,
                             "salary_annual_wan": annual, "salary_period": period})
            got += 1
            print(f"     {title[:26]} | {city} | {salary_line} | {fam} | 职责{len(duty)}字", flush=True)
            time.sleep(1.2)
    finally:
        d.quit()


def main() -> int:
    ap = argparse.ArgumentParser(description="zhiye 渲染采集（福州四家）")
    ap.add_argument("--limit", type=int, default=6, help="每家最多采多少条")
    ap.add_argument("--company", default="", help="只采某一家，默认全部五家")
    args = ap.parse_args()

    rows: list[dict] = []
    salaries: list[dict] = []
    failures: list[dict] = []
    dropped: list[dict] = []
    targets = {args.company: SITES[args.company]} if args.company else SITES
    t0 = time.time()
    for company, (corp, city) in targets.items():
        print(f"\n=== {company}（{corp}.zhiye.com）===", flush=True)
        try:
            collect_site(company, corp, city, args.limit, rows, salaries, failures, dropped)
        except Exception as exc:
            failures.append({"company": company, "url": "", "reason": f"{type(exc).__name__}: {exc}",
                             "time": now_iso()})
            print(f"  {company} 中断：{type(exc).__name__}", flush=True)

    out = OUT_DIR / "zhiye_jobs.csv"
    with out.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    with (OUT_DIR / "zhiye_salary.csv").open("w", encoding="utf-8-sig", newline="") as fh:
        w2 = csv.DictWriter(fh, fieldnames=["job_id", "company", "job_title", "city",
                                            "salary_text", "salary_annual_wan", "salary_period"])
        w2.writeheader()
        w2.writerows(salaries)
    if dropped:
        with (OUT_DIR / "zhiye_dropped.csv").open("w", encoding="utf-8-sig", newline="") as fh:
            w3 = csv.DictWriter(fh, fieldnames=["company", "job_title", "reason"])
            w3.writeheader()
            w3.writerows(dropped)

    print(f"\n共采 {len(rows)} 条，合理丢弃 {len(dropped)} 条（非软件岗），失败 {len(failures)} 条，"
          f"耗时 {time.time() - t0:.0f}s")
    print(f"  {out}")
    if failures:
        print("  失败明细：")
        for f in failures[:10]:
            print(f"    {f['company']} {f['reason']} {f['url'][:60]}")
    for f in FAMILIES:
        n = sum(1 for r in rows if r["job_family"] == f)
        if n:
            print(f"  {f}: {n}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
