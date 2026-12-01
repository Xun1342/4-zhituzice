"""生成 R1-7 企业信息采集模板 + R1-9 十份场景文档（tests/scenarios/）。

排版遵循 word skill：A4 / 2.5cm 边距；Title 黑体 18、H1 黑体 16、H2 黑体 14；
正文宋体 12、1.5 倍行距、首行缩进 2 字符；表格 10.5pt、表头浅灰 D9D9D9、
行不跨页（cantSplit）、表头跨页重复（tblHeader）。
模板占位统一用 ××，不编造具体数值。
"""
from __future__ import annotations

import sys
from pathlib import Path

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.agent.scenarios import SCENARIOS  # noqa: E402

PROC = ROOT / "data" / "processed" / "r1_probe"
OUT_TEMPLATE = PROC / "R1-7_企业信息采集模板.docx"
OUT_SCEN = ROOT / "tests" / "scenarios"
OUT_LIST = OUT_SCEN / "场景清单.md"

HEI, SONG, KAI = "黑体", "宋体", "楷体"
BLACK = RGBColor(0, 0, 0)


def _font(run, cn: str, size: float, bold: bool = False) -> None:
    run.font.name = "Times New Roman"
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = BLACK
    rpr = run._element.get_or_add_rPr()
    rf = rpr.find(qn("w:rFonts"))
    if rf is None:
        rf = OxmlElement("w:rFonts")
        rpr.append(rf)
    rf.set(qn("w:eastAsia"), cn)


def _page(doc: Document) -> None:
    s = doc.sections[0]
    s.page_width, s.page_height = Cm(21), Cm(29.7)
    s.top_margin = s.bottom_margin = s.left_margin = s.right_margin = Cm(2.5)


def _para(doc, text, cn=SONG, size=12, bold=False, align=None, indent=True,
          before=0, after=0, line=1.5, keep=False):
    p = doc.add_paragraph()
    pf = p.paragraph_format
    pf.space_before = Pt(before)
    pf.space_after = Pt(after)
    pf.line_spacing = line
    pf.first_line_indent = Pt(size * 2) if indent else Pt(0)
    pf.keep_with_next = keep
    if align is not None:
        p.alignment = align
    _font(p.add_run(text), cn, size, bold)
    return p


def _title(doc, text, size=18, cn=HEI, after=18):
    _para(doc, text, cn=cn, size=size, bold=True, align=WD_ALIGN_PARAGRAPH.CENTER,
          indent=False, after=after)


def _h1(doc, text, size=16):
    _para(doc, text, cn=HEI, size=size, bold=True, indent=False,
          before=14, after=6, keep=True)


def _h2(doc, text):
    _para(doc, text, cn=HEI, size=14, bold=True, indent=False, before=11, after=5, keep=True)


def _shade(cell, color):
    tcPr = cell._tc.get_or_add_tcPr()
    sh = OxmlElement("w:shd")
    sh.set(qn("w:val"), "clear")
    sh.set(qn("w:color"), "auto")
    sh.set(qn("w:fill"), color)
    tcPr.append(sh)


def _row_props(row, header):
    trPr = row._tr.get_or_add_trPr()
    trPr.append(OxmlElement("w:cantSplit"))
    if header:
        trPr.append(OxmlElement("w:tblHeader"))


def _table(doc, header, rows, widths, aligns=None):
    t = doc.add_table(rows=1, cols=len(header))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    t.autofit = False
    hdr = t.rows[0]
    _row_props(hdr, True)
    for i, text in enumerate(header):
        c = hdr.cells[i]
        c.width = Cm(widths[i])
        _shade(c, "D9D9D9")
        p = c.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.first_line_indent = Pt(0)
        p.paragraph_format.line_spacing = 1.0
        p.paragraph_format.space_before = Pt(2)
        p.paragraph_format.space_after = Pt(2)
        _font(p.add_run(text), HEI, 10.5, True)
    for r in rows:
        tr = t.add_row()
        _row_props(tr, False)
        for i, text in enumerate(r):
            c = tr.cells[i]
            c.width = Cm(widths[i])
            p = c.paragraphs[0]
            centered = (aligns is None) or (aligns[i] == "c")
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER if centered else WD_ALIGN_PARAGRAPH.LEFT
            p.paragraph_format.first_line_indent = Pt(0)
            p.paragraph_format.line_spacing = 1.0
            p.paragraph_format.space_before = Pt(2)
            p.paragraph_format.space_after = Pt(2)
            _font(p.add_run(text), SONG, 10.5)
    return t


# --------------------------------------------------------------------------
# R1-7 企业信息采集模板
# --------------------------------------------------------------------------
def build_template() -> Path:
    doc = Document()
    _page(doc)

    _title(doc, "职途智策｜企业人力信息采集模板")
    _title(doc, "适用对象：有招聘或留人需求的中小软件企业　版本 V1.0（2026-11-24）",
           size=12, cn=KAI, after=12)

    _para(doc, "本模板用于向系统提供一次用人决策所需的公司侧信息，只需填写公司层面的汇总数据。"
               "全表分三屏：第一屏五项为决定性信息，缺任意一项，系统无法给出可执行方案，"
               "只能退回通用口径或向填写人追问；第二屏四项只影响测算精度，缺失时按保守假设处理；"
               "第三屏为可选补充，缺失不影响主线。")
    _para(doc, "不确定的项请留空，不要估填。留空的项系统会用公开市场数据补齐，并在结论中标注为推算值；"
               "估填的项则会以假当真进入测算，风险更大。")

    _h1(doc, "一、第一屏：决定性信息（必填）")
    _para(doc, "以下五项缺任意一项，方案不可执行。")
    _table(doc, ["字段", "填写示例", "为什么需要它", "缺失的后果"],
           [["员工总数", "×× 人（截至 ×× 年 ×× 月）",
             "编制、预算分摊与离职率的分母；决定人均成本口径",
             "系统追问一次；仍缺则只能按全国口径测算，误差可达数倍"],
            ["所在城市", "福州",
             "决定调用哪一套区域薪酬锚点；同为后端岗，福州与深圳的 P50 相差约一倍",
             "追问；仍缺则退回省级或全国口径，报价建议失去本地意义"],
            ["招聘岗位与人数", "后端开发 3 人（L2，2026 年四季度到岗）",
             "决定岗位族归属、级别与市场比价对象，是招聘方案的输入",
             "追问；仍缺则无法生成岗位组合方案，只能给市场行情参考"],
            ["本季度可用预算", "×× 万元（含招聘、调薪、留人）",
             "决定招聘与留人之间的资源分配上限，是可行性的硬约束",
             "追问；仍缺则只能给出纯市场价方案，无法判断企业是否执行得起"],
            ["现有岗位薪酬带宽", "15–22 万元/年",
             "与新员工报价对照，判断是否出现新老倒挂，是留人风险的主要依据",
             "追问；仍缺则无法预警倒挂，留人建议只能泛泛而谈"]],
           widths=[2.6, 4.0, 5.0, 4.4], aligns=["c", "l", "l", "l"])
    _para(doc, "五项齐全时，系统直接进入推演；缺项时最多追问 3 问、2 轮，已读到的字段不会重复询问。")

    _h1(doc, "二、第二屏：修正性信息（建议填）")
    _table(doc, ["字段", "填写示例", "对结论的影响"],
           [["近 12 个月离职人数", "×× 人", "校准离职率，决定留人预算的紧迫程度"],
            ["平均在职时长", "×× 年 ×× 个月", "判断团队稳定性，影响留人与招聘的优先级排序"],
            ["社保与福利成本占比", "××%（占人力总成本）", "影响人均全成本口径，进而影响预算分配"],
            ["当前平均招聘周期", "×× 天（从发布到到岗）", "影响到岗时间测算与业务排期"]],
           widths=[4.2, 4.4, 7.4], aligns=["c", "l", "l"])
    _para(doc, "这四项缺失不影响方案成立，系统按行业中位数假设并在结论里标注，填写后可显著提高测算精度。")

    _h1(doc, "三、第三屏：补充信息（可选）")
    _table(doc, ["字段", "填写示例", "用途"],
           [["主营业务线", "××（如政务信息化、电商 SaaS、游戏研发）",
             "判断岗位技能侧重点，影响技能需求匹配"],
            ["当前用工痛点", "××（如核心开发连续离职、offer 被拒率高）",
             "让建议贴合实际处境，而不是通用模板"]],
           widths=[4.2, 6.6, 5.2], aligns=["c", "l", "l"])

    _h1(doc, "四、填写须知")
    _para(doc, "一、只填公司层面的汇总信息。不需要、也不应提供任何员工个人资料，"
               "包括姓名、身份证号、手机号、家庭住址、薪酬明细。", indent=True)
    _para(doc, "二、金额统一用「万元」，时间统一到「本季度」，人数统一为自然人数。"
               "同一指标不要混用月薪与年薪。", indent=True)
    _para(doc, "三、不确定的项留空即可。留空是合规且被系统支持的状态，估填会污染测算结果。", indent=True)
    _para(doc, "四、本模板可重复提交，以最后一次提交为准；历史版本仅用于追溯，不参与当次测算。", indent=True)
    _para(doc, "五、文档保存为 .docx 后上传。系统只解析正文与表格，不读取批注、修订记录与文档属性。",
          indent=True)

    PROC.mkdir(parents=True, exist_ok=True)
    doc.save(str(OUT_TEMPLATE))
    return OUT_TEMPLATE


# --------------------------------------------------------------------------
# R1-9 十份场景文档
# --------------------------------------------------------------------------
MODE_TEXT = {
    "within_budget": "预算内可给出可执行方案",
    "over_budget": "触发超预算预警，给出降配或分期方案",
    "degraded": "关键字段缺失，追问后给降级方案并标注假设",
    "refuse": "超出数据覆盖范围，明确拒答并说明边界",
}


def _num(v: float) -> str:
    return f"{v/10000:.0f}" if v >= 10000 else f"{v}"


def build_scenario(s: dict) -> Path:
    c = s["context"]
    doc = Document()
    _page(doc)

    _title(doc, f"{c['city']}某软件企业人力需求说明")
    _title(doc, f"场景编号 {s['id']}　{s['name']}", size=12, cn=KAI, after=12)

    _h1(doc, "一、公司基本情况")
    emp = c["employees"]
    _para(doc, f"公司现有员工 {emp} 人，其中研发人员约 {int(emp*0.5)} 人，"
               f"销售与市场人员约 {int(emp*0.2)} 人，职能与支持人员约 {int(emp*0.15)} 人。"
               f"公司注册地与主要办公地为{c['city']}。")
    hbf = c.get("headcount_by_family") or {}
    if hbf:
        parts = "、".join(f"{k} {v} 人" for k, v in hbf.items())
        _para(doc, f"研发条线按岗位族分布为：{parts}。")

    _h1(doc, "二、本季度招聘计划")
    parts = [f"{p['job_family']} {p['headcount']} 人（{p['level']}）" for p in c["positions"]]
    _para(doc, f"本季度计划招聘" + "、".join(parts) + f"，工作地点在{c['city']}，要求到岗后即可参与项目交付。")
    _para(doc, "上述岗位均为新增编制，不含替补离职人员，招聘需求已由业务部门确认。")

    _h1(doc, "三、人力预算")
    if c.get("budget"):
        _para(doc, f"本季度可用于人力相关支出（含招聘、调薪与留人）的预算总额为 "
                   f"{_num(c['budget'])} 万元，超出部分需另行申请，本季度内不予追加。")
    else:
        _para(doc, "本季度人力预算尚在审批流程中，暂未下达，具体额度待财务确认后补充。")
        _para(doc, "在预算未定的情况下，招聘计划已先行启动，希望先了解市场行情与可能的支出区间。")

    _h1(doc, "四、薪酬与人员流动")
    if c.get("salary_band"):
        _para(doc, f"现有同岗位员工薪酬带宽为 {_num(c['salary_band']['min'])} 万至 "
                   f"{_num(c['salary_band']['max'])} 万元/年，按能力与司龄分档，"
                   f"新员工入职一般落在带宽中位附近。")
    else:
        _para(doc, "现有岗位薪酬带宽尚未系统梳理，各员工按入职时点单独议定，暂无法提供统一区间。")
    if c.get("turnover_rate"):
        fam = next(iter(hbf), "后端开发")
        cnt = max(1, int(hbf.get(fam, 20) * c["turnover_rate"]))
        _para(doc, f"近 12 个月{fam}离职 {cnt} 人，离职率约 {c['turnover_rate']*100:.0f}%，"
                   f"高于公司整体水平，是本次招聘与留人同时推进的直接原因。")
    else:
        _para(doc, "近 12 个月离职数据尚未完成统计，人力资源部门正在核对口径。")

    _h1(doc, "五、当前用工问题")
    _para(doc, "团队稳定性一般，核心岗位招聘周期偏长；部分岗位的外部报价已接近或超过在岗同级别员工薪酬，"
               "存在新老倒挂风险。公司希望在不显著突破预算的前提下，同时解决补人与留人两件事。")

    OUT_SCEN.mkdir(parents=True, exist_ok=True)
    path = OUT_SCEN / f"{s['id']}.docx"
    doc.save(str(path))
    return path


def build_list() -> Path:
    lines = [
        "# R1-9 场景文档清单",
        "",
        "十份模拟企业上传文档，用于验证文档解析、字段抽取与追问链路。每份文档只含公司层面信息，",
        "不含任何个人资料。文档由 `scripts/build_r1_docs.py` 依据 `src/agent/scenarios.py` 的 S1–S10 定义生成，",
        "与评测环节使用的 context 一一对应。",
        "",
        "| 编号 | 场景 | 城市 | 关键输入 | 预期行为 | 文档 |",
        "|---|---|---|---|---|---|",
    ]
    for s in SCENARIOS:
        c = s["context"]
        pos = "、".join(f"{p['job_family']}{p['headcount']}人" for p in c["positions"])
        key = f"员工{c['employees']}人；{pos}"
        if c.get("budget"):
            key += f"；预算{_num(c['budget'])}万"
        else:
            key += "；预算未下达"
        if c.get("salary_band"):
            key += f"；带宽{_num(c['salary_band']['min'])}–{_num(c['salary_band']['max'])}万"
        else:
            key += "；带宽未梳理"
        lines.append(f"| {s['id']} | {s['name']} | {c['city']} | {key} | "
                     f"{MODE_TEXT.get(s['expect']['mode'], s['expect']['mode'])} | {s['id']}.docx |")
    lines += [
        "",
        "## 设计说明",
        "",
        "- S9 刻意缺失预算与薪酬带宽，用于验证「缺字段不猜、追问后降级」的处理，而不是直接拒答。",
        "- S10 使用未收录的城市（拉萨）与岗位族（产品经理），用于验证系统在超出数据覆盖范围时明确拒答并说明边界，",
        "  而不是用邻近城市或邻近岗位族硬凑。",
        "- 其余场景覆盖预算内、超预算、多岗位族并发、低预算高缺口四类典型情形。",
        "",
        "核对方式：`python -m src.agent.scenarios` 可查看 context 原始定义；",
        "解析结果与 `data/processed/eval/eval_scenarios.csv` 的评测记录对应。",
    ]
    OUT_LIST.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return OUT_LIST


if __name__ == "__main__":
    t = build_template()
    print(f"模板 {t.name}  {t.stat().st_size} B")
    for s in SCENARIOS:
        p = build_scenario(s)
        print(f"  {p.name}  {p.stat().st_size} B")
    lst = build_list()
    print(f"清单 {lst.name}  {lst.stat().st_size} B")
