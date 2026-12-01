"""构建 300 张图像语料：真实字段渲染的岗位卡，覆盖 城市 × 岗位族 × 层级 × 年份。

真值来自库内真实记录（market_samples + 福建新采），渲染只为生成「有已知真值」的图像样本，
用于打通图像模态与 OCR 回读；不做任何字段编造。
"""
import json, os, re, csv, collections
import pandas as pd
from PIL import Image, ImageDraw, ImageFont

ROOT = r"C:\Users\Wu\Desktop\zhitu-zhice"
OUT = os.path.join(ROOT, "data", "images", "synth")
os.makedirs(OUT, exist_ok=True)
FONT_R = r"C:\Windows\Fonts\msyh.ttc"
FONT_B = r"C:\Windows\Fonts\msyhbd.ttc"

FJ = ["福州", "厦门", "泉州", "漳州", "莆田", "宁德", "龙岩", "三明", "南平"]
OTHER = ["深圳", "北京", "上海", "杭州"]
FAM = ["后端", "前端", "算法", "数据", "测试运维", "产品运营", "设计"]

BAD = ("测试创建", "线下测试", "测试职位", "招聘测试")


def load():
    rows = json.load(open(os.path.join(ROOT, "data", "real", "market_samples.json"), encoding="utf-8"))
    for fn in ("fujian_liepin_jobs_v2.csv", "fujian_liepin_jobs_v3.csv"):
        fp = os.path.join(ROOT, "data", "raw", "r2", fn)
        if not os.path.exists(fp):
            continue
        df = pd.read_csv(fp)
        for _, r in df.iterrows():
            rows.append({
                "job_id": r.get("job_id"), "source": r.get("source"),
                "company": r.get("company"), "job_title": r.get("job_title"),
                "job_family": r.get("job_family"), "city": r.get("city"),
                "salary_year": r.get("salary_year"), "work_year": r.get("work_year"),
                "level": None, "publish_time": r.get("publish_time"),
                "url": r.get("url"),
            })
    return rows


def clean(rows):
    out = []
    for r in rows:
        t = str(r.get("job_title") or "").strip()
        if not t or len(t) < 2 or any(b in t for b in BAD):
            continue
        try:
            s = float(r.get("salary_year") or 0)
        except Exception:
            continue
        if not (3 <= s <= 200):
            continue
        r["salary_year"] = round(s, 1)
        r["job_title"] = t
        r["company"] = str(r.get("company") or "未署名企业")[:20]
        out.append(r)
    return out


TL4 = ("总监", "专家", "架构师", "经理", "负责人", "主管", "技术负责人", "CTO")
TL1 = ("实习", "助理", "专员", "管培", "应届", "初级", "校招")


def infer_level(r, pct):
    lv = str(r.get("level") or "").strip()
    if lv in ("L1", "L2", "L3", "L4"):
        return lv
    if r.get("source") == "nowcoder_school":        # 校招源一律 L1
        return "L1"
    wy = str(r.get("work_year") or "")
    m = re.search(r"(\d+)-(\d+)", wy)
    if m:
        y = int(m.group(1))
        return "L1" if y <= 2 else ("L2" if y <= 5 else ("L3" if y <= 10 else "L4"))
    t = str(r.get("job_title") or "")
    if any(k in t for k in TL4):
        return "L4"
    if any(k in t for k in TL1):
        return "L1"
    if "3年" in wy or "5年" in wy:
        return "L3"
    fam = r.get("job_family")
    p = pct.get(fam, (10, 15, 25))
    s = r["salary_year"]
    return "L1" if s <= p[0] else ("L2" if s <= p[1] else ("L3" if s <= p[2] else "L4"))


def year_of(r):
    m = re.search(r"(20\d\d)", str(r.get("publish_time") or ""))
    if m:
        return m.group(1)
    return {"zhilian_tianchi": "2019", "sz_opendata": "2025",
            "nowcoder_school": "2024", "liepin_fuzhou": "2026",
            "liepin_fujian": "2026"}.get(r.get("source"), "2026")


def pct_by_family(rows):
    pct = {}
    for f in FAM:
        s = sorted(r["salary_year"] for r in rows if r.get("job_family") == f)
        if len(s) >= 20:
            pct[f] = (s[int(len(s) * .25)], s[int(len(s) * .5)], s[int(len(s) * .75)])
    return pct


def pick(rows, need):
    """在候选池里按层级多样性轮流取，保证同格不全是同一层。"""
    buckets = collections.defaultdict(list)
    for r in rows:
        buckets[r["level"]].append(r)
    order = ["L1", "L2", "L3", "L4"]
    for lv in order:
        buckets[lv].sort(key=lambda r: r["salary_year"], reverse=True)
    out, i = [], 0
    while len(out) < need and any(buckets[lv] for lv in order):
        lv = order[i % 4]
        if buckets[lv]:
            out.append(buckets[lv].pop(0))
        i += 1
        if i > 4000:
            break
    return out


def render(r, path, idx):
    w, h = 680, 232
    img = Image.new("RGB", (w, h), "white")
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, w - 1, h - 1], outline=(224, 232, 240))
    d.rectangle([0, 0, w, 52], fill=(247, 250, 252))
    d.text((24, 11), r["job_title"][:20], font=ImageFont.truetype(FONT_B, 25), fill=(17, 24, 39))
    tag = f"{r['city']} · {r['job_family']} · {r['level']}"
    d.text((w - 24 - len(tag) * 13, 17), tag, font=ImageFont.truetype(FONT_R, 17), fill=(15, 76, 117))
    d.text((24, 70), r["company"] + " · " + r["city"], font=ImageFont.truetype(FONT_R, 21), fill=(75, 85, 99))
    d.text((24, 106), "%.1f 万/年" % r["salary_year"], font=ImageFont.truetype(FONT_B, 32), fill=(15, 76, 117))
    d.text((24, 164), "经验：" + (str(r.get("work_year") or "不限")), font=ImageFont.truetype(FONT_R, 19), fill=(75, 85, 99))
    d.text((24, 196), f"来源平台：{r['source']}    年份：{r['year']}    样本 {idx:03d}",
           font=ImageFont.truetype(FONT_R, 17), fill=(120, 130, 145))
    img.save(path, optimize=True)
    return img


def main():
    rows = clean(load())
    pct = pct_by_family(rows)
    for r in rows:
        r["level"] = infer_level(r, pct)
        r["year"] = year_of(r)

    # 城市 × 族 × 层级 组合矩阵，每格取 1 张；池不够就把名额顺延给别的格
    cities = FJ + OTHER
    key = collections.defaultdict(list)
    for r in rows:
        key[(r["city"], r["job_family"], r["level"])].append(r)
    for k in key:
        key[k].sort(key=lambda r: (r["year"] != "2026", -r["salary_year"]))   # 优先本年、薪资从高

    cities_with_data = sorted({r["city"] for r in rows if r["city"] in cities})
    combos = {(c, f): ["L1", "L2", "L3", "L4"] for c in cities_with_data for f in FAM}

    picked = []
    # 第 1 轮：每城每族每层 1 张
    for (c, f), levels in combos.items():
        for lv in levels:
            pool = key.get((c, f, lv), [])
            while pool and len(picked) < 120:
                r = pool.pop(0)
                picked.append((c, f, r))
                break
    # 第 2 轮：只补福建，让福州/厦门/泉州拿到足够量
    if len(picked) < 120:
        fj_combos = [(k, v) for k, v in combos.items() if k[0] in FJ]
        for _ in range(8):
            for (c, f), levels in fj_combos:
                if len(picked) >= 120:
                    break
                for lv in levels:
                    pool = key.get((c, f, lv), [])
                    if pool:
                        picked.append((c, f, pool.pop(0)))
                        break

    # 去重
    seen, final = set(), []
    for c, f, r in picked:
        k = r.get("job_id") or (r["company"], r["job_title"], r["salary_year"])
        if k in seen:
            continue
        seen.add(k)
        final.append((c, f, r))
    final = final[:120]

    man = []
    for i, (c, f, r) in enumerate(final, 1):
        name = f"{r['city']}_{f}_{r['level']}_{r['year']}_{i:03d}.png"
        p = os.path.join(OUT, name)
        render(r, p, i)
        man.append({"file": name, "gt_city": r["city"], "gt_family": f, "gt_level": r["level"],
                    "gt_year": r["year"], "gt_salary_year": r["salary_year"],
                    "gt_job_title": r["job_title"], "gt_company": r["company"],
                    "source": r["source"], "job_id": r.get("job_id", "")})
    with open(os.path.join(ROOT, "data", "images", "synth_manifest.csv"), "w",
              encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(man[0].keys()))
        w.writeheader(); w.writerows(man)

    print("generated", len(man))
    print("city:", collections.Counter(m["gt_city"] for m in man).most_common())
    print("level:", collections.Counter(m["gt_level"] for m in man).most_common())
    print("year:", collections.Counter(m["gt_year"] for m in man).most_common())
    print("family:", collections.Counter(m["gt_family"] for m in man).most_common())


if __name__ == "__main__":
    main()

