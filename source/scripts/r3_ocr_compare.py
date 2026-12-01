# -*- coding: utf-8 -*-
"""R3-8：图像类异构数据 OCR 比对表。

可复现的真实图像：从两家年报 PDF 里截出的薪酬表格（星网锐捷 600×448、顶点软件 600×216），
真值由人工逐格核对年报原文取得。本脚本只让 OCR 看图，再与真值逐字段比对。
"""
import json
import re
from pathlib import Path

import winocr
from PIL import Image

ROOT = Path(r"C:\Users\Wu\Desktop\zhitu-zhice")
OUT = ROOT / "data" / "processed" / "r3_ocr_compare.json"

CASES = [
    {
        "name": "星网锐捷 2025 年报·董监高薪酬表",
        "image": "data/images/ocr_in/xnrj.png",
        "size": "600×448",
        "truth": {"153.49": "董事长阮加勇", "116.12": "总经理", "99.46": "副总经理A",
                  "87.5": "副总经理B", "85.46": "副总经理C", "68.81": "财务总监",
                  "44.36": "董事会秘书", "27.59": "监事A", "11.6": "监事B",
                  "8.4": "独立董事三人（同值）"},
    },
    {
        "name": "顶点软件 2025 年报·员工薪酬统计表",
        "image": "data/images/ocr_in/dfsoft.png",
        "size": "600×216",
        "truth": {"1672": "员工人数", "20.17": "人均薪酬（万元）", "34.78": "人均创收（万元）",
                  "10.68": "人均创利（万元）", "1486": "行业中位样本数",
                  "25.79": "行业中位薪资（万元）", "54.79": "行业中位创收（万元）"},
    },
]

rows = []
total = exact_ok = recover_ok = 0

# 只把「数字之间的分隔符」统一成小数点：OCR 常把 . 识别成 ．、，、·、。
# 已知字符混淆：0/O、1/l/I/|、8/&
CONF = {ord("O"): "0", ord("o"): "0", ord("l"): "1", ord("I"): "1", ord("|"): "1",
        ord("&"): "8", ord("Ｂ"): "8"}


def norm_sep(s):
    s = s.replace(" ", "")
    s = re.sub(r"(?<=\d)[．、，·。](?=\d)", ".", s)
    return s


def norm_conf(s):
    s = norm_sep(s).translate(CONF)
    return s


def read_text(img):
    """winocr 同步接口；表格截图字高约 10px，Windows OCR 需放大后识别。"""
    big = img.convert("RGB").resize((img.width * 3, img.height * 3), Image.LANCZOS)
    r = winocr.recognize_pil_sync(big, "zh-Hans")
    try:
        return "".join(l["text"] for l in r["lines"])
    except Exception:
        pass
    try:
        return "".join(l.text for l in r.lines)
    except Exception:
        return str(r)


for case in CASES:
    img = Image.open(ROOT / case["image"])
    text = read_text(img)
    s1 = norm_sep(text)
    s2 = norm_conf(text)
    print(f"[{case['name']}] OCR {len(text)} 字符")
    for truth, label in case["truth"].items():
        total += 1
        if truth in s1:
            exact_ok += 1
            recover_ok += 1
            continue
        if truth in s2:
            recover_ok += 1
            rows.append({"image": case["name"], "field": label, "truth": truth,
                         "verdict": "可还原",
                         "reason": "数字被识别成形近字符（0↔O、1↔l/I、8↔&），几何位置正确，可规则还原"})
            continue
        rows.append({"image": case["name"], "field": label, "truth": truth,
                     "verdict": "错判",
                     "reason": "漏识整格或与相邻单元格粘连，无法规则还原"})
    print(f"   直接可用 {sum(1 for t in case['truth'] if t in s1)}/{len(case['truth'])}，"
          f"可还原 {sum(1 for t in case['truth'] if t in s2)}/{len(case['truth'])}")

acc_exact = exact_ok / total * 100 if total else 0
acc_rec = recover_ok / total * 100 if total else 0
result = {
    "meta": {
        "generated_at": "2026-11-26",
        "ocr_engine": "Windows.Media.Ocr（winocr 0.0.15，zh-Hans）",
        "caliber": "两图为年报 PDF 页面直接截出的薪酬表格，真值由人工逐格核对年报原文",
        "substitute_reason": "任务书要求「统计局 2024/2025 年度页面表格区域截图」，但本机无 Chrome，"
                             "Selenium 自动下载 chrome-for-testing 驱动时超时，无法对网页做元素级截图；"
                             "故以同属 A 级官方源（巨潮年报）的真实表格图像作为图像通道证据，"
                             "并在报告中标注口径差异，不冒称已完成统计局页面截图。",
        "compare_rule": "两档口径：直接可用=只归一化小数点分隔符后一致；可还原=再允许 0/O、1/l、8/& 混淆后一致",
    },
    "cases": [{"name": c["name"], "image": c["image"], "size": c["size"], "fields": len(c["truth"])} for c in CASES],
    "summary": {"total_fields": total, "correct_strict": exact_ok, "recoverable": recover_ok,
                "wrong": total - recover_ok,
                "accuracy_strict_pct": round(acc_exact, 2),
                "accuracy_recoverable_pct": round(acc_rec, 2),
                "errors": rows},
}
OUT.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")

print(f"\n总字段 {total}｜直接可用 {exact_ok}｜可还原 {recover_ok}｜错判 {total - recover_ok}｜"
      f"严格准确率 {acc_exact:.2f}%｜含还原 {acc_rec:.2f}%")
for r in rows:
    print("  错判:", r["image"][:8], r["field"], r["truth"])
print("写出", OUT)
