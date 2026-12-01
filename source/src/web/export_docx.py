"""R5-10 决策建议书 docx 渲染。

为什么单独一个文件而不塞进 routes：排版是前端职责，接口只负责组装数据。
这份渲染器只吃 /api/export 返回的 document 结构，不碰任何业务计算。

排版四条硬要求（都是踩过的坑）：
1 中文必须设 eastAsia 字体，只设 font.name 会让 Word 显示成方框；
2 表格必须 cantSplit，否则一行数字被切到下一页，评审直接看不懂；
3 表头跨页要重复（tblHeader），长表翻页后没有表头等于没有；
4 A4、页边距 2.5cm、正文宋体小四、行距 1.5，与课程材料一致。
"""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from src.common.log import get_logger

BODY_FONT = "宋体"
HEAD_FONT = "黑体"
BODY_SIZE = 12      # 小四
LINE_SPACING = 1.5

# 字段中文名，与前端保持同一套，避免报告里出现英文键
LABELS = {
    "job_family": "岗位族", "headcount": "人数", "level": "级别", "priority": "优先级",
    "reason": "理由", "offer_range": "报价区间", "recommend": "建议报价",
    "market_percentile": "市场分位", "band_check": "倒挂检查", "risk_level": "风险",
    "action": "干预动作", "covered": "覆盖人数", "cost": "成本", "note": "说明",
    "recruit": "招人成本", "retain": "留人·培训", "adjust": "留人·调薪", "total": "合计",
    "budget": "预算", "margin": "结余", "compliant": "是否合规",
    "channel_priority": "渠道优先级", "time_to_hire": "到岗周期", "milestones": "里程碑",
    "tradeoff_order": "取舍顺序", "claim": "结论", "source_type": "来源类型", "loc": "定位",
    "assumptions": "替代值清单", "gaps": "数据缺口", "not_applicable": "不适用情形",
}


def _font(run, size=BODY_SIZE, bold=False, name=BODY_FONT, color=None):
    """中文必须同时写 ascii 与 eastAsia，否则 Word 里显示方框。"""
    run.font.name = name
    run.font.size = Pt(size)
    run.font.bold = bold
    if color:
        run.font.color.rgb = RGBColor(*color)
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    rfonts.set(qn("w:ascii"), name)
    rfonts.set(qn("w:hAnsi"), name)
    rfonts.set(qn("w:eastAsia"), name)
    return run


def _para(doc, text="", size=BODY_SIZE, bold=False, name=BODY_FONT, indent=True,
          space_after=6, align=None, color=None):
    p = doc.add_paragraph()
    pf = p.paragraph_format
    pf.line_spacing = LINE_SPACING
    pf.space_after = Pt(space_after)
    if indent:
        pf.first_line_indent = Pt(size * 2)
    if align is not None:
        p.alignment = align
    if text:
        _font(p.add_run(str(text)), size, bold, name, color)
    return p


def _heading(doc, text, level=1):
    """必须用内置 Heading 1/2 样式：目录域只认内置标题样式，
    自己造 outlineLvl 段落会出现"错误！未定义书签"。字体在样式级和 run 级各设一遍。"""
    style = doc.styles[f"Heading {level}"]
    style.font.name = HEAD_FONT
    style.font.size = Pt(16 if level == 1 else 14)
    style.font.bold = True
    style.font.color.rgb = RGBColor(0x1F, 0x4E, 0x79)
    rpr = style.element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    for a in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
        rfonts.set(qn(a), HEAD_FONT)
    p = doc.add_heading(text, level=level)
    pf = p.paragraph_format
    pf.space_before = Pt(14 if level == 1 else 10)
    pf.space_after = Pt(8)
    pf.keep_with_next = True
    for run in p.runs:
        _font(run, 16 if level == 1 else 14, True, HEAD_FONT, (0x1F, 0x4E, 0x79))
    return p


def _cell_text(cell, text, bold=False, size=10.5):
    cell.text = ""
    p = cell.paragraphs[0]
    p.paragraph_format.line_spacing = 1.15
    p.paragraph_format.space_after = Pt(2)
    _font(p.add_run(str(text)), size, bold)
    # 单元格垂直居中
    tcpr = cell._tc.get_or_add_tcPr()
    va = OxmlElement("w:vAlign")
    va.set(qn("w:val"), "center")
    tcpr.append(va)


def _table(doc, headers, rows, widths=None):
    tbl = doc.add_table(rows=1, cols=len(headers))
    tbl.style = "Table Grid"
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    tbl.autofit = True

    hdr = tbl.rows[0]
    # 表头跨页重复 + 整行不拆页
    trpr = hdr._tr.get_or_add_trPr()
    th = OxmlElement("w:tblHeader")
    th.set(qn("w:val"), "true")
    trpr.append(th)
    cant = OxmlElement("w:cantSplit")
    trpr.append(cant)
    for i, h in enumerate(headers):
        _cell_text(hdr.cells[i], h, bold=True)
        shd = OxmlElement("w:shd")
        shd.set(qn("w:fill"), "EEF3F8")
        hdr.cells[i]._tc.get_or_add_tcPr().append(shd)

    for r in rows:
        row = tbl.add_row()
        cant = OxmlElement("w:cantSplit")
        row._tr.get_or_add_trPr().append(cant)
        for i, v in enumerate(r):
            _cell_text(row.cells[i], "—" if v is None else v)

    if widths:
        for i, w in enumerate(widths):
            for row in tbl.rows:
                row.cells[i].width = Cm(w)
    doc.add_paragraph().paragraph_format.space_after = Pt(2)
    return tbl


def _field_runs(p, instr, cache_text="", size=BODY_SIZE, dirty=False):
    """复杂域必须拆成五个 run：begin / instrText / separate / 结果 / end。
    全塞进同一个 run 时 Word 不认缓存结果，会直接显示"错误！未定义书签"。"""
    def _fc(kind, dirty_flag=False):
        r = p.add_run()
        _font(r, size)
        el = OxmlElement("w:fldChar")
        el.set(qn("w:fldCharType"), kind)
        if dirty_flag:
            el.set(qn("w:dirty"), "true")
        r._r.append(el)

    _fc("begin", dirty)
    r_instr = p.add_run()
    _font(r_instr, size)
    it = OxmlElement("w:instrText")
    it.set(qn("xml:space"), "preserve")
    it.text = f" {instr} "
    r_instr._r.append(it)
    _fc("separate")
    r_res = p.add_run()
    _font(r_res, size)
    r_res.text = cache_text
    _fc("end")


def _footer_page_number(section):
    p = section.footer.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _field_runs(p, "PAGE", "1", 9)


def _toc(doc):
    """目录域：dirty=true 让 Word 打开时自动算页码；缓存文本写成提示，
    这样即使域没更新也不会出现"错误！未定义书签"这种废页。"""
    p = doc.add_paragraph()
    p.paragraph_format.first_line_indent = Pt(0)
    _field_runs(p, 'TOC \\o "1-2" \\h \\z \\u',
                "（此页为目录域，若未显示条目请按 Ctrl+A 后按 F9 更新）",
                BODY_SIZE, dirty=True)


def _set_compat(doc):
    """声明 compatibilityMode=15，否则 Word 标题栏显示"兼容性模式"，旧模式对域的处理更保守。"""
    settings = doc.settings.element
    compat = settings.find(qn("w:compat"))
    if compat is None:
        compat = OxmlElement("w:compat")
        settings.append(compat)
    for cs in compat.findall(qn("w:compatSetting")):
        if cs.get(qn("w:name")) == "compatibilityMode":
            cs.set(qn("w:val"), "15")
            return
    cs = OxmlElement("w:compatSetting")
    cs.set(qn("w:name"), "compatibilityMode")
    cs.set(qn("w:uri"), "http://schemas.microsoft.com/office/word")
    cs.set(qn("w:val"), "15")
    compat.append(cs)


def word_update_fields(path: str | Path) -> bool:
    """让 Word 把目录页码算实。返回 True 表示已写实。

    三条设计取舍：
    1 没装 Word / 不是 Windows / 没装 pywin32 一律返回 False 并跳过，不抛异常；
    2 用 DispatchEx 另起实例，不抢用户正在编辑的那个 Word；
    3 更新目录这种锦上添花的事失败，绝不能让导出失败——所以整段 try 到底。
    """
    if os.environ.get("ZHITU_WORD_AUTOUPDATE", "1") == "0":
        return False
    try:
        import win32com.client as win32
    except Exception:
        return False

    target = str(Path(path).resolve())
    word = None
    try:
        word = win32.DispatchEx("Word.Application")
        word.Visible = False
        word.DisplayAlerts = 0
        doc = word.Documents.Open(target, ReadOnly=False, ConfirmConversions=False,
                                  AddToRecentFiles=False)
        try:
            for toc in doc.TablesOfContents:
                toc.Update()
            doc.Fields.Update()
            doc.Repaginate()
            doc.Save()
        finally:
            doc.Close(SaveChanges=0)
        return True
    except Exception as exc:
        # Word 不可用只意味着"不转 PDF"，docx 本身已生成，主流程继续；但要留痕，否则线上排查无从下手
        get_logger("export").warning("Word 转 PDF 失败，保留 docx：%s", exc)
        return False
    finally:
        if word is not None:
            try:
                word.Quit()
            except Exception as exc:
                get_logger("export").debug("Word 退出异常：%s", exc)


def _fmt(v):
    """所有分支都必须返回字符串，否则 join 会炸——嵌套 dict/list 里混着 int 是常态。"""
    if v is None:
        return "—"
    if isinstance(v, bool):
        return "是" if v else "否"
    if isinstance(v, float):
        return f"{v:,.0f}" if abs(v) >= 1000 else f"{v:g}"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, list):
        return "；".join(_fmt(x) for x in v)
    if isinstance(v, dict):
        return "，".join(f"{LABELS.get(k, k)} {_fmt(x)}" for k, x in v.items())
    return str(v)


def _content_to_block(doc, content):
    if not content:
        _para(doc, "（本节无内容）")
        return
    # 决策备忘录：内部是"小标题 + 整段"，不能走表格分支，否则文字会被压进单元格
    if isinstance(content, dict) and content.get("__script__") is not None:
        s = content.get("__script__") or {}
        for j in s.get("jd") or []:
            _heading(doc, f"{j.get('title') or ''}（带宽 {j.get('band') or '—'}）", 2)
            _para(doc, "必须：" + "；".join(j.get("must") or []))
            _para(doc, "加分：" + "；".join(j.get("nice") or []))
            _para(doc, "卖点：" + "；".join(j.get("selling") or []))
            if j.get("avoid"):
                _para(doc, "不要写：" + str(j["avoid"]), 9, indent=False, color=(0x5B, 0x66, 0x75))
        if s.get("talk"):
            _heading(doc, "谈薪话术（按场景）", 2)
            for t in s.get("talk") or []:
                _para(doc, f"【{t.get('scene') or ''}】", 11, True, indent=False, space_after=2)
                for line in t.get("lines") or []:
                    _para(doc, "· " + str(line))
        if s.get("note"):
            _para(doc, s["note"], 9, indent=False, color=(0x5B, 0x66, 0x75))
        return
    # 留人策略计算：答辩时要能翻到"每族每档、为什么选它"，不是只看一句结论
    if isinstance(content, dict) and content.get("__strategy__") is not None:
        s = content.get("__strategy__") or {}
        if s.get("reading"):
            _para(doc, str(s["reading"]), 10, indent=False)
        rows = s.get("rows") or []
        if rows:
            _table(doc,
                   ["岗位族", "风险", "在岗", "覆盖", "调薪", "ROI", "留人成本(万)"],
                   [[r.get("job_family"), r.get("risk_level") or "—", r.get("headcount") or "—",
                     r.get("cover") or 0,
                     (f"{(r.get('raise_ratio') or 0):.0%}" if (r.get("raise_ratio") or 0) > 0
                      else ("只培训" if r.get("train") else "不动作")),
                     (_fmt(r.get("roi")) if r.get("roi") is not None else "—"),
                     (f"{(r.get('cost') or 0) / 10000:.1f}" if r.get("p50") else "—")]
                    for r in rows],
                   widths=[2.6, 1.4, 1.6, 1.6, 1.8, 1.6, 2.4])
            for r in rows:
                if r.get("mode"):
                    _para(doc, f"{r['job_family']}：{r.get('mode')} —— {r.get('reason') or ''}", 9,
                          indent=False, color=(0x5B, 0x66, 0x75))
        if s.get("order_trace"):
            _heading(doc, "七条排序逐条判定", 2)
            _table(doc,
                   ["#", "排序项", "类型", "结果", "说明"],
                   [[i + 1, t.get("name") or t.get("key"), t.get("type") or "",
                     ("通过" if t.get("pass") else "不通过"), t.get("note") or ""]
                    for i, t in enumerate(s["order_trace"])],
                   widths=[0.9, 4.6, 1.3, 1.6, 8.0])
        if s.get("sensitivity"):
            _heading(doc, "敏感性：统一调薪档下的成本与挽回", 2)
            _table(doc,
                   ["统一调薪档", "留人成本(万)", "期望挽回(万)", "ROI", "是否超预算"],
                   [[f"{(x.get('raise_ratio') or 0):.0%}", f"{(x.get('cost') or 0) / 10000:.1f}",
                     f"{(x.get('benefit') or 0) / 10000:.1f}",
                     (_fmt(x.get("roi")) if x.get("roi") is not None else "—"),
                     ("超" if x.get("over_cap") else "未超")] for x in s["sensitivity"]],
                   widths=[2.6, 3.0, 3.0, 2.4, 2.8])
            _para(doc, "弹性、ROI 门槛等参数见 config.yaml 的 policy 段；弹性是经验假设，不是本地实测。",
                  9, indent=False, color=(0x5B, 0x66, 0x75))
        return
    # 合规检查清单：按本次方案判定，每一条都挂法规原文，法务只看法务确认那几条
    if isinstance(content, dict) and content.get("__compliance__") is not None:
        c = content.get("__compliance__") or {}
        for line in c.get("page") or []:
            _para(doc, str(line), 10, indent=False)
        items = c.get("items") or []
        if items:
            _table(doc,
                   ["#", "事项", "判定", "要做什么", "依据"],
                   [[i + 1, it.get("name"), it.get("status_label") or it.get("status"),
                     it.get("action") or "—",
                     ((it.get("law") or {}).get("section") and
                      f"{(it.get('law') or {}).get('section')}（{(it.get('law') or {}).get('kb_id')}）") or "未收录"]
                    for i, it in enumerate(items)],
                   widths=[0.9, 3.9, 2.0, 6.6, 3.0])
        if c.get("notice"):
            _para(doc, "说明：" + str(c["notice"]), 9, indent=False, color=(0x5B, 0x66, 0x75))
        return

    # 同行对标：同城上市公司年报口径，明确写清"不是同规模、也不同口径"
    if isinstance(content, dict) and content.get("__competitor__") is not None:
        k = content.get("__competitor__") or {}
        if not k.get("available"):
            _para(doc, f"未生成对标：{k.get('reason') or '缺少城市或在岗人数'}")
            return
        for line in k.get("lines") or []:
            _para(doc, str(line), 10, indent=False)
        comps = k.get("companies") or []
        if comps:
            _table(doc,
                   ["企业", "代码", "在岗(人)", "规模比", "人均年薪(万)", "与我方差(万)", "年报"],
                   [[c.get("name"), c.get("stock_code") or "—", c.get("employees"),
                     f"{c.get('scale_ratio')}×" if c.get("scale_ratio") else "—",
                     _fmt(c.get("avg_pay_wan")), _fmt(c.get("gap_wan")), c.get("year") or "—"]
                    for c in comps],
                   widths=[3.0, 2.1, 1.8, 1.6, 2.2, 2.0, 1.4])
        _para(doc, "来源：" + str(k.get("source") or "上市公司年报"), 9, indent=False,
              color=(0x5B, 0x66, 0x75))
        return

    if isinstance(content, dict) and content.get("__roster__") is not None:
        r = content.get("__roster__") or {}
        rows = r.get("rows") or []
        groups = r.get("groups") or []

        if groups:
            # 族级一行：13 个名额逐行铺开在 Word 里只是重复 13 次，看不出"覆盖 13 人"这个结论
            _table(doc,
                   ["岗位族", "名额编号", "覆盖/在岗", "风险", "建议动作", "人均 调薪/培训(万)", "合计 调薪+培训(万)"],
                   [[g.get("job_family"), f"{g.get('idx_from')} … {g.get('idx_to')}",
                     f"{g.get('covered')} / {g.get('headcount') or '—'}", g.get("risk_level") or "—",
                     g.get("action") or "—",
                     f"{_fmt(g.get('per_capita_raise'))} / {_fmt(g.get('per_capita_train'))}",
                     _fmt(g.get("subtotal"))]
                    for g in groups],
                   widths=[2.4, 2.9, 1.7, 1.3, 4.0, 2.4, 1.8])
            if groups and groups[0].get("tenure_hint"):
                _para(doc, f"在职区间：{groups[0]['tenure_hint']}（族级推断，非个人事实）",
                      9, indent=False, color=(0x5B, 0x66, 0x75))
            if rows:
                # 编号清单不重复动作与金额，留成 HR 可直接填的列
                _para(doc, "名额编号清单（填工号用，系统不点名）", 10, True, indent=False)
                _table(doc,
                       ["编号", "岗位族", "工号（HR 填）", "姓名（HR 填）", "绩效/不可替代性（HR 填）"],
                       [[x.get("idx"), x.get("job_family"), "", "", ""] for x in rows],
                       widths=[2.6, 2.6, 2.8, 2.8, 4.0])
        elif rows:
            _table(doc,
                   ["名额编号", "岗位族", "风险", "在职区间（推断）", "建议动作", "人均 调薪/培训"],
                   [[x.get("idx"), x.get("job_family"), x.get("risk_level") or "—",
                     x.get("tenure_hint") or "—", x.get("action") or "—",
                     f"{_fmt(x.get('per_capita_raise'))} / {_fmt(x.get('per_capita_train'))}"]
                    for x in rows],
                   widths=[2.6, 2.6, 1.5, 3.4, 4.0, 2.2])
        else:
            _para(doc, "本次没有可覆盖的名额：留人预算或分位不足。")
        for u in r.get("uncovered") or []:
            _para(doc, f"未覆盖：{u.get('job_family')} {u.get('headcount')} 人 —— {u.get('reason')}")
        for key in ("basis", "how_to_use", "limits"):
            if r.get(key):
                _para(doc, str(r[key]), 9, indent=False, color=(0x5B, 0x66, 0x75))
        return
    if isinstance(content, dict) and content.get("__memo__") is not None:
        m = content.get("__memo__") or {}
        if not m.get("sections"):
            _para(doc, "（本次未生成备忘录：方案未跑完或调用方未传 memo 块）")
            return
        if m.get("title"):
            _para(doc, m["title"], 14, True, indent=False, space_after=4)
        if m.get("audience"):
            _para(doc, m["audience"], 9.5, indent=False, color=(0x5B, 0x66, 0x75))
        for s in m.get("sections") or []:
            _heading(doc, str(s.get("h") or ""), 2)
            _para(doc, s.get("p") or "")
        if m.get("note"):
            _para(doc, m["note"], 9, indent=False, color=(0x5B, 0x66, 0x75))
        return
    if isinstance(content, list) and content and all(isinstance(x, dict) for x in content):
        keys = [k for k in content[0].keys() if k not in ("risk_score", "basis", "item_index")]
        headers = [LABELS.get(k, k) for k in keys]
        rows = [[_fmt(x.get(k)) for k in keys] for x in content[:30]]
        _table(doc, headers, rows)
        return
    if isinstance(content, list):
        for line in content:
            _para(doc, line)
        return
    if isinstance(content, dict):
        rows = [[LABELS.get(k, k), _fmt(v)] for k, v in content.items()
                if k not in ("default_split", "unresolved")]
        _table(doc, ["项目", "内容"], rows, widths=[5.5, 10.5])
        return
    _para(doc, content)


def render_document(document: dict, out_path: str | Path) -> Path:
    doc = Document()

    # 全局默认字体：不改这一处，插入的表格和新增段落会回到 Calibri
    style = doc.styles["Normal"]
    style.font.name = BODY_FONT
    style.font.size = Pt(BODY_SIZE)
    style.element.rPr.rFonts.set(qn("w:eastAsia"), BODY_FONT)
    style.paragraph_format.line_spacing = LINE_SPACING

    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21), Cm(29.7)
    for attr in ("top_margin", "bottom_margin", "left_margin", "right_margin"):
        setattr(sec, attr, Cm(2.5))
    _footer_page_number(sec)
    _set_compat(doc)

    meta = document.get("meta") or {}

    # ---- 封面 ----
    for _ in range(3):
        _para(doc, "", indent=False)
    _para(doc, document.get("title", "用人决策建议书"), 26, True, HEAD_FONT,
          indent=False, align=WD_ALIGN_PARAGRAPH.CENTER, color=(0x1F, 0x4E, 0x79))
    _para(doc, "职途智策 · 多源招聘数据融合与用人决策 Agent", 12,
          indent=False, align=WD_ALIGN_PARAGRAPH.CENTER, color=(0x5B, 0x66, 0x75))
    _para(doc, "", indent=False)
    city = meta.get("city") or "—"
    emp = meta.get("employees")
    _para(doc, f"{city}　{('现有 ' + str(emp) + ' 人') if emp else ''}", 14,
          indent=False, align=WD_ALIGN_PARAGRAPH.CENTER)

    for _ in range(4):
        _para(doc, "", indent=False)
    info = [
        ["适用城市", city],
        ["企业规模", f"{emp} 人" if emp else "未提供"],
        ["金额单位", "人民币元（替换成本为估算值，非净收益）"],
        ["生成时间", datetime.now().strftime("%Y-%m-%d %H:%M")],
        ["数据说明", "市场数据来自公开招聘岗位卡片；风险分档仅作排序，不代表概率"],
    ]
    _table(doc, ["项目", "内容"], info, widths=[3.4, 12.6])
    _para(doc, meta.get("unit_note", ""), 9, indent=False,
          align=WD_ALIGN_PARAGRAPH.CENTER, color=(0x5B, 0x66, 0x75))

    doc.add_page_break()

    # ---- 目录 ----
    # 这一行不能用 Heading 样式，否则目录里会把自己列进去
    _para(doc, "目　录", 20, True, HEAD_FONT, indent=False,
          align=WD_ALIGN_PARAGRAPH.CENTER, color=(0x1F, 0x4E, 0x79), space_after=12)
    _toc(doc)
    doc.add_page_break()

    # ---- 正文六节 ----
    for s in document.get("sections") or []:
        _heading(doc, f"{s.get('no', '')}　{s.get('name', '')}", 1)
        _content_to_block(doc, s.get("content"))

    # ---- 依据附录 ----
    appendix = document.get("appendix") or {}
    if appendix:
        # 接口传的 name 是"依据附录"，直接加前缀会变成"附录　依据附录"
        name = (appendix.get("name") or "依据链").replace("附录", "").strip() or "依据链"
        _heading(doc, f"附录　{name}", 1)
        ev = appendix.get("content") or []
        if ev:
            _table(doc, ["结论", "来源类型", "定位"],
                   [[e.get("claim"), e.get("source_type"), e.get("loc")] for e in ev],
                   widths=[6.0, 3.0, 7.0])
        else:
            _para(doc, "本次方案没有可引用的依据，结论应视为占位，不可直接执行。")

    # ---- 风险与假设 ----
    risks = document.get("risks") or {}
    if risks:
        _heading(doc, "附　风险与假设", 1)
        exp = risks.get("exposure") or {}
        if exp:
            # 企业实测才给人数与比例；行业基线只给分档（计划书红线）
            if exp.get("percent_display") is False:
                fams = "、".join(f"{x.get('job_family')} {x.get('risk_level')}"
                                 for x in (exp.get("by_family") or []))
                _para(doc, "风险分档", 12, True, indent=False, space_after=2)
                _para(doc, f"· {fams or '未测算'}")
                _para(doc, exp.get("notice") or "未获企业实际离职数据，风险只给分档与排序，不给比例。",
                      9, indent=False, color=(0x5B, 0x66, 0x75))
            else:
                _para(doc, "风险敞口", 12, True, indent=False, space_after=2)
                _para(doc, f"· 全年预计流失 {exp.get('expected_leavers_total')} 人，"
                           f"企业口径 {float(exp.get('annual_rate') or 0):.1%}，"
                           f"IBM 基准 {float(exp.get('ibm_base_rate') or 0):.2%}，b={exp.get('b')}")
                _para(doc, exp.get("note") or "流失人数是期望值，不是预测。",
                      9, indent=False, color=(0x5B, 0x66, 0x75))
        for key in ("assumptions", "gaps", "not_applicable"):
            if risks.get(key):
                _para(doc, LABELS.get(key, key), 12, True, indent=False, space_after=2)
                for item in risks[key]:
                    _para(doc, f"· {item}", 11)
        if risks.get("disclaimer"):
            _para(doc, risks["disclaimer"], 9, indent=False, color=(0x5B, 0x66, 0x75))

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out))
    # 有 Word 的环境顺手把目录页码算实；没有就留给 Word 打开时自更新
    word_update_fields(out)
    return out
