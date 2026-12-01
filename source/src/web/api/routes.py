"""七个接口。接口层只做参数校验、调用与包装，业务逻辑一律不放这里。

约定（写进 docs/api.md，前后端都按这份文档对接）：
- HTTP 状态码一律 200，业务结果只看响应体 code，0 成功
- 响应体固定三键：code / data / msg
- 任何工具失败都转成错误码，不返回堆栈
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import time
import uuid
from functools import lru_cache
from pathlib import Path

from flask import Blueprint, request, send_file

from src.agent import advisor, llm, orchestrator, tools
from src.agent.extract import extract, extract_multi, intake
from src.common import calibration, db
from src.common.config import cfg, data_path
from src.common.log import get_logger
from src.web.export_docx import render_document
from src.common.errors import (
    E_EXTRACT_FAILED,
    E_FORMAT_UNSUPPORTED,
    E_PARAM_MISSING,
    E_SAMPLE_INSUFFICIENT,
)
from src.common.response import api_err, api_ok, unwrap_tool

bp = Blueprint("api", __name__, url_prefix="/api")
LOG = get_logger("api")

UPLOAD_DIR = data_path("raw", "uploads")
EXPORT_DIR = data_path("processed", "exports")
FILE_ID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def _sweep_old_files(days: int | None = None) -> int:
    """删掉超过保留期的上传件与导出件。

    这两类文件一次一版、只增不减，公网长期跑必然把 4G 的盘吃满；
    默认留 7 天（config.yaml 可用 file_retention_days 覆盖），够用户回头再下。
    """
    days = int(cfg("file_retention_days", 7)) if days is None else days
    cutoff = time.time() - days * 86400
    removed = 0
    for d in (UPLOAD_DIR, EXPORT_DIR):
        if not d.exists():
            continue
        for f in d.iterdir():
            try:
                if f.is_file() and f.stat().st_mtime < cutoff:
                    f.unlink()
                    removed += 1
            except OSError:
                continue
    return removed


_SWEEPED = False


@bp.before_app_request
def _sweep_once():
    """每个进程首次请求时扫一遍（gunicorn 多 worker 各扫一次，幂等）。"""
    global _SWEEPED
    if _SWEEPED:
        return
    _SWEEPED = True
    try:
        n = _sweep_old_files()
        if n:
            LOG.info("cleaned %d expired upload/export files", n)
    except Exception:
        LOG.exception("housekeeping failed")


@bp.before_app_request
def _flow_budget():
    """给每个浏览器一份模型调用预算，避免"先来的人用完、后来的人全降级"。

    键取 IP + User-Agent 的短哈希：同一台机器上的两个人用不同浏览器也能分开，
    同一人的上传、推演、建议则落在同一份预算里。计数只用于限流，不涉及身份。
    """
    if request.path.startswith("/api/"):
        seed = f"{request.remote_addr}|{request.headers.get('User-Agent', '')}"
        llm.set_session(hashlib.sha1(seed.encode("utf-8")).hexdigest()[:12])



def _body() -> dict:
    return request.get_json(silent=True) or {}


def _need(*keys) -> str | None:
    body = _body()
    missing = [k for k in keys if body.get(k) in (None, "", [])]
    return f"缺少参数：{'、'.join(missing)}" if missing else None


def _file_of(file_id: str) -> Path | None:
    """只允许 uuid 形式的 file_id，防止路径穿越。"""
    if not file_id or not FILE_ID_RE.match(str(file_id)):
        return None
    hits = list(UPLOAD_DIR.glob(f"{file_id}.*"))
    return hits[0] if hits else None


# ---- 1 上传 --------------------------------------------------------------
@bp.post("/upload")
def upload():
    if "file" not in request.files:
        return api_err(E_PARAM_MISSING, "缺少文件字段 file")
    f = request.files["file"]
    if not f.filename:
        return api_err(E_PARAM_MISSING, "文件名为空")
    ext = Path(f.filename).suffix.lower()
    if ext not in [e.lower() for e in cfg("upload_allowed_ext", [".docx"])]:
        return api_err(E_FORMAT_UNSUPPORTED, f"只接受 {cfg('upload_allowed_ext')}，收到 {ext}")

    max_mb = float(cfg("upload_max_mb", 20))
    size = 0
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    file_id = str(uuid.uuid4())
    target = UPLOAD_DIR / f"{file_id}{ext}"
    f.save(target)
    size = target.stat().st_size
    if size > max_mb * 1024 * 1024:
        target.unlink(missing_ok=True)
        return api_err(E_FORMAT_UNSUPPORTED, f"文件超过 {max_mb:.0f}MB 上限")

    return api_ok({"file_id": file_id, "filename": f.filename, "size_bytes": size,
                   "next": "/api/extract"}, "上传成功")


# ---- 2 抽取 --------------------------------------------------------------
@bp.post("/extract")
def do_extract():
    body = _body()
    file_id = body.get("file_id")
    if not file_id:
        return api_err(E_PARAM_MISSING, "缺少参数：file_id")
    path = _file_of(file_id)
    if path is None:
        return api_err(E_PARAM_MISSING, "file_id 无效或文件已过期，请重新上传")

    res = extract(path)
    ok, data, code = unwrap_tool(res)
    if not ok:
        return api_err(code or E_EXTRACT_FAILED, (res.get("error") or {}).get("message"))
    data["file_id"] = file_id
    # 岗位族清单由后端下发，前端不自己写死，避免漏族导致追问选项与工具口径不一致
    data["job_families"] = sorted(set(tools.FAMILY_ALIAS.values()))
    data["ocr_min_confidence"] = cfg("ocr_min_confidence")
    return api_ok(data, "抽取完成")


# ---- 2b 多文档合并抽取 ---------------------------------------------------
@bp.post("/extract_multi")
def do_extract_multi():
    body = _body()
    ids = body.get("file_ids")
    if not isinstance(ids, list) or not ids:
        return api_err(E_PARAM_MISSING, "缺少参数：file_ids（数组）")
    paths = []
    for fid in ids:
        p = _file_of(str(fid))
        if p is None:
            return api_err(E_PARAM_MISSING, f"file_id 无效或已过期：{fid}")
        paths.append(p)

    res = extract_multi(paths)
    ok, data, code = unwrap_tool(res)
    if not ok:
        return api_err(code or E_EXTRACT_FAILED, (res.get("error") or {}).get("message"))
    data["file_ids"] = ids
    data["job_families"] = sorted(set(tools.FAMILY_ALIAS.values()))
    return api_ok(data, "多文档合并完成")


# ---- 2c 对话式录入 ------------------------------------------------------
@bp.post("/intake")
def do_intake():
    body = _body()
    res = intake(body.get("text") or "")
    ok, data, code = unwrap_tool(res)
    if not ok:
        return api_err(code or E_PARAM_MISSING, (res.get("error") or {}).get("message"))
    data["job_families"] = sorted(set(tools.FAMILY_ALIAS.values()))
    return api_ok(data, "已解析为上下文草稿")


# ---- 2d offer 带宽校验 ------------------------------------------------
@bp.post("/offer_check")
def offer_check():
    """Pave 的核心动作：报价一旦落地，必须当场校验带宽并给出审批路径。

    入参：job_family / city / level / offer_year（元/年），可选 band{min,max}（企业自报带宽）
    """
    body = _body()
    fam = str(body.get("job_family") or "").strip()
    city = str(body.get("city") or "").strip()
    lv = body.get("level")
    try:
        offer = float(body.get("offer_year") or 0)
    except (TypeError, ValueError):
        offer = 0
    if not fam or not city or offer <= 0:
        return api_err(E_PARAM_MISSING, "需要 job_family / city / offer_year（元/年）")

    ok, q, code = unwrap_tool(tools.salary_percentile(fam, city, lv))
    if not ok:
        return api_err(code or E_SAMPLE_INSUFFICIENT, (q or {}).get("message") if isinstance(q, dict) else None)

    p25, p50, p75 = q.get("p25"), q.get("p50"), q.get("p75")
    w = offer / 10000.0
    band = body.get("band") if isinstance(body.get("band"), dict) else None
    band_low = float(band.get("min") or 0) / 10000.0 if band and band.get("min") else None
    band_high = float(band.get("max") or 0) / 10000.0 if band and band.get("max") else None

    if p50:
        if w < (p25 or p50):
            grade, verdict = "red", "低于 P25"
            advice = (f"低于该城该族 P25（{p25} 万），大概率招不到或招进来就是跳板；"
                      f"建议至少提到 P50（{p50} 万），否则需写明稀缺性以外的理由")
            approval = "二级审批：HR 负责人 + 业务负责人（低于下限属例外报价）"
        elif w < p50:
            grade, verdict = "amber", "P25–P50 之间"
            advice = f"可以招，但要接受候选人质量下滑；距 P50 还差 {round(p50 - w, 1)} 万"
            approval = "一级审批：HR 负责人确认即可"
        elif w <= (p75 or p50):
            grade, verdict = "green", "在 P50–P75 内，可标准审批"
            advice = "落在正常带宽内，按标准流程发 offer"
            approval = "无需特批：走标准 offer 审批"
        else:
            grade, verdict = "amber", "高出 P75（带宽外）"
            advice = (f"高出 P75（{p75} 万）{round(w - (p75 or w), 1)} 万，需说明为什么这个候选人值这个价；"
                      "同岗内部公平性风险要一并评估")
            approval = "二级审批：HR 负责人 + 业务负责人 + 分管领导（带宽外报价）"
    else:
        grade, verdict = "gray", "无可用分位"
        advice = "该城该族无可用基准，只能按企业自报带宽判断，结论不可对外承诺"
        approval = "按企业自身审批制度执行"

    band_note = None
    if band_low and band_high:
        if w < band_low:
            band_note = f"低于企业自报带宽下限 {band_low} 万"
        elif w > band_high:
            band_note = f"超出企业自报带宽上限 {band_high} 万"
        else:
            band_note = f"落在企业自报带宽 {band_low}~{band_high} 万内"

    return api_ok({
        "job_family": fam, "city": city, "level": lv or f"L{q.get('fallback_level') or 1}",
        "offer_year": offer, "offer_wan": round(w, 2),
        "p25": p25, "p50": p50, "p75": p75,
        "gap_to_p50": round(w - p50, 2) if p50 else None,
        "grade": grade, "verdict": verdict, "advice": advice,
        "approval": approval,
        "band_note": band_note,
        "basis": {
            "sample_size": q.get("sample_size"), "n_eff": q.get("n_eff"),
            "fallback_level": q.get("fallback_level"), "basis": q.get("basis"),
            "method": q.get("method"), "note": q.get("note"),
            "unit": "万元/年",
        },
        "next": "报价确定后，用 /api/plan 的 script 块写 JD 与谈薪话术",
    }, "校验完成")


# ---- 3 补全 --------------------------------------------------------------
@bp.post("/complete")
def complete():
    body = _body()
    fields = body.get("fields")
    answers = body.get("answers") or {}
    if fields is None:
        return api_err(E_PARAM_MISSING, "缺少参数：fields（应传上一轮 /api/extract 返回的 fields）")
    if not isinstance(answers, dict):
        return api_err(E_PARAM_MISSING, "answers 必须是键值对象")
    rounds_left = int(body.get("rounds_left", cfg("max_question_rounds", 2)))

    merged = {k: (v.get("value") if isinstance(v, dict) else v) for k, v in (fields or {}).items()}
    for k, v in answers.items():
        if v in (None, ""):
            continue
        merged[k] = v

    decisive = ["employees", "city", "positions", "budget", "salary_band"]
    still_missing = [k for k in decisive if merged.get(k) in (None, "", [])]

    return api_ok({
        "merged": merged,
        "still_missing": still_missing,
        "rounds_left": max(0, rounds_left - 1),
        "can_plan": len([m for m in still_missing if m in ("city", "positions")]) == 0,
        "note": "已从文档读到的字段不会再问；缺 city 或 positions 无法出方案，其余缺失只降级不阻断。"
                if still_missing else "决定性字段齐全，可进入推演",
    }, "补全完成")


# ---- 4 推演 --------------------------------------------------------------
@bp.post("/plan")
def plan():
    body = _body()
    context = body.get("context")
    if not isinstance(context, dict) or not context:
        return api_err(E_PARAM_MISSING, "缺少参数：context")
    switches = body.get("switches")
    if switches is not None and not isinstance(switches, dict):
        return api_err(E_PARAM_MISSING, "switches 必须是对象，如 {\"market\": false}")

    res = orchestrator.run(context, switches)
    ok, data, code = unwrap_tool(res)
    if not ok:
        return api_err(code or E_PARAM_MISSING, (res.get("error") or {}).get("message"))
    data["quality"] = _quality(data)
    data["decision"] = _decision(data)
    return api_ok(data, "推演完成")


def _wan(yuan) -> str:
    """万元口径。金额一律按万元展示，避免千分位与"元/万"混读。"""
    try:
        return f"{float(yuan) / 10000:.1f} 万"
    except (TypeError, ValueError):
        return "—"


def _decision(plan_data: dict) -> dict:
    """把推演结论归拢成 A/B/C 评级。

    原则：这里不重新算任何数，只引用 blocks 里已有的结论和它们的出处。
    评级是"把账摊开之后的收口"，不是第二次计算——否则两个地方各算一次，早晚对不上。
    四条判据全部通过为 A；预算不过直接 C；其余为 B。
    """
    b = plan_data.get("blocks") or {}
    bd = b.get("budget") or {}
    sa = b.get("salary_advice") or []
    ev = b.get("evidence") or []
    deg = plan_data.get("degraded") or []
    min_ev = int(cfg("decision.min_evidence", 3))

    compliant = bd.get("compliant")
    if compliant is True:
        item_budget = {"name": "预算合规", "pass": True,
                       "detail": f"总成本 {_wan(bd.get('total'))}，预算 {_wan(bd.get('budget'))}，"
                                 f"结余 {_wan(bd.get('margin'))}"}
    elif compliant is False:
        item_budget = {"name": "预算合规", "pass": False,
                       "detail": f"超出预算 {_wan(abs(float(bd.get('margin') or 0)))}，需按取舍顺序调整"}
    else:
        item_budget = {"name": "预算合规", "pass": False,
                       "detail": "未提供预算，是否超支无法判定"}

    measured = [a for a in sa if a.get("offer_range") and not a.get("warning")]
    price_note = f"{len(measured)}/{len(sa)} 个岗位族按实测分位报价"
    if len(measured) < len(sa):
        price_note += "，其余为职级折算或带宽兜底价"
    item_price = {"name": "报价有实测依据", "pass": bool(measured) and len(measured) == len(sa),
                  "detail": price_note}
    item_ev = {"name": "依据链充足", "pass": len(ev) >= min_ev,
               "detail": f"{len(ev)} 条依据（门槛 {min_ev} 条）"}
    item_deg = {"name": "无降级项", "pass": not deg,
                "detail": "无降级" if not deg else f"{len(deg)} 项：{'；'.join(deg[:2])}"}

    items = [item_budget, item_price, item_ev, item_deg]
    if not item_budget["pass"]:
        grade, label = "C", "不建议按此价签"
    elif all(i["pass"] for i in items):
        grade, label = "A", "可执行，依据齐"
    else:
        grade, label = "B", "可执行，有条件"

    risks = [d for d in deg[:2]] + [a.get("warning") for a in sa if a.get("warning")][:2]
    return {
        "grade": grade, "label": label,
        "items": items,
        "pass_count": sum(1 for i in items if i["pass"]),
        "total": len(items),
        "risks": [r for r in risks if r][:3],
        "rule": "四条判据全过 A；预算超支或未判定直接 C；其余 B。判据只引用已有结论，不重复计算。",
    }


def _quality(plan_data: dict) -> dict:
    """自检口径，前端右上角直接显示，避免"看着像完成其实缺依据"。"""
    blocks = plan_data.get("blocks") or {}
    ev = blocks.get("evidence") or []
    steps = plan_data.get("steps_used") or 0
    return {
        "steps_used": steps,
        "max_steps": int(cfg("max_steps", 6)),
        "step_ok": steps <= int(cfg("max_steps", 6)),
        "evidence_count": len(ev),
        "degraded_count": len(plan_data.get("degraded") or []),
        "has_gap": bool(plan_data.get("degraded")),
    }


# ---- 5 市场查询 ----------------------------------------------------------
def _market_args():
    if request.method == "GET":
        return request.args.to_dict()
    return _body()


@bp.route("/market", methods=["GET", "POST"])
def market():
    a = _market_args()
    miss = "缺少参数：job_family 与 city 均为必填" if not (a.get("job_family") and a.get("city")) else None
    if miss:
        return api_err(E_PARAM_MISSING, miss)
    res = tools.query_job_market(a.get("job_family"), a.get("city"), a.get("level"))
    ok, data, code = unwrap_tool(res)
    if not ok:
        return api_err(code or E_SAMPLE_INSUFFICIENT, (res.get("error") or {}).get("message"))
    return api_ok(data, "查询完成")


# ---- 6 分位查询 ----------------------------------------------------------
@bp.route("/percentile", methods=["GET", "POST"])
def percentile():
    a = _market_args()
    if not (a.get("job_family") and a.get("city")):
        return api_err(E_PARAM_MISSING, "缺少参数：job_family 与 city 均为必填")
    res = tools.salary_percentile(a.get("job_family"), a.get("city"), a.get("level") or None)
    ok, data, code = unwrap_tool(res)
    if not ok:
        return api_err(code or E_SAMPLE_INSUFFICIENT, (res.get("error") or {}).get("message"))
    data["fallback_label"] = {
        1: "标准口径", 2: "全市口径，岗位族差异已忽略",
        3: "区域口径，含跨城差异", 4: "仅参考，不建议直接使用",
    }.get(data.get("fallback_level"), "口径未知")
    return api_ok(data, "查询完成")


# ---- 6b 同城同规模公司对标 ------------------------------------------------
@bp.route("/survey", methods=["GET", "POST"])
def survey_api():
    """离职归因问卷：GET 取题，POST 计分并给出 context 补丁（turnover_rate）。"""
    from src.agent import survey as survey_mod
    if request.method == "GET":
        return api_ok({"questions": survey_mod.SURVEY,
                       "notice": survey_mod.score({})["notice"],
                       "source": "skill: attrition-survey（8 题，3 硬数据 + 5 归因）"},
                      "问卷题目")
    body = _body()
    answers = body.get("answers") if isinstance(body.get("answers"), dict) else body
    res = survey_mod.score(answers)
    return api_ok({"result": res, "patch": survey_mod.patch_context(res),
                   "usage": "把 patch 合并进推演 context 后重跑 /api/plan，风险即由行业基线切到企业实测"},
                  "问卷已计分")


@bp.route("/benchmark", methods=["GET", "POST"])
def benchmark():
    a = _market_args()
    if not (a.get("city") and a.get("employees")):
        return api_err(E_PARAM_MISSING, "缺少参数：city 与 employees 均为必填")
    try:
        emp = float(a.get("employees"))
    except (TypeError, ValueError):
        return api_err(E_PARAM_MISSING, "employees 需为数字（在职员工数）")
    res = tools.company_benchmark(a.get("city"), emp, int(a.get("top_k") or 5))
    ok, data, code = unwrap_tool(res)
    if not ok:
        return api_err(code or E_SAMPLE_INSUFFICIENT, (res.get("error") or {}).get("message"))
    return api_ok(data, "对标完成")


# ---- 6c 行业工资趋势 ------------------------------------------------------
@bp.route("/industry-wage", methods=["GET", "POST"])
def industry_wage():
    a = _market_args()
    res = tools.industry_wage_trend(a.get("industry") or tools.IT_INDUSTRY,
                                    a.get("region") or "福建省")
    ok, data, code = unwrap_tool(res)
    if not ok:
        return api_err(code or E_SAMPLE_INSUFFICIENT, (res.get("error") or {}).get("message"))
    return api_ok(data, "查询完成")


# ---- 6d 24 格定档矩阵 ----------------------------------------------------
@bp.route("/cells", methods=["GET", "POST"])
def cells():
    a = _market_args()
    res = tools.cells_overview(a.get("city") or None)
    ok, data, code = unwrap_tool(res)
    if not ok:
        return api_err(code or E_SAMPLE_INSUFFICIENT, (res.get("error") or {}).get("message"))
    return api_ok(data, "查询完成")


# ---- 7 导出 --------------------------------------------------------------
# 同一份方案，给三种人看的重点不一样：老板只关心能不能签、花多少钱；
# 业务关心招什么人、什么要求；HR 才需要名单、话术和合规清单。
AUDIENCE = {
    "boss": {"label": "老板版", "who": "面向：总经理 / 财务负责人",
             "sections": {"决策备忘录", "结论摘要", "预算分配", "执行路径"},
             "note": "只留判断、钱和节奏；名单与话术不外发，避免个人信息扩散。"},
    "biz": {"label": "业务版", "who": "面向：用人部门负责人",
            "sections": {"决策备忘录", "结论摘要", "招聘组合", "薪资建议", "JD 与谈薪话术", "执行路径"},
            "note": "重点在“招什么人、给多少钱、怎么谈”，不含留人名单。"},
    "hr": {"label": "执行版", "who": "面向：HR 负责人 / 招聘执行",
           "sections": None,
           "note": "全量：含留人名单、话术、合规清单与依据附录。"},
}


@bp.post("/export")
def export():
    body = _body()
    blocks = body.get("blocks")
    if not isinstance(blocks, dict):
        return api_err(E_PARAM_MISSING, "缺少参数：blocks（应传 /api/plan 返回的 blocks）")
    required = ["summary", "hiring_plan", "salary_advice", "retention",
                "budget", "execution", "evidence", "risks"]
    lost = [k for k in required if k not in blocks]
    if lost:
        return api_err(E_PARAM_MISSING, f"方案缺块：{'、'.join(lost)}，八块不齐不导出")

    aud_key = str(body.get("audience") or "hr").lower()
    aud = AUDIENCE.get(aud_key) or AUDIENCE["hr"]

    memo = blocks.get("memo") or {}
    if isinstance(memo, dict) and aud["sections"]:
        # 备忘录的抬头跟着受众走：同一份判断，给老板和给 HR 的措辞不该一样
        memo = {**memo, "audience": aud["who"]}
    doc = {
        "title": "用人决策建议书" if not aud["sections"] else f"用人决策建议书（{aud['label']}）",
        "meta": {
            "city": (blocks.get("summary") or {}).get("city"),
            "employees": (blocks.get("summary") or {}).get("employees"),
            "generated_from": "职途智策 v11",
            "unit_note": "金额单位：人民币元；替换成本为估算值，非净收益",
        },
        "sections": [
            # 备忘录放第一节：老板打开文件先看到能签字的判断，表格在后面当附件
            {"no": 1, "name": "决策备忘录", "content": {"__memo__": memo}},
            {"no": 2, "name": "结论摘要", "content": (blocks.get("summary") or {}).get("lines")},
            {"no": 3, "name": "招聘组合", "content": blocks.get("hiring_plan")},
            {"no": 4, "name": "薪资建议", "content": blocks.get("salary_advice")},
            {"no": 5, "name": "留人安排", "content": blocks.get("retention")},
            # 策略计算紧跟安排：每一族为什么给这个档、为什么没给，答辩与复核都要能翻到
            {"no": 6, "name": "留人策略计算", "content": {"__strategy__": blocks.get("strategy") or {}}},
            # 留人名单紧随安排：HR 看完"覆盖 11 人"下一句必问"哪 11 个"
            {"no": 7, "name": "留人名单（脱敏名额）", "content": {"__roster__": blocks.get("roster") or {}}},
            {"no": 8, "name": "JD 与谈薪话术", "content": {"__script__": blocks.get("script") or {}}},
            # 合规与对标放在预算前：先回答"这么干合不合法、同行怎么干"，再谈钱
            {"no": 9, "name": "合规检查清单", "content": {"__compliance__": blocks.get("compliance") or {}}},
            {"no": 10, "name": "同行对标", "content": {"__competitor__": blocks.get("competitor") or {}}},
            {"no": 11, "name": "预算分配", "content": blocks.get("budget")},
            {"no": 12, "name": "执行路径", "content": blocks.get("execution")},
        ],
        "appendix": {"name": "依据附录", "content": blocks.get("evidence")},
        "risks": blocks.get("risks"),
        "audience": aud["label"],
        "audience_note": aud["note"],
    }

    # 按受众裁节：老板版只留决策与钱，业务版加 JD 与话术，执行版全量
    if aud["sections"]:
        keep = aud["sections"]
        doc["sections"] = [s for s in doc["sections"] if s["name"] in keep]
        for i, s in enumerate(doc["sections"], 1):
            s["no"] = i
        if aud_key == "boss":
            # 老板版不给依据附录：附录是复核用的，跟着执行版走
            doc["appendix"] = {"name": "依据附录（节选）",
                               "content": (blocks.get("evidence") or [])[:3]}

    # 默认直接出 docx：评审点一下就要拿到文件，不该再让他手动排版
    want_render = body.get("render", True)
    if not want_render:
        return api_ok({"document": doc, "renderer": "skipped", "fallback": "浏览器打印"},
                      "导出数据已组装（未渲染）")

    export_id = str(uuid.uuid4())
    city = ((doc["meta"].get("city") or "未命名城市"))
    out = EXPORT_DIR / f"{export_id}.docx"
    try:
        render_document(doc, out)
    except Exception as exc:  # noqa: BLE001 渲染失败不能把整个导出打成 500
        return api_err(E_EXTRACT_FAILED, f"docx 渲染失败：{exc}")

    return api_ok({
        "document": doc,
        "renderer": "python-docx",
        "export_id": export_id,
        "filename": f"用人决策建议书_{city}{'' if aud_key == 'hr' else '_' + aud['label']}.docx",
        "download_url": f"/api/export/download/{export_id}",
        "pages_hint": "打开后按 Ctrl+A 再按 F9 更新目录页码",
    }, "建议书已生成")


@bp.get("/export/download/<file_id>")
def download_export(file_id: str):
    if not file_id or not FILE_ID_RE.match(str(file_id)):
        return api_err(E_PARAM_MISSING, "下载编号无效")
    hits = list(EXPORT_DIR.glob(f"{file_id}.docx"))
    if not hits:
        return api_err(E_PARAM_MISSING, "文件不存在或已清理，请重新生成")
    return send_file(hits[0], as_attachment=True,
                     download_name=f"用人决策建议书_{file_id[:8]}.docx")


# ---- 图像通道 ------------------------------------------------------------
@bp.get("/image-channel")
def image_channel():
    """读 scripts/ocr_channel.py 的产物，给前端与答辩展示用。

    只回统计与样例，不回整份 OCR 原文 —— 原文里有识别错的人名，不该外露。
    """
    p = data_path("images") / "ocr_result.jsonl"
    if not p.exists():
        return api_err(E_PARAM_MISSING, "图像通道尚未运行，请先执行 python scripts/ocr_channel.py")
    rows = [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
    synth = [r for r in rows if r.get("kind") == "synth_shot"]
    real = [r for r in rows if r.get("kind") == "real_shot"]

    def hit_rate(key, threshold):
        if not synth:
            return 0.0
        return round(sum(1 for r in synth if (r.get("field") or {}).get(key, 0) >= threshold)
                     / len(synth), 3)

    # 引擎名不写死：Linux 服务器上跑不了 winocr，若把 Windows 引擎名回给线上页面，
    # 就成了"没跑却声称在跑"。优先用产物里记的 engine，其次按平台如实标注。
    engine = next((r.get("engine") for r in rows if r.get("engine")), None)
    if not engine:
        engine = ("Windows.Media.Ocr (winocr, 离线, zh-Hans)"
                  if sys.platform == "win32"
                  else "历史产物（Windows.Media.Ocr 采集，本机未运行 OCR）")

    return api_ok({
        "engine": engine,
        "synth_count": len(synth),
        "real_count": len(real),
        "char_acc_avg": round(sum(r.get("char_acc") or 0 for r in synth) / max(1, len(synth)), 3),
        "hit": {
            "job_title": hit_rate("title", 0.8),
            "salary_year": hit_rate("salary", 1.0),
            "work_year": hit_rate("work_year", 1.0),
        },
        "needs_review": sum(1 for r in rows if r.get("needs_review")),
        "samples": [{"file": r.get("file"), "kind": r.get("kind"),
                     "ocr_head": (r.get("ocr_text") or "")[:100].replace("\n", " "),
                     "need_review": bool(r.get("needs_review"))}
                    for r in (synth[:2] + real[:1])],
    })


# ---- 3 决策日志与三条回流 ---------------------------------------------
CROP_ROOT = data_path("processed", "crops")


@bp.get("/crop/<stem>/<name>")
def crop(stem: str, name: str):
    """字段表里 OCR 行的"点开看原图裁片"。只允许读 crops 目录下的 png，防目录穿越。"""
    if not re.fullmatch(r"[\w\-]{1,64}", stem) or not re.fullmatch(r"[\w\-]{1,64}\.png", name):
        return api_err(E_PARAM_MISSING, "裁片名不合法")
    f = (CROP_ROOT / stem / name).resolve()
    root = CROP_ROOT.resolve()
    if root not in f.parents or not f.is_file():
        return api_err(E_PARAM_MISSING, "裁片不存在或已过期")
    return send_file(str(f), mimetype="image/png")


@bp.post("/advice")
def do_advice():
    """把三套方案交给模型给判断；没 key 就返回规则版并标 rule_only，不伪装成模型结论。"""
    body = _body()
    ctx, plans = body.get("context"), body.get("plans")
    if not isinstance(ctx, dict) or not isinstance(plans, list) or not plans:
        return api_err(E_PARAM_MISSING, "缺少 context 或 plans（至少一套方案摘要）")
    out = advisor.advise(ctx, plans, body.get("degraded") or [])
    out["llm_calls"] = llm.call_stats()
    return api_ok(out, "已给出建议")


@bp.post("/decision_log")
def save_decision():
    """把这次决定存档：企业、方案、报价、覆盖人数。30/90 天后回填才有对照。"""
    body = _body()
    ctx = body.get("context") or {}
    if not isinstance(ctx, dict) or not ctx.get("city"):
        return api_err(E_PARAM_MISSING, "context.city 必填：没有城市就没有可比口径")
    plans = body.get("plans") or []
    label = body.get("plan_label") or (plans[0].get("label") if plans else None)
    chosen = next((p for p in plans if p.get("label") == label),
                  plans[0] if plans else {}) or {}
    blocks = chosen.get("blocks") or {}
    bud = blocks.get("budget") or {}
    ro = blocks.get("roster") or {}
    rm = chosen.get("risk_model") or {}
    offers = [{
        "job_family": r.get("job_family"), "level": r.get("level"),
        "headcount": r.get("headcount"),
        # salary_advice 里报价字段叫 recommend；兼容旧字段名，别把 0 当报价存进去
        "offer_year": r.get("recommend") or r.get("offer_salary_year"),
        "p50": r.get("p50"), "calib": r.get("calib"), "basis": r.get("market_basis"),
    } for r in (blocks.get("salary_advice") or [])]
    rec = db.add_decision({
        "company": body.get("company") or ctx.get("company"),
        "scenario": body.get("scenario"), "context": ctx, "plan_label": label,
        "total_cost": bud.get("total"), "budget": bud.get("budget"), "margin": bud.get("margin"),
        "headcount": sum(int(p.get("headcount") or 0) for p in (ctx.get("positions") or [])),
        "roster_covered": ro.get("total_covered"),
        "expected_leavers": rm.get("expected_total_leavers"),
        "risk_b": rm.get("b"), "risk_k": rm.get("k_local"),
        "advice_text": body.get("advice_text"),
        "offers": offers,
        "degraded": chosen.get("degraded") or body.get("degraded") or [],
    })
    return api_ok({**rec, "stats": db.stats()}, "已存档")


@bp.get("/decision_log")
def list_decisions():
    items = db.list_decisions(int(request.args.get("limit") or 20))
    for it in items:
        it["executions"] = db.list_executions(it["id"])
        it["corrections"] = db.list_corrections(it["id"])
    return api_ok({"items": items, "stats": db.stats(),
                   "calibration": calibration.summary()})


@bp.delete("/decision_log")
def delete_decisions():
    """删除决策记录：带 id 删一条，带 all=1 清空。

    只传 GET/POST 时这条路由不存在，Flask 直接回 405，前端拿到的是
    "服务内部错误"——记录一旦存下就只能一直堆着。删除要连回填与纠错一起删。
    """
    did = (request.args.get("id") or "").strip()
    if did:
        hit = db.get_decision(did)
        if hit is None:
            return api_err(E_PARAM_MISSING, "记录不存在，可能已被删除")
        out = db.delete_decision(did)
        return api_ok({**out, "stats": db.stats()},
                      f"已删除 1 条（连带 {out['executions']} 条回填、{out['corrections']} 条纠错）")
    if str(request.args.get("all") or "").lower() in ("1", "true", "yes"):
        out = db.clear_decisions()
        return api_ok({**out, "stats": db.stats()},
                      f"已清空 {out['deleted']} 条记录")
    return api_err(E_PARAM_MISSING, "删除需要指定 id（单条）或 all=1（清空）")


@bp.post("/execution_fill")
def execution_fill():
    """30/90 天后 HR 回填：实际到岗天数、实际离职人数、实际花费、实际人均年薪。

    回填值不参与当期结论，只用来改下一次的系数——预测与实际的对照必须留痕。
    """
    body = _body()
    did = str(body.get("decision_id") or "")
    dec = db.get_decision(did) if did else None
    if dec is None:
        return api_err(E_PARAM_MISSING, "decision_id 不存在，先存档再回填")
    try:
        horizon = int(body.get("horizon_days") or 30)
    except (TypeError, ValueError):
        return api_err(E_PARAM_MISSING, "horizon_days 必须是数字（30 或 90）")
    if horizon not in (30, 90):
        return api_err(E_PARAM_MISSING, "horizon_days 只接受 30 或 90")

    def _num(key):
        v = body.get(key)
        if v in (None, ""):
            return None
        try:
            return float(v)
        except (TypeError, ValueError):
            raise ValueError(f"{key} 必须是数字")

    try:
        days = _num("days_to_hire")
        att = _num("attrition")
        spend = _num("spend")
        actual_offer = _num("actual_offer_year")
    except ValueError as exc:
        return api_err(E_PARAM_MISSING, str(exc))

    rec = db.add_execution(did, horizon, days, None if att is None else int(att), spend,
                           body.get("note"))
    cal_events = []
    # 风险总量：预测会走 N 人 vs 实际走了 M 人 → 更新系数 k
    pred = dec.get("expected_leavers")
    if att is not None and pred:
        out = calibration.record_risk(float(pred), float(att),
                                      note=f"{dec.get('company') or dec.get('city')} {horizon}天回填")
        if out.get("ok"):
            cal_events.append({"type": "risk_k", "pred": pred, "actual": att,
                               "k": out["risk"]["k"], "n": out["risk"]["n"]})
    # 报价：同城同族的预测人均 vs 实发人均 → 下次自动上浮/下修
    if actual_offer and (dec.get("offers") or []):
        o = dec["offers"][0]
        if o.get("offer_year"):
            out = calibration.record_offer(
                dec.get("city") or "", o.get("job_family") or "", o.get("level"),
                float(o["offer_year"]) / 10000, float(actual_offer) / 10000,
                note=f"{horizon}天回填")
            if out.get("ok"):
                cal_events.append({"type": "offer_ratio", "key": out["key"],
                                   "ratio": out["value"]["ratio"], "n": out["value"]["n"]})
    return api_ok({"execution": rec, "calibration_events": cal_events,
                   "calibration": calibration.summary(), "stats": db.stats()}, "已回填")


@bp.post("/correction")
def add_correction():
    """用户纠错：哪个字段、原来是什么、改成什么、为什么改。这是第三条回流。"""
    body = _body()
    field = str(body.get("field") or "").strip()
    if not field:
        return api_err(E_PARAM_MISSING, "field 必填（改的是哪个字段）")
    if body.get("new_value") in (None, "") and not body.get("reason"):
        return api_err(E_PARAM_MISSING, "要么给 new_value，要么写 reason：改了必须留痕")
    rec = db.add_correction(body.get("decision_id"), field, body.get("old_value"),
                            body.get("new_value"), body.get("reason"))
    return api_ok({**rec, "stats": db.stats()}, "已记录")


@bp.get("/calibration")
def get_calibration():
    return api_ok({"calibration": calibration.summary(), "stats": db.stats()})


# ---- 健康检查 ------------------------------------------------------------
@lru_cache(maxsize=1)
def _dataset_stats() -> dict:
    """当期数据规模（按 ZHITU_DATASET 指向的目录算），进程内只读一次。

    首页三张统计卡与报告里的"样本 / 城市 / 格子"数字都取这里：
    mock 与 real 规模差两个数量级，写死在模板里会让 mock 模式顶着 real 的数字对外讲。
    """
    threshold = int(cfg("percentile_min_sample", 30))
    out = {"mode": tools.DATASET, "samples": 0, "cities": 0, "companies": 0,
           "cells": 0, "cells_over_threshold": 0, "threshold": threshold}
    base = data_path(tools.DATASET)
    try:
        with (base / "market_samples.json").open(encoding="utf-8") as f:
            ms = json.load(f)
        samples = ms.get("samples", ms) if isinstance(ms, dict) else ms
        out["samples"] = len(samples)
        out["cities"] = len({x.get("city") for x in samples if x.get("city")})
        out["companies"] = len({x.get("company") for x in samples if x.get("company")})
    except (OSError, ValueError):
        pass
    try:
        with (base / "profiles.json").open(encoding="utf-8") as f:
            pf = json.load(f)
        rows = pf.get("profiles", pf) if isinstance(pf, dict) else pf
        out["cells"] = len(rows)
        out["cells_over_threshold"] = sum(
            1 for r in rows
            if (r.get("n_eff") or 0) >= threshold and r.get("p50") is not None)
    except (OSError, ValueError):
        pass
    return out


@bp.get("/health")
def health():
    return api_ok({
        "status": "ok",
        "config_keys": len(cfg("budget_split", {})),
        "tools": list(tools.TOOLS.keys()),
        "mock_dir": str(data_path("mock").name),
        # 前端不该把 20MB、6 步这类数字写死：上限与步数一次性从这里取
        "limits": {
            "upload_max_mb": cfg("upload_max_mb", 20),
            "upload_allowed_ext": cfg("upload_allowed_ext", [".docx"]),
            "max_steps": cfg("max_steps", 6),
            "tool_timeout_sec": cfg("tool_timeout_sec", 40),
            "percentile_min_sample": cfg("percentile_min_sample", 30),
            "max_questions_per_turn": cfg("max_questions_per_turn", 3),
            "max_question_rounds": cfg("max_question_rounds", 2),
        },
        # 首页三张统计卡的数据规模也从这里来：mock 与 real 规模不同，
        # 写死在模板里会让 mock 模式顶着 real 的数字对外讲
        "dataset": _dataset_stats(),
    })
