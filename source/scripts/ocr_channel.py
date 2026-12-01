"""图像通道：把企业文档里的截图/扫描页当成一路数据源。

做法
1) 合成 30 条招聘页截图：版式、文字取自 data/real/market_samples.json 的真实岗位，只做渲染。
   这一步是为了拿到「已知真值」的样本，能算准不准；不是造假数据，真值本身就是库里那条记录。
2) 真实 3 幅企业公开薪酬截图：只报识别出多少候选，不宣称准确率（中文 OCR 有错字，一律标需复核）。
3) 输出 data/images/ocr_result.jsonl 与 ocr_report.md。

运行：python scripts/ocr_channel.py
依赖：winocr（Windows 内置 OCR，无需联网）、Pillow
"""

import json
import os
import re
import difflib

import winocr
from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IMG_DIR = os.path.join(ROOT, "data", "images")
SHOT_DIR = os.path.join(IMG_DIR, "shots")
REAL_DIR = os.path.join(IMG_DIR, "ocr_in")
SAMPLES = os.path.join(ROOT, "data", "real", "market_samples.json")

FONT_R = r"C:\Windows\Fonts\msyh.ttc"
FONT_B = r"C:\Windows\Fonts\msyhbd.ttc"
LANG = "zh-Hans"


def norm(s):
    return re.sub(r"[ \t\r\n\u3000]", "", s or "")


def num_norm(s):
    """OCR 常把小数点识别成中点/逗号/句号，数值比较前先归一。"""
    t = norm(s)
    t = re.sub(r"[·，,、．。]", ".", t)
    return t.replace("一", "-").replace("–", "-")


def salaries_in(text):
    return re.findall(r"(\d+(?:\.\d+)?)万", num_norm(text))


def years_in(text):
    return re.findall(r"(\d+)-(\d+)年", num_norm(text))


def ocr(img):
    r = winocr.recognize_pil_sync(img, LANG)
    return r.get("text", "") if isinstance(r, dict) else r.text


def render_shot(s, path):
    """把一条真实岗位记录渲染成招聘页卡片截图。"""
    w, h = 680, 232
    img = Image.new("RGB", (w, h), "white")
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, w - 1, h - 1], outline=(224, 232, 240))
    d.rectangle([0, 0, w, 52], fill=(247, 250, 252))
    d.text((24, 12), s["job_title"][:18], font=ImageFont.truetype(FONT_B, 26), fill=(17, 24, 39))
    d.text((24, 72), s["company"][:22] + " · " + s["city"], font=ImageFont.truetype(FONT_R, 21), fill=(75, 85, 99))
    d.text((24, 110), "%.1f 万/年" % s["salary_year"], font=ImageFont.truetype(FONT_B, 32), fill=(15, 76, 117))
    d.text((24, 166), "经验要求：" + (s["work_year"] or "不限"), font=ImageFont.truetype(FONT_R, 20), fill=(75, 85, 99))
    d.text((24, 198), "岗位族：" + s["job_family"] + "    来源：" + s["source"],
           font=ImageFont.truetype(FONT_R, 18), fill=(120, 130, 145))
    img.save(path)
    return img


def pick_samples(n=30):
    rows = json.load(open(SAMPLES, encoding="utf-8"))
    # 优先：福州 + 招聘平台真实岗位页，字段齐全，标题别是测试用的脏数据
    good = [r for r in rows
            if r.get("city") == "福州"
            and r.get("salary_year")
            and r.get("work_year")
            and "测试" not in (r.get("job_title") or "")
            and len(r.get("job_title") or "") >= 3]
    if len(good) < n:
        good += [r for r in rows if r.get("salary_year") and r.get("work_year")]
    # 去重按 job_id
    seen, out = set(), []
    for r in good:
        if r.get("job_id") in seen:
            continue
        seen.add(r.get("job_id"))
        out.append(r)
        if len(out) >= n:
            break
    return out


def field_hit(truth, text):
    tn = norm(text)
    title = norm(truth["job_title"])
    hit_t = sum(1 for c in title if c in tn) / max(1, len(title))
    hit_s = 1.0 if ("%.1f" % truth["salary_year"]) in salaries_in(text) else 0.0
    wy = norm(truth["work_year"]).replace("一", "-")
    m1 = re.match(r"^(\d+)-(\d+)年$", wy)
    m2 = re.match(r"^(\d+)年以上$", wy)
    if m1:
        hit_y = 1.0 if ("%s-%s年" % (m1.group(1), m1.group(2))) in num_norm(text) else 0.0
    elif m2:
        hit_y = 1.0 if (m2.group(1) + "年以上") in num_norm(text) else 0.0
    else:
        hit_y = 1.0 if wy in norm(text) else 0.0
    return {"title": round(hit_t, 3), "salary": hit_s, "work_year": hit_y}


def main():
    os.makedirs(SHOT_DIR, exist_ok=True)
    os.makedirs(REAL_DIR, exist_ok=True)
    rows, stats = [], {"synth": 0, "char": [], "title": 0, "salary": 0, "year": 0}

    # ---- 1) 合成招聘页截图 ----
    for i, s in enumerate(pick_samples(30), 1):
        p = os.path.join(SHOT_DIR, "job_%02d.png" % i)
        img = render_shot(s, p)
        truth_text = "%s %s %s %.1f 万/年 经验要求：%s 岗位族：%s 来源：%s" % (
            s["job_title"], s["company"], s["city"], s["salary_year"],
            s["work_year"], s["job_family"], s["source"])
        text = ocr(img)
        tn = norm(text)
        fh = field_hit(s, text)
        acc = difflib.SequenceMatcher(None, norm(truth_text), tn).ratio()
        stats["synth"] += 1
        stats["char"].append(acc)
        stats["title"] += 1 if fh["title"] >= 0.8 else 0
        stats["salary"] += int(fh["salary"])
        stats["year"] += int(fh["work_year"])
        rows.append({
            "id": "img_%03d" % i, "kind": "synth_shot",
            "file": os.path.relpath(p, ROOT).replace("\\", "/"),
            "source": "market_samples / " + s["source"],
            "truth": {"job_title": s["job_title"], "salary_year": s["salary_year"],
                      "work_year": s["work_year"], "job_family": s["job_family"]},
            "ocr_text": text.strip(), "char_acc": round(acc, 3),
            "field": fh,
            "needs_review": not (fh["title"] >= 0.8 and fh["salary"] and fh["work_year"]),
        })

    # ---- 2) 真实企业截图 ----
    for j, p in enumerate(sorted(
            os.path.join(REAL_DIR, f) for f in os.listdir(REAL_DIR) if f.lower().endswith(".png"))):
        text = ocr(Image.open(p))
        # 薪酬候选：xx.xx 或 xx.x 后面跟「万」
        cand = re.findall(r"\d+\.\d{1,2}", text)
        rows.append({
            "id": "img_r%02d" % (j + 1), "kind": "real_shot",
            "file": os.path.relpath(p, ROOT).replace("\\", "/"),
            "source": os.path.basename(p).split(".")[0],
            "ocr_text": text.strip(), "char_acc": None,
            "field": {"salary_candidates": cand[:8]},
            "needs_review": True,
        })

    with open(os.path.join(IMG_DIR, "ocr_result.jsonl"), "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    n = stats["synth"]
    avg = sum(stats["char"]) / max(1, len(stats["char"]))
    real = [r for r in rows if r["kind"] == "real_shot"]
    md = []
    md.append("# 图像通道跑通记录\n")
    md.append("引擎：Windows 内置 OCR（winocr，离线，无需联网），语言 zh-Hans。\n")
    md.append("## 合成招聘页截图（已知真值，可算准不准）\n")
    md.append("| 项目 | 结果 |\n|---|---|")
    md.append("| 样本数 | %d |" % n)
    md.append("| 平均字符准确率 | %.1f%% |" % (avg * 100))
    md.append("| 岗位名命中（≥80%% 字符） | %d / %d |" % (stats["title"], n))
    md.append("| 年薪命中（数值完全一致） | %d / %d |" % (stats["salary"], n))
    md.append("| 经验年限命中 | %d / %d |" % (stats["year"], n))
    md.append("| 需人工复核 | %d / %d |" % (sum(1 for r in rows if r["kind"] == "synth_shot" and r["needs_review"]), n))
    md.append("\n## 真实企业公开截图（不宣称准确率）\n")
    md.append("| 文件 | 识别字数 | 薪酬候选 | 结论 |\n|---|---|---|---|")
    for r in real:
        md.append("| %s | %d | %s | 需复核 |" % (
            os.path.basename(r["file"]), len(r["ocr_text"]),
            "、".join(r["field"]["salary_candidates"][:5]) or "—"))
    md.append("\n## 口径\n")
    md.append("- 合成截图只做渲染，版式与文字来自 data/real/market_samples.json 的真实岗位记录，真值可直接比对。\n")
    md.append("- 真实截图中文识别有错字（人名、栏目名常见错），因此一律标 needs_review=True，进方案前必须人工确认。\n")
    md.append("- 图像通道只抽「数值类」字段（年薪、年限），不抽公司名与人名 —— 这两类 OCR 错字率高，不可作为依据。\n")
    open(os.path.join(IMG_DIR, "ocr_report.md"), "w", encoding="utf-8").write("\n".join(md))

    print("synth=%d avg_char=%.1f%% title=%d/%d salary=%d/%d year=%d/%d review=%d" % (
        n, avg * 100, stats["title"], n, stats["salary"], n, stats["year"], n,
        sum(1 for r in rows if r["kind"] == "synth_shot" and r["needs_review"])))
    print("real=%d" % len(real))
    print("out:", os.path.join(IMG_DIR, "ocr_result.jsonl"))


if __name__ == "__main__":
    main()
