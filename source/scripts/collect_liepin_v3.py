# -*- coding: utf-8 -*-
"""猎聘福州站 IT 岗位采集器 v3（SRC-010，23 slug 增量版）
- 城市归一：福州各区县 -> 福州；外市保留真实市名
- 扩展字段：industry（行业）、company_stage（融资）、level（职级）、city_raw、salary_flag
- 只走 robots 允许的无参数路径 /city-fuzhou/career/{slug}/
"""
import requests, re, time, random, csv, json, os, html
from datetime import datetime

OUT_DIR = r"C:\Users\Wu\Desktop\zhitu-zhice\data\raw\r2"
os.makedirs(OUT_DIR, exist_ok=True)

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
      "Accept": "text/html,application/xhtml+xml", "Accept-Language": "zh-CN,zh;q=0.9"}
S = requests.Session(); S.headers.update(UA); S.trust_env = False

PAGES = {
    "java": "后端", "qianduankaifa": "前端", "yidongqianduankaifa": "前端",
    "suanfakaifa": "算法", "damoxingsuanfa": "算法", "shujuwajue": "算法",
    "shujufenxi": "数据", "shujukexuejia": "数据", "shujucangku": "数据",
    "ceshi": "测试运维", "ruanjianceshi": "测试运维", "yunweijl": "测试运维",
    "yunweijishuzhichi": "测试运维", "xitongjicheng": "测试运维",
    "chanpin": "产品运营", "chanpinyy": "产品运营",
    "uishejishi": "设计", "shijuesheji": "设计", "wangyeshejishi": "设计",
    # v3 增量：细分工种页
    "python": "后端", "go": "后端", "php": "后端", "c": "后端",
    "ceshikaifa": "测试运维", "zidonghuaceshi": "测试运维",
    "chanpinjingli": "产品运营", "yunying": "产品运营", "xinzimeiti": "产品运营",
    "pingmiansheji": "设计", "jiaohusheji": "设计",
    "jiqixuexi": "算法", "dashuju": "数据", "shishigongchengshi": "数据",
}

# 福州市辖区县 -> 福州
FZ_DISTRICTS = {"鼓楼区", "台江区", "仓山区", "晋安区", "马尾区", "长乐区",
                "闽侯县", "连江县", "罗源县", "闽清县", "永泰县", "平潭县", "福清市", "福清"}
# 外市区县 -> 所属市
OTHER_DISTRICTS = {"蕉城区": "宁德", "东侨开发区": "宁德", "福安市": "宁德", "霞浦县": "宁德",
                   "思明区": "厦门", "湖里区": "厦门", "集美区": "厦门", "海沧区": "厦门", "同安区": "厦门", "翔安区": "厦门",
                   "丰泽区": "泉州", "鲤城区": "泉州", "洛江区": "泉州", "泉港区": "泉州", "晋江市": "泉州", "石狮市": "泉州", "石狮": "泉州",
                   "上杭县": "龙岩", "新罗区": "龙岩", "芗城区": "漳州", "龙文区": "漳州", "城厢区": "莆田", "荔城区": "莆田"}

# 福利类标签，非年限，遇到不入 work_year
WELFARE = ("带薪年假", "年终奖金", "年度旅游", "年底双薪", "五险一金", "节日福利", "定期体检",
           "补充医疗", "股票期权", "绩效奖金", "员工旅游", "弹性工作", "周末双休", "年终奖",
           "带薪病假", "通讯补贴", "交通补助", "餐补", "包吃", "包住", "免费班车", "六险一金")

# 年限标签的合法形态
YW_PAT = re.compile(r"^(不限|经验不限|应届|应届生|1年以下|\d+年以下|\d+[-~]\d+年|\d+年以上|\d+年)$")

EDU = ["博士", "硕士", "本科", "大专", "中专", "中技", "高中", "不限"]

def norm_city(loc):
    loc = (loc or "").strip()
    if not loc:
        return "福州"
    first = loc.split("-")[0].strip()
    if first in FZ_DISTRICTS:
        return "福州"
    if first in OTHER_DISTRICTS:
        return OTHER_DISTRICTS[first]
    for suf in ("市",):
        if first.endswith(suf) and len(first) > 2:
            return first[:-1]
    return first

def norm_level(wy):
    if not wy: return "未知"
    if "不限" in wy: return "不限"
    if "1年以下" in wy or "应届" in wy: return "应届/1年内"
    if "1-3" in wy or "1~3" in wy: return "初级(1-3年)"
    if "3-5" in wy or "3~5" in wy: return "中级(3-5年)"
    if "5-10" in wy or "5~10" in wy or "5-8" in wy: return "高级(5-10年)"
    if "10年" in wy: return "专家(10年+)"
    if "2-5" in wy or "2-4" in wy: return "初级(1-3年)"
    if "3年以上" in wy or "3-7" in wy: return "中级(3-5年)"
    if "5年以上" in wy or "6年以上" in wy or "7年以上" in wy or "8年以上" in wy: return "高级(5-10年)"
    if "1年以上" in wy or "2年以上" in wy: return "初级(1-3年)"
    if "5年以下" in wy: return "中级(3-5年)"
    return "未知"

def parse_salary(raw):
    if not raw: return None, None, None, False
    x = raw.strip().replace(" ", "")
    if "面议" in x: return None, None, None, False
    months = 12
    m = re.search(r"[·\*]\s*(\d{1,2})薪", x)
    if m: months = int(m.group(1))
    m = re.match(r"(\d+(?:\.\d+)?)-(\d+(?:\.\d+)?)万", x)
    if m: return float(m.group(1)), float(m.group(2)), months, True
    m = re.match(r"(\d+(?:\.\d+)?)-(\d+(?:\.\d+)?)k", x, re.I)
    if m: return float(m.group(1)), float(m.group(2)), months, True
    m = re.match(r"(\d+(?:\.\d+)?)万", x)
    if m: return float(m.group(1)), float(m.group(1)), months, True
    return None, None, None, False

def parse_block(blk, fam, slug, now):
    r = dict(job_id="", source="liepin_fuzhou", company="", job_title="", job_family=fam,
             city="", salary_min="", salary_max="", salary_months="", salary_raw="",
             salary_year="", work_year="", education="", skills="", jd_text="",
             company_size="", publish_time="", url="", crawl_time=now)
    ext = dict(job_id="", industry="", company_stage="", level="", city_raw="", salary_flag="ok", slug=slug)

    m = re.search(r'data-jobId="([^"]*)"', blk)
    if m:
        r["job_id"] = "lp_" + m.group(1); ext["job_id"] = r["job_id"]
    m = re.search(r'href="(https://www\.liepin\.com/(?:a|job)/[^"]+)"', blk)
    if m: r["url"] = html.unescape(m.group(1))
    m = re.search(r'<div title="([^"]*)" class="ellipsis-1">', blk)
    if m: r["job_title"] = html.unescape(m.group(1)).strip()
    m = re.search(r'job-dq-box.*?<span class="ellipsis-1">([^<]*)</span>', blk, re.S)
    ext["city_raw"] = html.unescape(m.group(1)).strip() if m else ""
    r["city"] = norm_city(ext["city_raw"])

    m = re.search(r'<span class="job-salary">([^<]*)</span>', blk)
    if m:
        r["salary_raw"] = html.unescape(m.group(1)).strip()
        lo, hi, mo, ok = parse_salary(r["salary_raw"])
        if ok:
            r["salary_min"] = round(lo, 1); r["salary_max"] = round(hi, 1); r["salary_months"] = mo
            yr = ((lo + hi) / 2.0) * mo / 10.0
            r["salary_year"] = round(yr, 2)
            # 异常：年化 > 200 万 且非高管级月薪区间，标 outlier 不参与分位
            if yr > 200:
                ext["salary_flag"] = "outlier"
        else:
            ext["salary_flag"] = "unparsed"
    else:
        ext["salary_flag"] = "missing"

    for tag in re.findall(r'<span class="labels-tag"[^>]*>([^<]*)</span>', blk):
        t = html.unescape(tag).strip()
        if not t: continue
        if any(w in t for w in WELFARE): continue
        if len(t) <= 4 and any(e in t for e in EDU): r["education"] = t
        elif YW_PAT.match(t): r["work_year"] = t
    ext["level"] = norm_level(r["work_year"])

    m = re.search(r'<span class="company-name ellipsis-1">([^<]*)</span>', blk)
    if m: r["company"] = html.unescape(m.group(1)).strip()

    m = re.search(r'company-tags-box ellipsis-1">(.*?)</div>', blk, re.S)
    if m:
        tags = [html.unescape(x).strip() for x in re.findall(r"<span>([^<]*)</span>", m.group(1))]
        tags = [t for t in tags if t]
        if len(tags) >= 1: ext["industry"] = tags[0]
        if len(tags) >= 2: ext["company_stage"] = tags[1]
        for t in tags:
            if ("人" in t and ("以上" in t or "少于" in t)) or "人以下" in t:
                r["company_size"] = t
    return r, ext

def main():
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    rows, exts, log = [], [], []
    for slug, fam in PAGES.items():
        u = f"https://www.liepin.com/city-fuzhou/career/{slug}/"
        time.sleep(random.uniform(1.5, 3.0))
        try:
            r = S.get(u, timeout=30, verify=False); r.encoding = "utf-8"
        except Exception as e:
            log.append({"slug": slug, "status": "ERR", "msg": str(e)[:80]}); continue
        blocks = r.text.split('<div class="job-card')[1:]
        got = 0
        for b in blocks:
            try:
                a, e = parse_block(b, fam, slug, now)
            except Exception:
                continue
            if a["job_title"]:
                rows.append(a); exts.append(e); got += 1
        log.append({"slug": slug, "family": fam, "status": r.status_code, "cards": len(blocks), "parsed": got})
        print(f"{slug:22s} {fam:6s} {r.status_code} cards={len(blocks):3d} parsed={got:3d}")

    seen, ur, ue = set(), [], []
    for a, e in zip(rows, exts):
        k = a["job_id"] or (a["company"] + "|" + a["job_title"])
        if k in seen: continue
        seen.add(k); ur.append(a); ue.append(e)

    f19 = ["job_id", "source", "company", "job_title", "job_family", "city",
           "salary_min", "salary_max", "salary_months", "salary_raw", "salary_year",
           "work_year", "education", "skills", "jd_text", "company_size",
           "publish_time", "url", "crawl_time"]
    with open(os.path.join(OUT_DIR, "fuzhou_liepin_jobs_v3.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=f19); w.writeheader(); w.writerows(ur)

    fext = f19 + ["industry", "company_stage", "level", "city_raw", "salary_flag", "slug"]
    with open(os.path.join(OUT_DIR, "fuzhou_liepin_enriched_v3.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fext); w.writeheader()
        for a, e in zip(ur, ue):
            w.writerow({**a, **e})

    import collections
    rep = {"total": len(ur), "generated": now, "pages": log,
           "city": dict(collections.Counter(a["city"] for a in ur)),
           "families": dict(collections.Counter(a["job_family"] for a in ur)),
           "salary_flag": dict(collections.Counter(e["salary_flag"] for e in ue)),
           "industry_top": dict(collections.Counter(e["industry"] for e in ue).most_common(20)),
           "level": dict(collections.Counter(e["level"] for e in ue))}
    json.dump(rep, open(os.path.join(OUT_DIR, "fuzhou_liepin_report_v3.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print(f"\n去重后 {len(ur)} 条")
    print("城市:", rep["city"])
    print("族:", rep["families"])
    print("薪资标记:", rep["salary_flag"])
    print("职级:", rep["level"])
    print("行业 TOP:", rep["industry_top"])

if __name__ == "__main__":
    main()
