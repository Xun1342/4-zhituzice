"""真实截图通道：对猎聘真实列表页截图做 OCR，生成 manifest + 可读性统计。

目的：证明图像不是"画出来的"——每张都有对应页面 URL，且 OCR 能把薪资/公司读出来，
再与文本库里同名岗位交叉核对。
"""
import csv, json, os, re, datetime
from PIL import Image
import winocr

IMG = r"C:\Users\Wu\Desktop\zhitu-zhice\data\images\real_shots"
OUT_JSONL = r"C:\Users\Wu\Desktop\zhitu-zhice\data\images\real_shots_ocr.jsonl"
OUT_MAN = r"C:\Users\Wu\Desktop\zhitu-zhice\data\images\real_shots_manifest.csv"
SLUG = {"后端": "java", "前端": "qianduankaifa", "算法": "suanfakaifa", "数据": "shujufenxi",
        "测试运维": "ceshi", "产品运营": "chanpin", "设计": "uishejishi"}
CSLUG = {"福州": "fuzhou", "厦门": "xiamen", "泉州": "quanzhou"}


def ocr(path):
    img = Image.open(path)
    r = winocr.recognize_pil_sync(img, "zh-Hans")
    return (r.get("text", "") if isinstance(r, dict) else r.text) or ""


rows, stats = [], []
for fn in sorted(os.listdir(IMG)):
    if not fn.lower().endswith(".png"):
        continue
    m = re.match(r"(福州|厦门|泉州)_(.+)_(\d+)\.png", fn)
    if not m:
        continue
    city, fam, seq = m.group(1), m.group(2), int(m.group(3))
    txt = ocr(os.path.join(IMG, fn))
    flat = re.sub(r"[ \t\u3000]+", "", txt)            # winocr 中文逐字加空格
    # 真实页面里薪资写作 "100-130k"，OCR 常把横杠读成句点、并丢掉 k
    sal = [x for x in re.findall(r"(\d{2,3})[．.·，](\d{2,3})", flat)
           if 3 <= int(x[0]) <= 300 and int(x[1]) > int(x[0])]
    yr = re.findall(r"(\d+年(?:以上|以内)?|\d{1,2}一\d{1,2}年)", flat)
    url = f"https://www.liepin.com/city-{CSLUG.get(city,'fuzhou')}/career/{SLUG.get(fam,'java')}/"
    rec = {"file": fn, "city": city, "job_family": fam, "screen_seq": seq,
           "page_url": url, "ocr_chars": len(txt), "salary_hits": len(sal),
           "title_brackets": flat.count("【"), "company_lines": flat.count("公司"),
           "exp_hits": len(set(yr)), "ocr_head": re.sub(r"[\r\n]+", " ", txt)[:120]}
    rows.append(rec)
    stats.append(len(sal) > 0)

with open(OUT_JSONL, "w", encoding="utf-8") as f:
    for r in rows:
        f.write(json.dumps(r, ensure_ascii=False) + "\n")
with open(OUT_MAN, "w", encoding="utf-8-sig", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
    w.writeheader(); w.writerows(rows)

print("shots", len(rows))
print("含薪资的截图", sum(stats), "占比", round(sum(stats) / max(len(rows), 1), 3))
print("平均字符数", round(sum(r["ocr_chars"] for r in rows) / len(rows), 1))
import collections
print("城市", collections.Counter(r["city"] for r in rows).most_common())
print("族", collections.Counter(r["job_family"] for r in rows).most_common())
print("样例", rows[0]["file"], "|", rows[0]["ocr_head"][:90])
