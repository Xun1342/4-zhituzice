"""七个接口。接口层只做参数校验、调用与包装，业务逻辑一律不放这里。

约定（写进 docs/api.md，前后端都按这份文档对接）：
- HTTP 状态码一律 200，业务结果只看响应体 code，0 成功
- 响应体固定三键：code / data / msg
- 任何工具失败都转成错误码，不返回堆栈
"""
from __future__ import annotations

import json
import re
import uuid
from pathlib import Path

from flask import Blueprint, request, send_file

from src.agent import orchestrator, tools
from src.agent.extract import extract
from src.common.config import cfg, data_path
from src.web.export_docx import render_document
from src.common.errors import (
    E_EXTRACT_FAILED,
    E_FORMAT_UNSUPPORTED,
    E_PARAM_MISSING,
    E_SAMPLE_INSUFFICIENT,
)
from src.common.response import api_err, api_ok, unwrap_tool

bp = Blueprint("api", __name__, url_prefix="/api")

UPLOAD_DIR = data_path("raw", "uploads")
EXPORT_DIR = data_path("processed", "exports")
FILE_ID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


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
    return api_ok(data, "抽取完成")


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
    return api_ok(data, "推演完成")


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

    doc = {
        "title": "用人决策建议书",
        "meta": {
            "city": (blocks.get("summary") or {}).get("city"),
            "employees": (blocks.get("summary") or {}).get("employees"),
            "generated_from": "职途智策 v7",
            "unit_note": "金额单位：人民币元；替换成本为代理值，非净收益",
        },
        "sections": [
            {"no": 1, "name": "结论摘要", "content": (blocks.get("summary") or {}).get("lines")},
            {"no": 2, "name": "招聘组合", "content": blocks.get("hiring_plan")},
            {"no": 3, "name": "薪资建议", "content": blocks.get("salary_advice")},
            {"no": 4, "name": "留人安排", "content": blocks.get("retention")},
            {"no": 5, "name": "预算分配", "content": blocks.get("budget")},
            {"no": 6, "name": "执行路径", "content": blocks.get("execution")},
        ],
        "appendix": {"name": "依据附录", "content": blocks.get("evidence")},
        "risks": blocks.get("risks"),
    }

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
        "filename": f"用人决策建议书_{city}.docx",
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

    return api_ok({
        "engine": "Windows.Media.Ocr (winocr, 离线, zh-Hans)",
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


# ---- 健康检查 ------------------------------------------------------------
@bp.get("/health")
def health():
    return api_ok({
        "status": "ok",
        "config_keys": len(cfg("budget_split", {})),
        "tools": list(tools.TOOLS.keys()),
        "mock_dir": str(data_path("mock").name),
    })
