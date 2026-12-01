"""图像通道的诚实证据表。

三层分开写，不许混：
A. 真实年报截图（2 张）逐字段比对——真值由人工读图确定，OCR 文本取自 ocr_result.jsonl
B. 真实招聘截图（46 张）只统计"薪资候选能否被读到"，不冒充准确率
C. 117 张渲染图仅作 OCR 基线自测，不进质量统计（自己出题自己答，不能当采集证据）
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "processed" / "ocr_compare"

# A1 星网锐捷 2025 年报管理层薪酬（图上共 12 个薪资值）
XNRJ = [
    ("阮加勇", 153.49, "found", "153．49", "小数点被识别为全角句点，数值可读"),
    ("黄昌洪", 116.12, "repairable", "11 & 12", "1 与 6 混淆，需人工修"),
    ("郑炜彤", 99.46, "found", "99．46", "小数点全角，数值可读"),
    ("魏和文", 87.5, "lost", "", "整行漏检"),
    ("王志刚", 85.46, "found", "85．46", "小数点全角，数值可读"),
    ("李怀宇", 68.81, "found", "68．81", "小数点全角，数值可读"),
    ("郑宏", 44.36, "lost", "", "整行漏检"),
    ("李寅彦", 27.59, "found", "27．59", "小数点全角，数值可读"),
    ("陈勇", 11.6, "found", "11．6", "小数点全角，数值可读"),
    ("郑相涵", 8.4, "lost", "", "三名独立董事同为 8.4，同名多值整块丢失"),
    ("洪芳芳", 8.4, "lost", "", "同上"),
    ("谢帮生", 8.4, "lost", "", "同上"),
]
XNRJ_NAMES = [
    ("阮加勇", "阮加菪", False), ("黄昌洪", "黄昌淇", False), ("郑炜彤", "郑炜彤", True),
    ("魏和文", "怀宇", False), ("谢帮生", "谢帮生", True),
]

# A2 顶点软件 2025 年报员工薪酬统计（11 个关键数值）
DFSOFT = [
    ("员工总数", 1672, "found", "1672", "整数直接可读"),
    ("人均薪酬（万）", 20.17, "repairable", "20 彐 7 万", "『.1』被识别为『彐』，需人工修"),
    ("人均创收（万）", 34.78, "found", "34．78 万", "小数点全角，数值可读"),
    ("人均创利（万）", 10.68, "found", "10．68 万", "小数点全角，数值可读"),
    ("员工数行业中位", 1486, "found", "1486", "整数直接可读"),
    ("薪酬行业中位（万）", 25.79, "found", "25．79 万", "小数点全角，数值可读"),
    ("创收行业中位（万）", 54.79, "found", "54．79 万", "小数点全角，数值可读"),
    ("员工数同比", -7.93, "repairable", "一 7 、 93", "负号被识别为汉字『一』，小数点被识别为『、』"),
    ("薪酬同比", -2.39, "repairable", "一 2 、 39", "同上一类"),
    ("创收同比", -4.84, "repairable", "4 ． 84", "负号丢失，正负方向读错"),
    ("创利同比", 0.61, "found", "0 ． 61", "小数点全角，数值可读"),
]


def tally(rows):
    c = sum(1 for r in rows if r[2] == "found")
    rp = sum(1 for r in rows if r[2] == "repairable")
    lost = sum(1 for r in rows if r[2] == "lost")
    return {"total": len(rows), "found": c, "repairable": rp, "lost": lost,
            "direct_rate": round(c / len(rows), 4), "recoverable_rate": round((c + rp) / len(rows), 4)}


def run():
    OUT.mkdir(parents=True, exist_ok=True)
    shots = [json.loads(x) for x in
             (ROOT / "data/images/real_shots_ocr.jsonl").read_text(encoding="utf-8").strip().split("\n") if x.strip()]
    hit = [s for s in shots if int(s.get("salary_hits") or 0) > 0]
    avg_chars = round(sum(int(s.get("ocr_chars") or 0) for s in shots) / len(shots), 1)

    a1, a2 = tally(XNRJ), tally(DFSOFT)
    allrows = XNRJ + DFSOFT
    overall = tally(allrows)

    rep = {
        "generated_at": "2026-11-25",
        "A_real_annual_report": {
            "files": ["data/images/ocr_in/xnrj.png", "data/images/ocr_in/dfsoft.png"],
            "truth_note": "真值由人工逐行读图确定（2026-11-25），OCR 文本取自 data/images/ocr_result.jsonl 的 img_r01/img_r03",
            "xnrj": {"tally": a1, "rows": [{"name": n, "truth": t, "status": s, "ocr": o, "cause": c}
                                          for n, t, s, o, c in XNRJ],
                     "names": [{"truth": t, "ocr": o, "ok": k} for t, o, k in XNRJ_NAMES]},
            "dfsoft": {"tally": a2, "rows": [{"field": n, "truth": t, "status": s, "ocr": o, "cause": c}
                                             for n, t, s, o, c in DFSOFT]},
            "overall": overall,
        },
        "B_real_job_shots": {
            "count": len(shots), "salary_hit": len(hit),
            "salary_hit_rate": round(len(hit) / len(shots), 4) if shots else 0,
            "avg_ocr_chars": avg_chars,
            "usage": "只作『能否读到薪资线索』的统计，金额不作为入库数值",
        },
        "C_synthetic_baseline": {
            "count": 117,
            "usage": "渲染图 + 自写真值，仅用于 OCR 流程回归，禁止计入采集质量指标",
        },
    }
    (OUT.with_suffix(".json")).write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")

    def table(rows, header):
        out = [f"| {header[0]} | {header[1]} | OCR 结果 | 判定 | 错因 |", "|---|---|---|---|---|"]
        for r in rows:
            out.append(f"| {r[0]} | {r[1]} | `{r[3] or '—'}` | {r[2]} | {r[4]} |")
        return out

    md = ["# 图像通道证据表（真实 vs 基线，分开记）", "",
          "## A. 真实年报截图逐字段比对", "",
          "真值由人工读图确定，OCR 文本来自本机 winocr 的实际输出，未做人工修补后再统计。", "",
          "### A1 星网锐捷 2025 年报管理层薪酬（12 个薪资值）", ""]
    md += table(XNRJ, ("姓名", "真值（万元）"))
    md += ["", f"结果：直接可用 **{a1['found']}/12（{a1['direct_rate']:.1%}）**，"
              f"可修复 {a1['repairable']}，整行丢失 {a1['lost']}，可还原率 {a1['recoverable_rate']:.1%}。",
          "", "人名识别：", ""]
    for t, o, k in XNRJ_NAMES:
        md.append(f"- {t} → `{o}`（{'正确' if k else '错误'}）")
    md += ["", "### A2 顶点软件 2025 年报员工薪酬统计（11 个关键数值）", ""]
    md += table(DFSOFT, ("字段", "真值"))
    md += ["", f"结果：直接可用 **{a2['found']}/11（{a2['direct_rate']:.1%}）**，"
              f"可修复 {a2['repairable']}，丢失 {a2['lost']}，可还原率 {a2['recoverable_rate']:.1%}。",
          "", "## B. 真实招聘列表截图（46 张）", "",
          f"- 张数：{len(shots)}，其中能读到至少一个薪资候选 {len(hit)} 张（**{len(hit)/len(shots):.1%}**），平均 OCR 字符 {avg_chars}",
          "- 已知错例：猎聘原文 `100-130k` 被读成 `100．130`，横杠变全角句点且丢掉单位 k，因此金额只作为线索，不入库",
          "- 用途：证明图像类数据可以进来、能定位、能回读；不作为分位计算的数值来源",
          "", "## C. 渲染图（117 张）", "",
          "自写真值 + 自渲染，只用于 OCR 流程回归。字符准确率 0.87–0.93 是**自己出题自己答**，"
          "不能当采集证据，也不能写进质量指标。", "",
          "## 结论口径（答辩可直接用）", "",
          f"年报表格类截图：直接可用 {overall['found']}/{overall['total']}（{overall['direct_rate']:.1%}），"
          f"修复后可还原 {overall['recoverable_rate']:.1%}；错因高度集中在三类——小数点被识别为全角符号、"
          "负号被识别为汉字『一』、同名多值整块漏检。所以 OCR 在我们这里承担的是"
          "『截图存档 + 数值复核』，不是数值来源；要入库必须人工或规则复核，这一点我们不做美化。"]
    (OUT.with_suffix(".md")).write_text("\n".join(md), encoding="utf-8")
    print(json.dumps({"A1": a1, "A2": a2, "overall": overall,
                      "B": {"n": len(shots), "hit": len(hit)}}, ensure_ascii=False))


if __name__ == "__main__":
    run()
