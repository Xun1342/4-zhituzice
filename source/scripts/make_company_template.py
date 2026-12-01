# -*- coding: utf-8 -*-
"""生成 R1-7 要求的企业信息模板（data/samples/企业信息模板.docx）。

模板只做一件事：让企业照着填，就能被抽取器读到。
字段与 src/agent/extract.py 的三档定义逐字一致（决定性 5 / 修正性 4 / 加分性 2），
不新增抽取器不认的字段，避免"填了但系统看不见"。
"""
from pathlib import Path

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

OUT = Path(r"C:\Users\Wu\Desktop\zhitu-zhice\data\samples\企业信息模板.docx")

FONT = "宋体"
GRAY = RGBColor(0x5B, 0x66, 0x75)


def cn(run, size=10.5, bold=False, color=None):
    run.font.name = FONT
    run.font.size = Pt(size)
    run.font.bold = bold
    if color:
        run.font.color.rgb = color
    rpr = run._element.get_or_add_rPr()
    rf = rpr.find(qn("w:rFonts"))
    if rf is None:
        rf = OxmlElement("w:rFonts")
        rpr.append(rf)
    rf.set(qn("w:eastAsia"), FONT)
    rf.set(qn("w:ascii"), FONT)


def para(doc, text, size=10.5, bold=False, color=None, after=4, indent=True):
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(after)
    p.paragraph_format.line_spacing = 1.35
    if indent:
        p.paragraph_format.first_line_indent = Pt(size * 2)
    cn(p.add_run(text), size, bold, color)
    return p


def no_split(table):
    for row in table.rows:
        trpr = row._tr.get_or_add_trPr()
        el = OxmlElement("w:cantSplit")
        trpr.append(el)


def table(doc, head, rows, widths):
    t = doc.add_table(rows=1, cols=len(head))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    for i, h in enumerate(head):
        c = t.rows[0].cells[i]
        c.text = ""
        cn(c.paragraphs[0].add_run(h), 9.5, True)
    for r in rows:
        cells = t.add_row().cells
        for i, v in enumerate(r):
            cells[i].text = ""
            cn(cells[i].paragraphs[0].add_run(v), 9.5)
    for row in t.rows:
        for i, w in enumerate(widths):
            row.cells[i].width = Cm(w)
    no_split(t)
    return t


doc = Document()
sec = doc.sections[0]
sec.page_height, sec.page_width = Cm(29.7), Cm(21.0)
for a in ("top_margin", "bottom_margin"):
    setattr(sec, a, Cm(2.5))
for a in ("left_margin", "right_margin"):
    setattr(sec, a, Cm(2.5))
st = doc.styles["Normal"]
st.font.name = FONT
st.font.size = Pt(10.5)
st.element.rPr.rFonts.set(qn("w:eastAsia"), FONT)

h = doc.add_paragraph()
h.alignment = WD_ALIGN_PARAGRAPH.CENTER
cn(h.add_run("企业用人信息填报表"), 18, True)
h.paragraph_format.space_after = Pt(2)
sub = doc.add_paragraph()
sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
cn(sub.add_run("职途智策·用人决策 Agent 的输入模板（v1，2026-11）"), 10, False, GRAY)
sub.paragraph_format.space_after = Pt(12)

para(doc, "填写说明", 12, True, indent=False, after=4)
para(doc, "这份表给企业 HR 填，填完可以直接上传到系统，也可以照着写成一份 Word 需求说明。"
          "字段按三档分组：决定性字段缺了系统不会给方案、只会给你一张待补清单；"
          "修正性字段缺了方案照出，但金额和风险会粗一些；加分性字段只是让建议更像人写的，缺了不影响主线。")
para(doc, "写作要求：数字一律用阿拉伯数字并带单位（如「118 人」「90 万元」）；"
          "岗位写成「岗位名 + 级别 + 人数」三段式（如「后端开发 L2 3 人」）；"
          "同一件事只写一处，出现两个不同数字系统会标成待确认，不会替你选。",
     after=10)

para(doc, "一、决定性字段（缺失即追问，不给方案）", 12, True, indent=False, after=4)
table(doc, ["字段", "为什么需要它", "填写示例"],
      [["员工总数", "定人均口径与留人覆盖基数；没有它，风险与留人金额都算不出",
        "公司现有员工 118 人，其中研发 76 人"],
       ["所在城市", "市场分位按城市取，城市不对报价就没有意义；只写二级市名，不带「市」字",
        "福州"],
       ["招聘岗位与人数", "决定招聘组合与成本；要写岗位名、级别、人数",
        "后端开发 L2 3 人；测试运维 L2 1 人"],
       ["本季度可用预算", "决定三套方案能不能落地；写总额并注明周期",
        "本季度可用于招聘、留人、调薪的预算共 90 万元"],
       ["现有岗位薪酬带宽", "用来检查报价是否倒挂、是否需要特批；写下限与上限",
        "后端开发 L2：月薪 12,000–18,000 元"]],
      [3.2, 7.6, 5.2])

para(doc, "二、修正性字段（缺了照出方案，但精度下降）", 12, True, indent=False, after=4)
table(doc, ["字段", "为什么需要它", "填写示例"],
      [["近 12 个月离职人数", "有它才按企业实际口径校准风险；没有就只能按行业基线给分档，"
                            "不能给比例和人数承诺", "近 12 个月离职 21 人，其中后端 9 人"],
       ["平均在职时长", "判断是结构性流失还是个别情况；影响留人动作选「保关键人」还是「改结构」",
        "平均在职 2.4 年"],
       ["社保与福利成本占比", "把总成本算全，避免只算工资漏掉用工附加成本", "社保与福利约占工资总额 22%"],
       ["当前平均招聘周期", "校准到岗时间；不写就按经验区间给，并标注是估算",
        "后端岗从发布到入职约 7 周"]],
      [3.2, 7.6, 5.2])

para(doc, "三、加分性字段（不影响主线）", 12, True, indent=False, after=4)
table(doc, ["字段", "为什么需要它", "填写示例"],
      [["主要业务方向", "让建议贴住业务，不套通用模板", "做企业级 SaaS 的人力资源模块"],
       ["用人痛点", "决定先解决招不到还是留不住", "后端招不满，来了半年又走"]],
      [3.2, 7.6, 5.2])

para(doc, "四、一页样例（虚构企业，仅示范写法）", 12, True, indent=False, after=4)
para(doc, "示例软件（福州）有限公司，现有员工 118 人，研发 76 人。本季度可用于人力（招聘、留人、调薪）"
          "的预算共 90 万元。计划招后端开发 L2 3 人。后端开发 L2 现有月薪带宽 12,000–18,000 元。"
          "近 12 个月离职 21 人，其中后端 9 人、测试运维 5 人。平均在职 2.4 年。社保与福利约占工资总额 22%。"
          "后端岗从发布到入职约 7 周。公司主要做企业级 SaaS 的人力资源模块，用人痛点是后端招不满、来了半年又走。",
     after=10)

para(doc, "五、系统会怎么用这份表", 12, True, indent=False, after=4)
para(doc, "1 先按规则抽数字型字段（人数、预算、薪酬区间、离职人数），抽不到的语义字段才交给大模型，"
          "并要求它给出段号定位。")
para(doc, "2 抽完做冲突检测：同一字段两个值、分部门人数相加与总数不符、年度预算与季度额度矛盾，"
          "一律标为待确认，不替你取舍。")
para(doc, "3 决定性字段缺失时只出待补清单，不出方案；修正性缺失用同城同规模中位数替代并标注；"
          "风险缺企业离职数据时只给高/中/低分档，不给比例。")
p = doc.add_paragraph()
p.paragraph_format.space_before = Pt(10)
cn(p.add_run("本模板为项目自造，仅用于演示与测试，不含任何真实企业数据。"), 9, False, GRAY)

OUT.parent.mkdir(parents=True, exist_ok=True)
doc.save(str(OUT))
print("saved", OUT, OUT.stat().st_size, "bytes")
