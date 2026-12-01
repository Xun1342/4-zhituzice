"""福建全省续采 v2：绕开同会话频控。

观察到：同一 requests.Session 连续第 4 个请求起返回 200 但 0 张职位卡，
所以每 3 页重建会话、页间 5.5–8s、遇 0 卡退避 45s 后换会话重试一次。
"""
import collections
import importlib.util
import json
import os
import random
import time
import datetime
import requests
import urllib3

urllib3.disable_warnings()
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("lpv3", os.path.join(HERE, "collect_liepin_v3.py"))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

UA_POOL = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36",
]

# 每城 7 族各取一个代表性 slug（覆盖七族，页数最省）
PLAN = [
    ("java", "后端"), ("qianduankaifa", "前端"), ("suanfakaifa", "算法"),
    ("shujufenxi", "数据"), ("ceshi", "测试运维"), ("chanpin", "产品运营"),
    ("uishejishi", "设计"),
]
CITIES = {"xiamen": "厦门", "quanzhou": "泉州", "zhangzhou": "漳州", "putian": "莆田",
          "ningde": "宁德", "longyan": "龙岩", "sanming": "三明", "nanping": "南平",
          "fuzhou": "福州"}


def new_sess():
    s = requests.Session()
    s.headers.update({"User-Agent": random.choice(UA_POOL),
                      "Accept": "text/html,application/xhtml+xml",
                      "Accept-Language": "zh-CN,zh;q=0.9"})
    s.trust_env = False
    return s


def fetch(sess, url):
    r = sess.get(url, timeout=30, verify=False)
    r.encoding = "utf-8"
    return r, r.text.split('<div class="job-card')[1:]


def main():
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    rows, exts, log = [], [], []
    sess = new_sess()
    cnt = 0
    for city_slug, city_cn in CITIES.items():
        for slug, fam in PLAN:
            u = f"https://www.liepin.com/city-{city_slug}/career/{slug}/"
            if cnt and cnt % 3 == 0:
                sess = new_sess()
                time.sleep(random.uniform(6, 9))
            time.sleep(random.uniform(5.5, 8))
            cnt += 1
            got, blocks = 0, []
            for attempt in (1, 2):
                try:
                    r, blocks = fetch(sess, u)
                except Exception as e:
                    log.append({"city": city_cn, "slug": slug, "family": fam, "status": "ERR", "msg": str(e)[:60]})
                    blocks = []
                if blocks:
                    break
                if attempt == 1:            # 被频控：冷却后退避重试
                    time.sleep(random.uniform(42, 55))
                    sess = new_sess()
            for b in blocks:
                try:
                    a, e = m.parse_block(b, fam, slug, now)
                except Exception:
                    continue
                if a["job_title"]:
                    rows.append(a); exts.append(e); got += 1
            log.append({"city": city_cn, "slug": slug, "family": fam,
                        "status": getattr(r, "status_code", "ERR"), "cards": len(blocks), "parsed": got})
            print(f"{city_cn:4s} {slug:18s} {fam:6s} cards={len(blocks):3d} parsed={got:3d}", flush=True)

    seen, ur, ue = set(), [], []
    for a, e in zip(rows, exts):
        k = a["job_id"] or (a["company"] + "|" + a["job_title"] + "|" + str(a["salary_raw"]))
        if k in seen:
            continue
        seen.add(k); ur.append(a); ue.append(e)
    import pandas as pd
    pd.DataFrame(ur).to_csv(os.path.join(HERE, "..", "data", "raw", "r2", "fujian_liepin_jobs_v2.csv"),
                            index=False, encoding="utf-8-sig")
    pd.DataFrame(ue).to_csv(os.path.join(HERE, "..", "data", "raw", "r2", "fujian_liepin_enriched_v2.csv"),
                            index=False, encoding="utf-8-sig")
    json.dump({"total": len(ur), "generated": now, "pages": log},
              open(os.path.join(HERE, "..", "data", "raw", "r2", "fujian_liepin_report_v2.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print("去重后", len(ur), collections.Counter(a["city"] for a in ur).most_common())


if __name__ == "__main__":
    main()
