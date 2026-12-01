"""docx 渲染自检：结构、字体、表格不跨页、下载可用。

跑法：python scripts/test_export.py
判定：全部 PASS 才算 R5-10 交付。这里必须真读回生成的 docx 检查，
不能只看函数没报错——字体没设 eastAsia 时，Save 照样成功，打开才是方框。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from docx import Document  # noqa: E402
from docx.oxml.ns import qn  # noqa: E402

from src.agent import orchestrator  # noqa: E402
from src.common.config import data_path  # noqa: E402
from src.web.app import create_app  # noqa: E402
from src.web.export_docx import render_document  # noqa: E402

OUT = data_path("processed", "exports")
PASS, FAIL = "PASS", "FAIL"
results: list[tuple[str, str, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    results.append((PASS if cond else FAIL, name, detail))


def main() -> int:
    S1 = {"employees": 118, "city": "福州", "budget": 900000,
          "positions": [{"job_family": "后端开发", "headcount": 3, "level": "L2"}],
          "salary_band": {"min": 150000, "max": 220000}, "turnover_rate": 0.18,
          "headcount_by_family": {"后端开发": 30, "前端开发": 12, "软件测试": 8},
          "turnover_by_family": ["后端开发", "前端开发"]}

    plan = orchestrator.run(S1)
    check("1 推演可用", plan.get("ok") is True, str(plan.get("error"))[:100])
    blocks = plan["data"]["blocks"]

    doc = {
        "title": "用人决策建议书",
        "meta": {"city": "福州", "employees": 118, "generated_from": "职途智策 v7",
                 "unit_note": "金额单位：人民币元；替换成本为代理值，非净收益"},
        "sections": [
            {"no": 1, "name": "结论摘要", "content": blocks["summary"]["lines"]},
            {"no": 2, "name": "招聘组合", "content": blocks["hiring_plan"]},
            {"no": 3, "name": "薪资建议", "content": blocks["salary_advice"]},
            {"no": 4, "name": "留人安排", "content": blocks["retention"]},
            {"no": 5, "name": "预算分配", "content": blocks["budget"]},
            {"no": 6, "name": "执行路径", "content": blocks["execution"]},
        ],
        "appendix": {"name": "依据附录", "content": blocks["evidence"]},
        "risks": blocks["risks"],
    }
    out = render_document(doc, OUT / "selftest.docx")
    check("2 文件生成", out.exists() and out.stat().st_size > 20000,
          f"{out.stat().st_size if out.exists() else 0} bytes")

    # 真读回来检查
    d = Document(str(out))
    check("3 能被 Word 打开（读回成功）", len(d.paragraphs) > 20, f"{len(d.paragraphs)} 段")
    check("4 六节加附录共 7 张以上表格", len(d.tables) >= 7, f"{len(d.tables)} 张表")

    # eastAsia 字体：run 级设了就算过；Word 参与更新目录后会合并 run、把字符格式
    # 上收到段落样式，这时按样式链（含 basedOn）兜底，两者任一命中即视为正常显示
    def _has_east(rpr):
        if rpr is None:
            return False
        rf = rpr.find(qn("w:rFonts"))
        return bool(rf is not None and rf.get(qn("w:eastAsia")))

    def _style_east(style):
        while style is not None:
            if _has_east(style.element.rPr):
                return True
            style = style.base_style
        return False

    body_ok = body_n = body_style = 0
    for p in d.paragraphs:
        se = _style_east(p.style)
        for r in p.runs:
            if not r.text.strip():
                continue
            body_n += 1
            if _has_east(r._element.rPr):
                body_ok += 1
            elif se:
                body_style += 1
    check("5 中文字体已设 eastAsia",
          body_n > 0 and body_ok + body_style == body_n,
          f"run 级 {body_ok}/{body_n}，样式兜底 {body_style}")

    cell_ok = cell_n = cell_style = 0
    for t in d.tables:
        for row in t.rows:
            for c in row.cells:
                for p in c.paragraphs:
                    se = _style_east(p.style)
                    for r in p.runs:
                        if not r.text.strip():
                            continue
                        cell_n += 1
                        if _has_east(r._element.rPr):
                            cell_ok += 1
                        elif se:
                            cell_style += 1
    check("6 表格内文字也设了 eastAsia（最容易漏）",
          cell_n > 0 and cell_ok + cell_style == cell_n,
          f"run 级 {cell_ok}/{cell_n}，样式兜底 {cell_style}")

    # 不跨页：每行都有 cantSplit
    ok_split = True
    for t in d.tables:
        for row in t.rows:
            trpr = row._tr.trPr
            if trpr is None or trpr.find(qn("w:cantSplit")) is None:
                ok_split = False
    check("7 所有表格行禁止跨页断行", ok_split, "cantSplit 缺失" if not ok_split else "")

    # 表头重复
    hdr_repeat = all(
        t.rows[0]._tr.trPr is not None and t.rows[0]._tr.trPr.find(qn("w:tblHeader")) is not None
        for t in d.tables)
    check("8 表头跨页重复", hdr_repeat, "")

    sec = d.sections[0]
    check("9 A4 与 2.5cm 页边距",
          abs(sec.page_width.cm - 21) < 0.2 and abs(sec.left_margin.cm - 2.5) < 0.2,
          f"{sec.page_width.cm:.1f}×{sec.page_height.cm:.1f}cm，左边距 {sec.left_margin.cm:.1f}cm")

    footer_xml = sec.footer.paragraphs[0]._p.xml if sec.footer.paragraphs else ""
    check("10 页脚有页码域", "PAGE" in footer_xml, "")

    # 正常体里不许出现英文键名
    leaked = [k for k in ("job_family", "offer_range", "band_check", "replace_proxy")
              if any(k in p.text for p in d.paragraphs)]
    check("11 正文无英文键名泄漏", not leaked, str(leaked))

    # 接口层：真调一次导出与下载
    app = create_app()
    app.config["TESTING"] = True
    c = app.test_client()
    r = c.post("/api/export", json={"blocks": blocks, "render": True})
    j = r.get_json() or {}
    check("12 接口导出成功", j.get("code") == 0 and (j.get("data") or {}).get("download_url"),
          str(j.get("msg"))[:80])
    url = (j.get("data") or {}).get("download_url")
    if url:
        rr = c.get(url)
        check("13 下载接口可拿到文件",
              rr.status_code == 200 and len(rr.data) > 20000,
              f"{rr.status_code} / {len(rr.data)} bytes")
    r = c.post("/api/export", json={"blocks": {"summary": {}}, "render": True})
    check("14 八块不齐拒绝导出", (r.get_json() or {}).get("code") == 1001, "")

    fails = [x for x in results if x[0] == FAIL]
    for s, n, det in results:
        print(f"[{s}] {n}" + (f"  ← {det}" if s == FAIL else ""))
    print(f"\n{len(results) - len(fails)}/{len(results)} 通过")
    print(f"样张：{out}")
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
