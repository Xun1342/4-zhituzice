"""R4-2 文档解析与字段抽取（规则层）。

设计原则：
1 规则先抓数字，抓不到才进追问，绝不猜；
2 每个字段必须带 evidence 定位，没有定位的值等于没有；
3 冲突不自行取舍，一律标记待确认，由用户拍板——这是"可溯源"的底线。

大模型语义补全走 src/agent/llm.py：只在 `llm.enabled: true` 且配了 key 时生效，
只补规则没抽到的语义字段（业务方向、痛点），**绝不覆盖规则已抽到的数字**；
补出来的值必须带原文段落定位，没有定位的直接丢弃——可溯源这条不能因为接了大模型就破。
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path

from src.agent import fields as _F
from src.agent import llm
from src.common.config import cfg, data_path
from src.common.errors import E_EXTRACT_FAILED, E_FORMAT_UNSUPPORTED, E_PARAM_MISSING
from src.common.response import tool_err, tool_ok

# ---- 字段定义读 fields.yaml（B1 外置）：抽取、追问、语义补全共用一份 ----
# 表 5 的五个决定性字段、四个修正性、两个加分、两个语义字段都在 yaml 里，
# 这里只按档位取出来，不再把字段名与文案写死在 Python。
DECISIVE = _F.by_tier("decisive")
CORRECTIVE = _F.by_tier("corrective")
BONUS = _F.by_tier("bonus")
FIELD_LABELS = _F.labels()
QUESTIONS = _F.questions()

_Q_POLICY = _F.question_policy()
_Q_SYS = (
    "任务：把给定的固定追问改写成一句更有针对性的追问。硬约束："
    "①只能问给定的字段，不得新增字段；②不得出现任何数字（含人数、金额、年限）；"
    "③不得给建议或结论；④不超过 {n} 字。"
    "输出严格 JSON：{{\"questions\": {{\"字段名\": \"问题\"}}}}。"
).format(n=_Q_POLICY.get("max_chars", 40))

# ---- 语义型字段：规则抽不到，才交给大模型；数字字段一律不进这一步 ----
SEMANTIC_TARGETS = _F.semantic_targets()

# 字段定义坏掉要在启动时就报出来，不要等抽到一半才发现
_FIELD_ERRS = _F.check()
if _FIELD_ERRS:
    import logging

    logging.getLogger("extract").error("fields.yaml 自检未通过：%s", "；".join(_FIELD_ERRS))

_SEM_SYS = (
    "只做字段抽取，不做推理、不给建议。只能用给定段落里的原文回答，找不到返回 null。"
    "输出严格 JSON：{\"fields\": {\"字段名\": {\"value\": \"原文摘录，不超过 60 字\", "
    "\"evidence\": \"文档第 N 段\"}}}。"
    "evidence 必须原样复制段落编号，不许编造，不许改写成自己的话。"
)

# 语义字段只在"像这一段"的段落里找：整篇送上去既贵又容易把无关段落当依据
_SEM_HINTS = ("业务", "主营", "产品", "服务", "客户", "行业", "方向", "定位",
              "痛点", "难点", "流失", "离职", "招不到", "招不满", "加班",
              "成本压力", "人手", "效率")
SEM_CACHE = data_path("processed", "llm_semantic_cache.json")


def _pick_segments(blocks: list[dict], limit: int = 8, per: int = 200) -> list[dict]:
    """挑候选段落，把输入从"整篇"压到最多 8 段 ×200 字。"""
    hits = [b for b in blocks if any(h in b["text"] for h in _SEM_HINTS)]
    chosen = hits if hits else list(blocks)
    return chosen[:limit]


def _sem_cache_read() -> dict:
    try:
        if SEM_CACHE.exists():
            return json.loads(SEM_CACHE.read_text(encoding="utf-8")) or {}
    except (OSError, ValueError):
        pass
    return {}


def _sem_cache_write(cache: dict) -> None:
    try:
        SEM_CACHE.parent.mkdir(parents=True, exist_ok=True)
        SEM_CACHE.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _semantic_fill(blocks: list[dict], fields: dict) -> tuple[int, str | None]:
    """让大模型补规则没抽到的语义字段。

    返回 (补上的字段数, 一句说明)。任何异常或模型不可用都返回 (0, ...)，
    由 extract 照常走规则结果——这一层永远不能把抽取弄挂。
    省 token 的三条：先吃本地缓存（同文档重跑 0 token）；只送候选段；只抽还缺的那几个字段。
    """
    targets = [k for k in SEMANTIC_TARGETS if k not in fields]
    if not targets:
        return 0, None

    locs = {b["loc"]: b["text"] for b in blocks}
    key = hashlib.md5("".join(b["text"] for b in blocks).encode("utf-8")).hexdigest()[:16]
    cache = _sem_cache_read()
    docs = cache.get("docs") if isinstance(cache.get("docs"), dict) else {}
    # 缓存 TTL：超期的条目按"没缓存"处理，重抽一次；0 表示永不失效
    ttl = int((llm.budget() or {}).get("cache_ttl_days", 0) or 0)
    ts_map = cache.get("ts") if isinstance(cache.get("ts"), dict) else {}
    if ttl and key in docs:
        last = float(ts_map.get(key) or 0)
        if not last or (time.time() - last) > ttl * 86400:
            docs.pop(key, None)

    filled = 0
    for k in list(targets):
        v = docs.get(key, {}).get(k) or {}
        val, loc = str(v.get("value") or ""), str(v.get("evidence") or "")
        if val and loc in locs:
            fields[k] = {"value": val[:80], "evidence": loc, "raw": locs[loc][:300],
                         "alternatives": [], "source": "llm-cache"}
            targets.remove(k)
            filled += 1
    if not targets:
        return filled, f"命中本地语义缓存（{filled} 个字段，0 token）"

    segs = _pick_segments(blocks)
    body = "\n".join(f"{b['loc']}｜{b['text'][:200]}" for b in segs)
    # 字段说明与抽取提示都来自 fields.yaml：换一版文档要改提示时只改 yaml
    ask = "；".join(f"{k}（{SEMANTIC_TARGETS[k]}）{_F.hint(k)}" for k in targets)
    data = llm.chat_json(_SEM_SYS, f"要抽的字段：{ask}\n\n文档段落：\n{body}", use="field_extract")
    if not data:
        why = llm.last_skip_reason()
        if why and why.startswith("budget"):
            return filled, f"大模型调用被 token 预算拦下（{why}），已回落规则结果"
        return filled, "大模型未返回有效 JSON，已回落规则结果"
    got = data.get("fields") if isinstance(data.get("fields"), dict) else {}
    new = 0
    doc_cache = docs.setdefault(key, {}) if docs is not None else {}
    for k, v in got.items():
        if k not in targets or not isinstance(v, dict):
            continue
        val = str(v.get("value") or "").strip()
        loc = str(v.get("evidence") or "").strip()
        # 没有定位、或定位不在原文里，一律丢弃：宁可缺字段，也不给假依据
        if not val or loc not in locs or val.lower() == "null":
            continue
        fields[k] = {"value": val[:80], "evidence": loc,
                     "raw": locs[loc][:300], "alternatives": [], "source": "llm"}
        doc_cache[k] = {"value": val[:80], "evidence": loc}
        new += 1
    if new:
        cache["docs"] = docs
        ts_map[key] = time.time()
        cache["ts"] = ts_map
        _sem_cache_write(cache)
    return filled + new, (None if (filled or new) else "大模型给的值没有可定位的出处，已丢弃")


FAMILY_KEYWORDS = {
    # 键名必须落在 _known_families() 认得的名字里（profiles 族名或 FAMILY_ALIAS 的键）。
    # 用"文档写法"当键（比如"运维工程师"）会让 orchestrator 判成未收录族，直接拒算。
    "后端开发": ["后端", "服务端", "Java 开发", "Go 开发"],
    "前端开发": ["前端", "Web 前端", "Vue", "React"],
    "算法工程师": ["算法", "机器学习", "NLP", "推荐算法", "大模型"],
    # 测试与运维在市场口径里是同一个族（测试运维），拆成两个键会重复查一次分位
    "测试运维": ["测试", "QA", "运维", "SRE", "自动化测试"],
    "数据开发": ["数据开发", "数据仓库", "大数据开发", "数据分析"],
    "产品运营": ["产品经理", "产品运营"],
}


# --------------------------------------------------------------------------
# 读取 docx
# --------------------------------------------------------------------------
def read_docx(path: str | Path) -> dict:
    """把 docx 读成可定位的文本块列表。任何非 docx 一律 1002，不尝试兜底解析。"""
    p = Path(path)
    if not p.exists():
        return {"ok": False, "error": {"code": E_PARAM_MISSING, "message": f"文件不存在：{p.name}"}, "data": None}
    if p.suffix.lower() != ".docx":
        return tool_err(E_FORMAT_UNSUPPORTED, f"read_docx 只接 .docx，收到 {p.suffix}")
    try:
        from docx import Document
        doc = Document(str(p))
    except Exception as exc:  # noqa: BLE001
        # 后缀合规但内容打不开：属抽取失败（1003），不是格式不支持（1002）
        return tool_err(E_EXTRACT_FAILED, f"docx 打开失败：{exc}")

    blocks: list[dict] = []
    for i, para in enumerate(doc.paragraphs, start=1):
        text = (para.text or "").strip()
        if text:
            blocks.append({"loc": f"文档第 {i} 段", "kind": "para", "text": text})
    for ti, table in enumerate(doc.tables, start=1):
        for ri, row in enumerate(table.rows, start=1):
            cells = [(c.text or "").strip() for c in row.cells]
            if any(cells):
                blocks.append({
                    "loc": f"文档表格 {ti} 第 {ri} 行",
                    "kind": "table",
                    "text": " | ".join(cells),
                })
    if not blocks:
        return tool_err(E_EXTRACT_FAILED, "文档没有任何可读文本，无法抽取")

    # 内嵌图片：正文常见"把组织架构/薪酬表截图贴进 Word"，只读段落会整段漏掉。
    # 图里抽出来的值一律 road=image、带置信度与裁片，低置信度由 extract() 拦进待确认。
    imgs = _docx_images(p)
    ocr_img_ok, img_err = 0, None
    for it in imgs:
        try:
            import io

            from PIL import Image
            img = Image.open(io.BytesIO(it["bytes"]))
            pos = f"文档第 {it['para']} 段" if it.get("para") else "文档内嵌图"
            got = _ocr_page_blocks(img, p.stem, f"img{it['k']:02d}",
                                   f"{pos}内嵌图 {it['k']}", "image", None)
            if not got:
                continue
            blocks.extend(got)
            ocr_img_ok += 1
        except Exception as exc:  # noqa: BLE001  图 OCR 失败不能废掉正文
            img_err = str(exc)
            continue

    bad = [b for b in blocks if b.get("conf") is not None and b["conf"] < 1.0]
    _normalize_blocks(blocks, "text")
    return tool_ok({
        "blocks": blocks, "para_count": len(doc.paragraphs), "table_count": len(doc.tables),
        "image_count": len(imgs), "ocr_images": ocr_img_ok,
        "ocr_error": img_err,
        "note": (f"文档含 {len(imgs)} 张内嵌图，OCR {ocr_img_ok} 张；"
                 f"OCR 值有置信度，低于门槛的只进待确认" if imgs else None),
        "low_conf_blocks": len(bad) if bad else 0,
    })


# --------------------------------------------------------------------------
# 读取 PDF（文本层优先，扫描页走 OCR）与 Excel（表头映射字段）
# --------------------------------------------------------------------------
_OCR_LANG = "zh-Hans"
_OCR_MAX_PAGES = 4          # 扫描页最多 OCR 4 页：再多会把一次抽取拖到分钟级
_PDF_MIN_CHARS = 20         # 一页抽出的文本少于这个数，就判定为扫描页


def _tidy_ocr(text: str) -> str:
    """Windows OCR 会把中文逐字加空格、把数字拆成"1 18"。不还原，任何字段都抽不出来。"""
    t = (text or "").replace("\u3000", " ")
    t = re.sub(r"(?<=[\u4e00-\u9fa5])\s+(?=[\u4e00-\u9fa5])", "", t)
    t = re.sub(r"(?<=\d)\s+(?=\d)", "", t)
    t = re.sub(r"(?<=[\u4e00-\u9fa5])\s+(?=[\d])", "", t)
    t = re.sub(r"(?<=\d)\s+(?=[\u4e00-\u9fa5])", "", t)
    t = re.sub(r"(?<=[\u4e00-\u9fa5])\s+(?=[，。；：、）])", "", t)
    t = re.sub(r"(?<=[（(])\s+", "", t)
    # OCR 常把薪酬区间的连接符"14万-22万"识成"14万．22万"，只在该位置还原成短横
    t = re.sub(r"(万|k|K|千|元)\s*[．·、]\s*([0-9])", r"\1-\2", t)
    return re.sub(r"[ \t]{2,}", " ", t).strip()


# --------------------------------------------------------------------------
# 多模态解析的统一块结构
# 每个块都带定位（loc）、通路（road）、置信度（conf）与裁片路径（image），
# 下游的字段抽取、页面标记、评测覆盖率都只认这一套结构。
# --------------------------------------------------------------------------
CROP_ROOT = data_path("processed", "crops")


def _normalize_blocks(blocks: list[dict], road: str) -> list[dict]:
    """补齐 road/conf/page/image/why。文本层与表格的置信度天然为 1，OCR 另算。"""
    for b in blocks:
        b.setdefault("road", road)
        b.setdefault("page", None)
        b.setdefault("image", None)
        b.setdefault("conf", 1.0 if b["road"] in ("text", "xlsx") else 0.8)
        b.setdefault("why", None)
    return blocks


def _ocr_conf(text: str) -> tuple[float, str]:
    """OCR 置信度的代理指标。

    winocr（Windows 内置 OCR）不返回逐字置信度，我们拿不到真实概率，
    所以这里如实做成"可解释度"评分：命中多少可用字段线索、有没有可疑残留。
    这个分数只用来决定"该值敢不敢直接进字段"，绝不对外声称是模型概率。
    """
    t = text or ""
    conf = 0.72
    hits = [kw for kw in ("人数", "预算", "岗位", "薪酬", "薪资", "离职",
                          "在职", "城市", "员工", "招聘") if kw in t]
    if re.search(r"\d+\s*(人|万|元|年|月|%|k|K)", t):
        conf += 0.10
    conf += min(0.18, 0.06 * len(hits))
    bad = []
    odd = re.findall(r"[^\u4e00-\u9fa5A-Za-z0-9，。；：、（）()%\.\-/万元\s]", t)
    if len(odd) / max(1, len(t)) > 0.03:
        conf -= 0.08
        bad.append("异常字符")
    if re.search(r"(.)\1{3,}", t):
        conf -= 0.05
        bad.append("重复字符")
    # 部首被拆成独立字（"岗亻立"）：这类块几乎必然认错，直接压到门槛附近
    if any(ch in t for ch in _RADICAL_CHARS):
        conf -= 0.15
        bad.append("部首拆分")
    if re.search(r"\d\s+、\s+", t) or re.search(r"、\s+\d", t):
        conf -= 0.04
        bad.append("标点旁残留空格")
    if len(t) < 6:
        conf -= 0.10
        bad.append("片段过短")
    if not hits and not re.search(r"\d", t):
        conf -= 0.12
        bad.append("无字段线索")
    conf = round(max(0.30, min(0.95, conf)), 2)
    why = f"命中 {'/'.join(hits) if hits else '无字段词'}" + (f"；可疑：{'、'.join(bad)}" if bad else "")
    return conf, why


def _save_crop(img, stem: str, name: str) -> str | None:
    """把 OCR 用的图存成裁片，供页面点开核对。返回相对 data/processed 的路径。"""
    try:
        d = CROP_ROOT / stem
        d.mkdir(parents=True, exist_ok=True)
        f = d / f"{name}.png"
        img.save(f)
        return f"crops/{stem}/{name}.png"
    except OSError:
        return None


_DOCX_IMG_MAX = 4      # 内嵌图最多 OCR 4 张：再多会把一次抽取拖到分钟级

# OCR 常见的部首被拆成独立字（"岗位"→"岗亻立"），这类块几乎必然错，必须降置信度
_RADICAL_CHARS = "亻彳扌讠钅艹氵冫礻衤忄阝卩阝廴辶"


def _ocr_lines(img) -> list[dict]:
    """按行 OCR，返回 [{text, box}]。box 是该行所有 words 的外接矩形（像素）。

    winocr 每行都带 words 与 bounding_rect，用它做两件事：
    ① 按行切块（比按标点切准得多，图片里经常没有标点）；
    ② 给每个字段留一张"行裁片"，页面点开能直接看到这一行的原图。
    """
    try:
        import winocr
        r = winocr.recognize_pil_sync(img, _OCR_LANG)
        out: list[dict] = []
        for ln in (r.get("lines") or []):
            t = _tidy_ocr(ln.get("text") or "")
            if not t:
                continue
            ws = [w for w in (ln.get("words") or []) if w.get("bounding_rect")]
            box = None
            if ws:
                x0 = min(float(w["bounding_rect"]["x"]) for w in ws)
                y0 = min(float(w["bounding_rect"]["y"]) for w in ws)
                x1 = max(float(w["bounding_rect"]["x"]) + float(w["bounding_rect"]["width"]) for w in ws)
                y1 = max(float(w["bounding_rect"]["y"]) + float(w["bounding_rect"]["height"]) for w in ws)
                box = (int(x0) - 6, int(y0) - 6, int(x1) + 6, int(y1) + 6)
            out.append({"text": t, "box": box})
        return out
    except Exception:  # noqa: BLE001
        return []


def _ocr_page_blocks(img, stem: str, prefix: str, loc_head: str,
                     road: str, page: int | None = None) -> list[dict]:
    """把一页/一张图 OCR 成块：每行一块，带整图裁片与行裁片、置信度与理由。

    Args:
        prefix: 裁片文件名前缀（p01 / img01）
        loc_head: 定位前缀（"PDF 第 3 页" / "文档第 12 段内嵌图 1"）
    """
    blocks: list[dict] = []
    whole = _save_crop(img, stem, prefix)
    lines = _ocr_lines(img)
    if not lines:
        return blocks
    for li, ln in enumerate(lines, start=1):
        conf, why = _ocr_conf(ln["text"])
        crop = None
        if ln.get("box"):
            try:
                crop = _save_crop(img.crop(ln["box"]), stem, f"{prefix}_l{li:02d}")
            except Exception:  # noqa: BLE001  裁不出来不影响文本
                crop = None
        blocks.append({
            "loc": f"{loc_head}（OCR）第 {li} 行",
            "kind": "ocr" if road == "ocr" else "image",
            "road": road, "page": page,
            "text": ln["text"],
            "image": crop or whole,          # 优先给行裁片，裁不出来退回整图
            "image_full": whole,
            "conf": conf, "why": why,
        })
    return blocks



def _docx_images(p: Path) -> list[dict]:
    """抽出 docx 的内嵌图片，并尽量给出"在第几段"。

    python-docx 只给 inline_shapes 的个数，给不了位置；所以直接读 zip：
    在 document.xml 里按 <w:p> 计数，找 a:blip 的 r:embed，再按 rels 映射到 media 文件。
    text box / 页眉里的图落不到这段逻辑上，那就退回按 media 顺序全取并标"位置未知"。
    """
    import io

    out: list[dict] = []
    try:
        import zipfile
        with zipfile.ZipFile(p) as z:
            names = [n for n in z.namelist() if n.lower().startswith("word/media/")]
            if not names:
                return []
            xml = z.read("word/document.xml").decode("utf-8", "ignore") if "word/document.xml" in z.namelist() else ""
            rels = z.read("word/_rels/document.xml.rels").decode("utf-8", "ignore") if "word/_rels/document.xml.rels" in z.namelist() else ""
            rid_map = {}
            for rid, target in re.findall(r'Id="(rId\d+)"[^>]*Target="([^"]+)"', rels):
                rid_map[rid] = target
            k = 0
            for i, seg in enumerate(re.split(r"<w:p[ >]", xml)[1:], start=1):
                for rid in re.findall(r'r:embed="(rId\d+)"', seg):
                    target = (rid_map.get(rid) or "").lstrip("/")
                    name = target if target in names else "word/" + target.replace("media/", "media/")
                    if name not in names:
                        name = next((n for n in names if n.endswith(target)), "")
                    if not name:
                        continue
                    k += 1
                    out.append({"k": k, "para": i, "name": name, "bytes": z.read(name)})
            if not out:
                for k2, n in enumerate(names, start=1):
                    out.append({"k": k2, "para": None, "name": n, "bytes": z.read(n)})
    except Exception:  # noqa: BLE001  图片抽不出来不能影响正文抽取
        return []
    return out[:_DOCX_IMG_MAX]




def _ocr_image(img) -> str:
    """Windows 内置 OCR；Linux 服务器没这个能力，明确报错而不是假装识别。"""
    try:
        import winocr
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("当前环境没有 OCR 引擎（Linux 需另装 PaddleOCR/Tesseract）") from exc
    r = winocr.recognize_pil_sync(img, _OCR_LANG)
    return (r.get("text") if isinstance(r, dict) else getattr(r, "text", "")) or ""


def _render_pdf_page(doc, pageno: int, dpi: int = 160):
    from PIL import Image
    page = doc[pageno - 1]
    pix = page.get_pixmap(dpi=dpi)
    return Image.frombytes("RGB", [pix.width, pix.height], pix.samples)


def read_pdf(path: str | Path) -> dict:
    """PDF：有文本层直接抽行；没文本层（扫描件）渲染成图走 OCR，并标记来源。

    用 PyMuPDF（已随项目安装）而不是 pdfplumber：少一个依赖，且同一份文档
    既能抽文本层又能渲染扫描页，不必开两遍。
    """
    p = Path(path)
    if not p.exists():
        return tool_err(E_PARAM_MISSING, f"文件不存在：{p.name}")
    try:
        import fitz
    except ImportError:
        return tool_err(E_FORMAT_UNSUPPORTED, "服务器未安装 PyMuPDF，无法解析 PDF")

    blocks: list[dict] = []
    scan_pages: list[int] = []
    page_count = 0
    try:
        doc = fitz.open(str(p))
    except Exception as exc:  # noqa: BLE001
        return tool_err(E_EXTRACT_FAILED, f"PDF 打开失败：{exc}")

    for no, page in enumerate(doc, start=1):
        page_count = no
        text = (page.get_text() or "").strip()
        if len(re.sub(r"[ \t\r\n\u3000]", "", text)) < _PDF_MIN_CHARS:
            scan_pages.append(no)
            continue
        for li, line in enumerate(text.splitlines(), start=1):
            s = line.strip()
            if s:
                blocks.append({"loc": f"PDF 第 {no} 页第 {li} 行", "kind": "para", "text": s})

    ocr_pages: list[int] = []
    ocr_error = None
    for no in scan_pages[:_OCR_MAX_PAGES]:
        try:
            img = _render_pdf_page(doc, no)
            got = _ocr_page_blocks(img, p.stem, f"p{no:02d}", f"PDF 第 {no} 页", "ocr", no)
            if not got:
                continue
            blocks.extend(got)
            ocr_pages.append(no)
        except Exception as exc:  # noqa: BLE001  OCR 失败不能把整份 PDF 废掉
            ocr_error = str(exc)
            break
    doc.close()

    if not blocks:
        msg = "PDF 没有可读文本"
        if scan_pages and ocr_error:
            msg += f"；扫描页 OCR 不可用（{ocr_error}）"
        return tool_err(E_EXTRACT_FAILED, msg)
    _normalize_blocks(blocks, "text")
    return tool_ok({
        "blocks": blocks, "page_count": page_count,
        "text_pages": page_count - len(scan_pages), "ocr_pages": ocr_pages,
        "source_type": "pdf+ocr" if ocr_pages else "pdf",
        "note": (f"{len(scan_pages)} 页无文本层，已 OCR {len(ocr_pages)} 页，"
                 f"OCR 文本可能有错字，字段需复核" if scan_pages else None),
    })


# 表头 -> 字段口径：Excel 里写"岗位/人数/预算"就能被规则吃到，不必逼人按模板写
_XLSX_HEADER = {
    "岗位": "岗位", "职位": "岗位", "招聘岗位": "岗位", "编制": "人数", "名额": "人数",
    "人数": "人数", "招聘人数": "人数", "城市": "城市", "工作地": "城市", "地点": "城市",
    "员工": "员工", "总人数": "员工", "规模": "员工",
    "预算": "预算", "招聘预算": "预算", "年薪": "薪酬", "薪资": "薪酬", "薪酬": "薪酬",
    "级别": "级别", "职级": "级别", "离职": "离职", "在职": "在职", "周期": "周期", "福利": "福利",
    # 台账里最常见的几种写法，精确命中即可，不做模糊匹配（"在职月数"不能被当成"在职年限"）
    "员工总数": "员工", "总人数": "员工", "现有员工": "员工", "在岗人数": "员工",
    "薪酬带宽": "薪酬", "薪资带宽": "薪酬", "带宽": "薪酬",
    "离职人数": "离职", "平均在职": "在职", "在职年限": "在职",
}
_XLSX_DATA_COLS = ("岗位", "人数", "级别", "城市", "年薪", "预算")
# 列 -> 能直接被规则吃到的标准句。Excel 台账里的孤立单元格（如"招聘预算 90万"）
# 单独一行规则读不出来，必须补一句完整口径的话。
_XLSX_SENTENCE = {
    "员工": "现有在岗员工合计 {v} 人",
    "城市": "公司位于{v}，岗位工作地也在{v}",
    "预算": "本季度可用招聘预算 {v}",
    "薪酬": "现有岗位薪酬带宽 {v}",
    "离职": "近 12 个月离职 {v} 人",
    "在职": "平均在职时长 {v}",
}
_XLSX_LABEL_WORDS = ("员工", "人数", "预算", "城市", "薪酬", "薪资", "离职", "在职", "福利", "周期", "规模")


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def _xlsx_sentence(key: str, v: str) -> str | None:
    tpl = _XLSX_SENTENCE.get(key)
    if tpl:
        return tpl.format(v=v)
    if key == "人数" and v.replace(".", "").isdigit():
        return f"招聘岗位人数 {v} 人"
    return None


def read_xlsx(path: str | Path) -> dict:
    """Excel：按表头把每行拼成"岗位：后端、人数：3、年薪：18万"这种可抽取的句子。

    两类表都要吃：① 宽表（一行一个岗位）；② 两列键值表（项目 / 值），
    后者是 HR 台账最常见的写法，孤立单元格必须补成完整句子才抽得出来。
    """
    p = Path(path)
    if not p.exists():
        return tool_err(E_PARAM_MISSING, f"文件不存在：{p.name}")
    try:
        import openpyxl
    except ImportError:
        return tool_err(E_FORMAT_UNSUPPORTED, "服务器未安装 openpyxl，无法解析 Excel")
    try:
        wb = openpyxl.load_workbook(str(p), data_only=True, read_only=True)
    except Exception as exc:  # noqa: BLE001
        return tool_err(E_EXTRACT_FAILED, f"Excel 打开失败：{exc}")

    blocks: list[dict] = []
    sheets = 0
    for ws in wb.worksheets:
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        if not rows:
            continue
        header = [_cell(c) for c in rows[0]]
        wide = any(h in _XLSX_HEADER for h in header)
        first_col = [_cell(r[0]) for r in rows[1:] if r and _cell(r[0])]
        kv = (not wide) and len(header) <= 3 and any(
            any(w in v for w in _XLSX_LABEL_WORDS) for v in first_col)
        sheets += 1
        # 同一张表里"人数"可能是在岗编制，也可能是本次招聘编制，语义相反。
        # 按表名/表头判断：招聘计划表进 positions，其余一律按在岗分布。
        plan_sheet = bool(re.search(r"招聘|需求|计划|HC|hc|名额|编制申请",
                                    f"{ws.title} {' '.join(header)}"))
        prefix = "招聘岗位" if plan_sheet else "在岗分布"

        if kv:
            for ri, row in enumerate(rows, start=1):
                label = _cell(row[0])
                val = _cell(row[1]) if len(row) > 1 else ""
                if not label or not val:
                    continue
                loc = f"工作表「{ws.title}」第 {ri} 行"
                key = _XLSX_HEADER.get(label, "")
                blocks.append({"loc": loc, "kind": "table", "text": f"{label}：{val}"})
                if key:
                    sent = _xlsx_sentence(key, val)
                    if sent:
                        blocks.append({"loc": loc + "（口径）", "kind": "derived", "text": sent})
            continue

        if not wide:
            header = [f"列{chr(65 + i)}" for i in range(len(rows[0]))]
            body = rows
        else:
            body = rows[1:]
        for ri, row in enumerate(body, start=1):
            vals = [_cell(c) for c in row]
            if not any(vals):
                continue
            parts = []
            for i, v in enumerate(vals):
                if not v:
                    continue
                h = header[i] if i < len(header) else f"列{chr(65 + i)}"
                key = _XLSX_HEADER.get(h, "")
                if key == "人数" and v.replace(".", "").isdigit():
                    v = f"{v} 人"
                parts.append(f"{h}：{v}")
            loc = f"工作表「{ws.title}」第 {ri + 1} 行"
            blocks.append({"loc": loc, "kind": "table", "text": "、".join(parts)})
            blocks.append({"loc": loc + "（口径）", "kind": "derived",
                           "text": f"{prefix}：" + "、".join(parts)})
    wb.close()
    if not blocks:
        return tool_err(E_EXTRACT_FAILED, "Excel 里没有可读数据行")
    _normalize_blocks(blocks, "xlsx")
    return tool_ok({"blocks": blocks, "sheet_count": sheets, "source_type": "xlsx"})


def read_any(path: str | Path) -> dict:
    """按后缀分派：docx / pdf / xlsx，其余一律 1002。"""
    p = Path(path)
    suffix = p.suffix.lower()
    if suffix == ".docx":
        return read_docx(p)
    if suffix == ".pdf":
        return read_pdf(p)
    if suffix in (".xlsx", ".xlsm"):
        return read_xlsx(p)
    return tool_err(E_FORMAT_UNSUPPORTED,
                    f"不支持的文件类型 {suffix}，接受 .docx / .pdf / .xlsx")


# --------------------------------------------------------------------------
# 字段抽取
# --------------------------------------------------------------------------
_CITY_CACHE: dict | None = None


def _city_names() -> list[str]:
    global _CITY_CACHE
    if _CITY_CACHE is None:
        import json
        path = data_path("mock", "regions.json")
        _CITY_CACHE = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    return list(_CITY_CACHE.keys())


def _to_yuan(num: float, unit: str | None) -> float:
    if unit in ("万", "万元", "w", "W"):
        return num * 10000
    if unit in ("k", "K", "千"):
        return num * 1000
    return num


def _money(text: str) -> tuple[float, str] | None:
    """从一段话里取第一个金额，返回 (元, 原文片段)。"""
    m = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*(万元|万|元|w|W|k|K)", text)
    if not m:
        return None
    return _to_yuan(float(m.group(1)), m.group(2)), m.group(0)


_LEVEL_RE = re.compile(r"(?<![A-Za-z0-9])L\s*([1-4])(?![0-9])")
_HEADING_RE = re.compile(r"^[（(]?[一二三四五六七八九十]+[）)][、．.]|^[一二三四五六七八九十]+[、．.]")


def _level_of(text: str, *matches) -> str | None:
    """岗位级别只认文档里显式的 L1–L4，且必须取离该族"人数"最近的那个。

    一句话里可能并列两个族、两个级别（"算法工程师 1 人（L3）、前端开发 2 人（L2）"），
    按窗口内第一个 L 取会把后一个族的级别配错，所以按与命中片段的距离选最近。
    不做"初级→L1、资深→L4"这类映射：那是我替文档做判断，读错了会直接改报价口径。
    """
    spans = [m.span() for m in matches if m]
    if not spans:
        return None
    lo = min(s[0] for s in spans)
    hi = max(s[1] for s in spans)
    win_start = max(0, lo - 30)
    win = text[win_start: min(len(text), hi + 30)]
    best = None
    for mm in _LEVEL_RE.finditer(win):
        a, b = mm.start() + win_start, mm.end() + win_start
        if a >= hi:
            d = a - hi
        elif b <= lo:
            d = lo - b + 3          # 前置级别稍让后置一级，避免"3 人（L2）"被前一句的 L3 抢走
        else:
            d = 0
        if best is None or d < best[0]:
            best = (d, mm.group(1))
    return f"L{best[1]}" if best else None


def _is_heading(text: str) -> bool:
    """判断是不是"一、二、三"这种章节标题：短、带序号、后面没有具体内容。"""
    s = text.strip()
    return len(s) <= 18 and bool(_HEADING_RE.match(s))


def _extract_fields(blocks: list[dict]) -> dict:
    found: dict[str, list[dict]] = {}

    def put(field: str, value, loc: str, raw: str):
        found.setdefault(field, [])
        for v in found[field]:
            if v["value"] == value:
                return
        found[field].append({"value": value, "loc": loc, "raw": raw})

    for idx, b in enumerate(blocks):
        # 表格行的 " | " 分隔符会阻断相邻关键词匹配（"员工总数 | 86 人"），匹配前先拍平
        t = b["text"].replace(" | ", " ").replace("|", " ")

        # 员工总数
        for pat in (
            r"(?:现有|在职|在岗|全公司)?\s*(?:员工|人员|团队)[^0-9。；\n]{0,10}?([0-9]{2,5})\s*(?:人|名)",
            r"([0-9]{2,5})\s*(?:人|名)\s*(?:的)?(?:公司|团队|规模)",
        ):
            m = re.search(pat, t)
            if m:
                put("employees", int(m.group(1)), b["loc"], m.group(0))
                break

        # 城市：词典扫描，只认第一个命中，多个城市时后续进冲突
        for city in _city_names():
            if city in t and "city" not in found:
                put("city", city, b["loc"], city)

        # 预算（排除"人均""月薪"等干扰：只认带预算/额度/费用/投入的词）
        if re.search(r"预算|额度|可投入|可用资金|费用总额", t):
            mm = _money(t)
            if mm:
                put("budget", mm[0], b["loc"], mm[1])

        # 招聘编制 vs 在岗分布：两者都是"族 + 人数"，语义却相反。
        # "按岗位族分布为 后端 30 人"是在岗现状，混进 positions 会把在岗当本次编制，
        # 还会让同族被重复查询、把步数撑爆（S1 一次跑出 5 条 positions 就是这么来的）。
        if re.search(r"招聘|需要|计划|拟招|岗位|名额|招", t) and not re.search(r"离职|流失", t):
            is_plan = bool(re.search(r"招聘|拟招|名额|计划招|需要招|要招", t))
            is_stock = bool(re.search(r"在岗|现有|在职|分布|编制现状|人员构成", t))
            target = "positions" if (is_plan or not is_stock) else "headcount_by_family"
            for fam, kws in FAMILY_KEYWORDS.items():
                if target == "positions":
                    dup = any(p["value"].get("job_family") == fam
                              for p in found.get(target, []))
                else:
                    dup = any(fam in p["value"] for p in found.get(target, []))
                if dup:
                    continue
                for kw in kws:
                    m1 = re.search(rf"{re.escape(kw)}[^。；\n]{{0,12}}?([0-9]+)\s*(?:名|人|个)", t)
                    m2 = re.search(rf"([0-9]+)\s*(?:名|人|个)?\s*{re.escape(kw)}", t)
                    head = int(m1.group(1)) if m1 else (int(m2.group(1)) if m2 else None)
                    if head:
                        if target == "positions":
                            pv = {"job_family": fam, "headcount": head}
                            # 级别只认显式 L1–L4：文档写"（L2）"就必须带出来，
                            # 抽不到会让报价退到族默认口径，属于口径丢失而不是小瑕疵
                            lv = _level_of(t, m1, m2)
                            if lv:
                                pv["level"] = lv
                            # 场景描述里常先出现"产品与测试各补 2 人"这种概数，
                            # 它会被当成同族的编制先占位，把后面正表里的"（L2）"挤掉。
                            # 所以同族再次出现且带级别时，用带级别的那条覆盖旧值。
                            ex = next((p for p in found.get(target, [])
                                       if p["value"].get("job_family") == fam), None)
                            if ex:
                                if lv and not ex["value"].get("level"):
                                    ex["value"] = pv
                                    ex["loc"] = b["loc"]
                                    ex["raw"] = t[:40]
                            else:
                                put("positions", pv, b["loc"], t[:40])
                        else:
                            put("headcount_by_family", {fam: head}, b["loc"], t[:40])
                        break

        # 薪酬带宽：月薪（k）与年薪（万）都要认，月薪要乘发薪月数（13 薪这类必须读出来，
        # 否则 15k-22k 会被当成 12 薪，年包少算一个月）
        if re.search(r"薪酬|薪资|工资|带宽|区间|月薪|年薪", t):
            # 数字允许千分位（12,000）、连接符允许 – — －（HR 从 Excel 复制过来常见），
            # 否则"月薪 12,000–18,000 元"这种最普通的写法会被判成没写带宽
            NUM = r"([0-9][0-9,]*(?:\.[0-9]+)?)"
            bm = re.search(
                NUM + r"\s*(万|k|K|千)?\s*[-~–—－至到]\s*" + NUM + r"\s*(万|k|K|千)?", t)
            if bm:
                lo_raw = bm.group(1).replace(",", "")
                hi_raw = bm.group(3).replace(",", "")
                unit_lo, unit_hi = bm.group(2), bm.group(4)
                unit = unit_lo or unit_hi
                months_m = re.search(r"([0-9]{2})\s*薪", t) or re.search(r"[×xX]\s*([0-9]{2})", t)
                months = int(months_m.group(1)) if months_m else int(cfg("default_salary_months", 12))
                if unit in ("万", "万元"):
                    lo, hi = _to_yuan(float(lo_raw), "万"), _to_yuan(float(hi_raw), "万")
                    months = 12
                else:
                    u = "k" if unit else None
                    lo, hi = _to_yuan(float(lo_raw), u), _to_yuan(float(hi_raw), u)
                    lo, hi = lo * months, hi * months
                put("salary_band", {"min": lo, "max": hi}, b["loc"], bm.group(0))

        # 离职
        m = re.search(r"离职\s*(?:人数)?[^0-9]{0,6}([0-9]+)\s*(?:人|名)", t)
        if m:
            put("turnover_count", int(m.group(1)), b["loc"], m.group(0))
        m = re.search(r"离职率[^0-9]{0,4}([0-9]+(?:\.[0-9]+)?)\s*%", t)
        if m:
            put("turnover_rate", float(m.group(1)) / 100, b["loc"], m.group(0))

        # 分族离职：企业常写"近一年离职 5 人：后端 3、测试 1、运维 1"。
        # 只抽总数会把"谁在走"丢掉，风险模型就少了唯一的企业实测证据。
        if re.search(r"离职|流失", t):
            for fam, kws in FAMILY_KEYWORDS.items():
                if any(p["value"] == fam for p in found.get("turnover_by_family", [])):
                    continue
                for kw in kws:
                    m2 = re.search(rf"{re.escape(kw)}[^。；\n]{{0,6}}?([0-9]+)\s*(?:人|名)", t)
                    if m2 and int(m2.group(1)) > 0:
                        put("turnover_by_family", fam, b["loc"], m2.group(0))
                        break

        # 平均在职时长（修正性）：只认"年"，不把"2 年 3 个月"折算成 2.25 年
        m = re.search(r"平均在职[^0-9]{0,6}([0-9]+(?:\.[0-9]+)?)\s*年", t)
        if m:
            put("avg_tenure", float(m.group(1)), b["loc"], m.group(0))

        # 社保与福利占比（修正性）：必须带"社保/福利/公积金"语境，
        # 否则会把同一段里的离职率、到岗率当成福利占比
        if re.search(r"社保|福利|公积金", t):
            m = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*%", t)
            if m:
                put("benefit_ratio", float(m.group(1)) / 100, b["loc"], m.group(0))

        # 招聘周期（修正性）：周 / 月 / 天统一折成周，原始单位留在 raw 里可回查
        if re.search(r"招聘周期|到岗周期|平均到岗|招聘时长", t):
            m = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*(周|个?月|天)", t)
            if m:
                v, u = float(m.group(1)), m.group(2)
                weeks = v if u == "周" else (v * 4.3 if u.endswith("月") else v / 7)
                put("hire_cycle", round(weeks, 1), b["loc"], m.group(0))

        # 痛点（加分性）：命中标题时不能把标题本身当痛点（"五、当前用工问题"不是痛点，
        # 真正的痛点写在它下一段），因此标题块要顺延到紧随其后的正文块再取
        if "pain_points" not in found and re.search(r"痛点|问题|困难|卡点", t):
            if _is_heading(t):
                if idx + 1 < len(blocks):
                    nxt = blocks[idx + 1]
                    nt = nxt["text"].replace(" | ", " ").strip()
                    if nt and not _is_heading(nt):
                        put("pain_points", nt[:80], nxt["loc"], nt[:80])
            else:
                sents = [s.strip() for s in re.split(r"[。；\n]", t) if s.strip()]
                body = next((s for s in sents
                             if re.search(r"痛点|问题|困难|卡点", s) and len(s) >= 10), None)
                if body:
                    put("pain_points", body[:80], b["loc"], body[:80])

    return found


def _conflicts(found: dict, blocks: list[dict]) -> list[dict]:
    """三类冲突，全部标待确认，不自行取舍。"""
    out: list[dict] = []

    for field, vals in found.items():
        if field in ("positions", "salary_band", "pain_points", "city",
                     "headcount_by_family", "turnover_by_family"):
            continue   # 这几个字段的值是 dict/list，按族键比较，不进"同字段多值"判定
        distinct = {v["value"] for v in vals}
        if len(distinct) > 1:
            out.append({
                "field": field,
                "type": "同字段多值",
                "values": sorted(distinct),
                "evidence": [v["loc"] for v in vals],
                "hint": "同一字段在文档中出现多个值，需用户确认以哪个为准",
            })

    # 分部门人数相加与总数不符
    dept_sum = 0
    dept_locs = []
    for b in blocks:
        m = re.search(r"([\u4e00-\u9fa5]{2,6}(?:部|中心|组|事业部))\s*[：:]?\s*([0-9]{1,4})\s*(?:人|名)", b["text"])
        if m:
            dept_sum += int(m.group(2))
            dept_locs.append(b["loc"])
    emp = found.get("employees")
    if dept_sum and emp and dept_locs:
        total = emp[0]["value"]
        tol = float(cfg("dept_sum_tolerance", 0.05))
        if abs(dept_sum - total) > max(1, int(total * tol)):
            out.append({
                "field": "employees",
                "type": "分部门相加与总数不符",
                "values": [dept_sum, total],
                "evidence": dept_locs[:5] + [emp[0]["loc"]],
                "hint": f"分部门合计 {dept_sum} 人，与总数 {total} 人相差 {abs(dept_sum - total)} 人",
            })

    # 年度预算与季度额度矛盾
    year_budget = None
    quarter_budget = None
    for b in blocks:
        if re.search(r"年度|全年", b["text"]):
            mm = _money(b["text"])
            if mm and re.search(r"预算|额度", b["text"]):
                year_budget = mm[0]
        if re.search(r"季度|本季", b["text"]):
            mm = _money(b["text"])
            if mm and re.search(r"预算|额度", b["text"]):
                quarter_budget = mm[0]
    if year_budget and quarter_budget:
        expect = year_budget / 4
        if abs(expect - quarter_budget) / max(expect, 1) > 0.2:
            out.append({
                "field": "budget",
                "type": "年度与季度额度矛盾",
                "values": [year_budget, quarter_budget],
                "evidence": [],
                "hint": f"年度预算折合每季 {expect:.0f} 元，文档写的季度额度为 {quarter_budget:.0f} 元",
            })

    return out


def _questions(missing: list[str], rounds_left: int, fields: dict | None = None) -> list[dict]:
    """固定追问 +（可选）生成式改写。

    生成式追问的三条锁：只问 missing 里真缺的字段、问题里不许出现上下文没有的数字、
    任何一条不通过就回落固定文案。默认 llm.enabled=false，行为与旧版完全一致。
    """
    cap = int(cfg("max_questions_per_turn", 3))
    asked = []
    for f in missing:
        if f in QUESTIONS and len(asked) < cap:
            asked.append({"field": f, "label": FIELD_LABELS.get(f, f),
                          "question": QUESTIONS[f], "source": "fixed"})
    if not asked:
        return asked

    gen = None
    if llm.available():
        known = "；".join(
            f"{FIELD_LABELS.get(k, k)}={v.get('value')}"
            for k, v in (fields or {}).items() if isinstance(v, dict) and v.get("value") is not None
        )[:400]
        ask = "、".join(f"{a['field']}（{a['label']}）" for a in asked)
        gen = llm.chat_json(_Q_SYS, f"已知信息：{known or '无'}\n要问的字段：{ask}", use="question_gen")

    got = (gen or {}).get("questions") if isinstance(gen, dict) else None
    if not isinstance(got, dict):
        return asked

    allowed = set()
    for v in (fields or {}).values():
        if isinstance(v, dict):
            allowed |= set(re.findall(r"\d+(?:\.\d+)?", str(v.get("value") or "")))
    for item in asked:
        q = str(got.get(item["field"]) or "").strip()
        if not q or len(q) > 60:
            continue
        nums = set(re.findall(r"\d+(?:\.\d+)?", q))
        # 问题里出现上下文没有的数字 = 编造，整条丢弃，保留固定文案
        if nums - allowed:
            continue
        item["question"] = q
        item["source"] = "llm"
    return asked


def extract(path: str | Path) -> dict:
    """入口：读文档 → 抽字段 → 找冲突 → 生成追问。

    data: {fields, missing, conflicts, questions, rounds_left, blocks_count, is_semantic_mock}
    """
    r = read_any(path)
    if not r["ok"]:
        return r
    blocks = r["data"]["blocks"]
    by_loc = {b.get("loc"): b for b in blocks}
    min_conf = float(cfg("ocr_min_confidence", 0.6))
    pending: list[dict] = []

    def _meta(loc: str) -> dict:
        b = by_loc.get(loc) or {}
        return {"road": b.get("road") or "text", "conf": b.get("conf"),
                "image": b.get("image"), "page": b.get("page"), "why": b.get("why")}

    def _ok(v: dict, k: str) -> bool:
        """OCR / 内嵌图来源的值必须先过置信度门槛：低于门槛只进待确认，绝不进字段。"""
        m = _meta(v.get("loc") or "")
        if m["road"] in ("ocr", "image") and float(m["conf"] or 0) < min_conf:
            pending.append({
                "field": k, "value": v.get("value"), "loc": v.get("loc"),
                "conf": m["conf"], "road": m["road"], "image": m["image"],
                "page": m["page"],
                "reason": f"{'扫描页' if m['road'] == 'ocr' else '内嵌图'} OCR 置信度 "
                          f"{m['conf']} 低于门槛 {min_conf:.2f}，只进待确认，不进字段",
            })
            return False
        return True

    try:
        found = _extract_fields(blocks)
        conflicts = _conflicts(found, blocks)

        fields: dict[str, dict] = {}
        for k, vals in found.items():
            if k == "positions":
                # 一个企业文档常同时招多个岗位族，必须聚合成列表，
                # 只取第一条会把第二个岗位静默丢掉，错得很隐蔽
                merged = []
                for v in vals:
                    if _ok(v, k) and v["value"] not in merged:
                        merged.append(v["value"])
                if not merged:
                    continue
                fields[k] = {
                    "value": merged,
                    "evidence": [v["loc"] for v in vals][:3],
                    "raw": vals[0]["raw"],
                    "alternatives": [],
                    **_meta(vals[0]["loc"]),
                }
                continue
            if k == "headcount_by_family":
                # 多个"族: 人数"片段合成一个 dict，供风险工具算敞口
                hbf: dict = {}
                for v in vals:
                    if _ok(v, k):
                        hbf.update(v["value"])
                if not hbf:
                    continue
                fields[k] = {"value": hbf, "evidence": [v["loc"] for v in vals][:3],
                             "raw": vals[0]["raw"], "alternatives": [],
                             **_meta(vals[0]["loc"])}
                continue
            if k == "turnover_by_family":
                # 分族离职合成族名列表，风险工具只用来"上浮实测族"，不参与金额
                fams: list = []
                for v in vals:
                    if _ok(v, k) and v["value"] not in fams:
                        fams.append(v["value"])
                if not fams:
                    continue
                fields[k] = {"value": fams, "evidence": [v["loc"] for v in vals][:3],
                             "raw": vals[0]["raw"], "alternatives": [],
                             **_meta(vals[0]["loc"])}
                continue
            if not _ok(vals[0], k):
                continue
            fields[k] = {
                "value": vals[0]["value"],
                "evidence": vals[0]["loc"],
                "raw": vals[0]["raw"],
                "alternatives": [v["value"] for v in vals[1:]],
                **_meta(vals[0]["loc"]),
            }

        missing = [f for f in DECISIVE if f not in fields]
        # 有冲突的决定性字段同样必须追问，不能直接进推演
        for c in conflicts:
            if c["field"] in DECISIVE and c["field"] not in missing:
                missing.append(c["field"])

        # 语义补全：默认关着（llm.enabled=false），开的时候只补语义字段并重算缺失
        llm_filled, llm_note = (0, None)
        if llm.available():
            llm_filled, llm_note = _semantic_fill(blocks, fields)
            if llm_filled:
                missing = [f for f in DECISIVE if f not in fields]
                for c in conflicts:
                    if c["field"] in DECISIVE and c["field"] not in missing:
                        missing.append(c["field"])

        # 各通路的块数与字段数：评测要拿"文本通路 vs OCR 通路"的覆盖率差异，
        # 这个表是那份对照的原始数据，不在前端重算
        road_cov: dict[str, dict] = {}
        for b in blocks:
            rd = b.get("road") or "text"
            road_cov.setdefault(rd, {"blocks": 0, "fields": 0})
            road_cov[rd]["blocks"] += 1
        for fv in fields.values():
            rd = fv.get("road") or "text"
            road_cov.setdefault(rd, {"blocks": 0, "fields": 0})
            road_cov[rd]["fields"] += 1
        dec_hit = {rd: 0 for rd in ("text", "ocr", "image", "xlsx", "nl")}
        for fk in DECISIVE:
            if fk in fields:
                rd = fields[fk].get("road") or "text"
                dec_hit[rd] = dec_hit.get(rd, 0) + 1

        payload = {
            "fields": fields,
            "pending": pending,
            "road_coverage": road_cov,
            "decisive_by_road": dec_hit,
            "missing": missing,
            "conflicts": conflicts,
            "questions": _questions(missing, int(cfg("max_question_rounds", 2)), fields),
            "rounds_left": int(cfg("max_question_rounds", 2)),
            "blocks_count": len(blocks),
            "coverage": {
                "decisive_hit": f"{len(DECISIVE) - len([m for m in missing if m in DECISIVE])}/{len(DECISIVE)}",
                "corrective_hit": f"{len([f for f in CORRECTIVE if f in fields])}/{len(CORRECTIVE)}",
                "bonus_hit": f"{len([f for f in BONUS if f in fields])}/{len(BONUS)}",
            },
            "is_semantic_mock": not (llm_filled > 0),
            "extractor": "rule+llm" if llm_filled else "rule_only",
            "source": {k: r["data"].get(k) for k in
                       ("source_type", "page_count", "text_pages", "ocr_pages",
                        "sheet_count", "image_count", "ocr_images", "note")
                       if r["data"].get(k) is not None},
            "review": {"ocr": "ocr" in (r["data"].get("source_type") or "")},
            "llm": {
                "enabled": llm.available(),
                "provider": llm.provider() if llm.available() else None,
                "filled": llm_filled,
                "note": llm_note,
            },
        }
        return tool_ok(payload)
    except Exception as exc:  # noqa: BLE001
        return tool_err(E_EXTRACT_FAILED, f"抽取过程出错：{exc}")


# --------------------------------------------------------------------------
# 多文档合并：组织架构 + 薪酬表 + 招聘计划，同字段不一致一律进待确认
# --------------------------------------------------------------------------
def _same_value(a, b) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) <= max(1.0, abs(float(a)) * 0.02)
    if isinstance(a, list) and isinstance(b, list):
        return sorted(map(str, a)) == sorted(map(str, b))
    return str(a).strip() == str(b).strip()


def extract_multi(paths: list[str | Path]) -> dict:
    """逐份抽取后合并。决定性字段两份不一致时保留先到的值并报冲突，不替用户拍板。"""
    if not isinstance(paths, (list, tuple)) or not paths:
        return tool_err(E_PARAM_MISSING, "至少需要一份文档")
    if len(paths) > 5:
        return tool_err(E_PARAM_MISSING, "一次最多合并 5 份文档")

    docs = []
    for p in paths:
        one = extract(p)
        if not one["ok"]:
            one["error"]["message"] = f"{Path(p).name}：{one['error'].get('message')}"
            return one
        docs.append({"name": Path(p).name, "data": one["data"]})

    merged: dict[str, dict] = {}
    conflicts: list[dict] = []
    for d in docs:
        name = d["name"]
        for k, v in (d["data"].get("fields") or {}).items():
            if k not in merged:
                item = dict(v)
                item["doc"] = name
                item["evidence"] = f"{name} · {v.get('evidence')}"
                item["documents"] = [name]
                merged[k] = item
                continue
            old = merged[k]
            old.setdefault("documents", []).append(name)
            old["evidence"] = f"{old.get('evidence')}；{name} · {v.get('evidence')}"

            if k == "positions":
                by_fam = {p["job_family"]: p for p in old["value"]}
                for p in v["value"]:
                    fam = p["job_family"]
                    if fam not in by_fam:
                        by_fam[fam] = p
                        old["value"].append(p)
                    elif int(p.get("headcount") or 0) != int(by_fam[fam].get("headcount") or 0):
                        conflicts.append({
                            "field": "positions", "reason": "多文档招聘人数不一致",
                            "values": [f"{fam} {by_fam[fam].get('headcount')} 人",
                                       f"{fam} {p.get('headcount')} 人"],
                            "sources": [old.get("doc"), name],
                        })
                continue
            if k == "headcount_by_family":
                for fam, n in v["value"].items():
                    if fam in old["value"] and int(old["value"][fam]) != int(n):
                        conflicts.append({
                            "field": k, "reason": "多文档在岗人数不一致",
                            "values": [f"{fam} {old['value'][fam]} 人", f"{fam} {n} 人"],
                            "sources": [old.get("doc"), name],
                        })
                    else:
                        old["value"].setdefault(fam, n)
                continue
            if k == "turnover_by_family":
                old["value"] = sorted(set(list(old["value"]) + list(v["value"])))
                continue

            if _same_value(old["value"], v["value"]):
                continue
            conflicts.append({
                "field": k, "reason": "多文档取值不一致",
                "values": [old["value"], v["value"]],
                "sources": [old.get("doc"), name],
            })
            old.setdefault("alternatives", []).append(v["value"])

    missing = [f for f in DECISIVE if f not in merged]
    for c in conflicts:
        if c["field"] in DECISIVE and c["field"] not in missing:
            missing.append(c["field"])

    sources = [{
        "name": d["name"],
        "blocks": d["data"].get("blocks_count"),
        "coverage": d["data"].get("coverage"),
        "extractor": d["data"].get("extractor"),
        "source": d["data"].get("source"),
    } for d in docs]

    # 待确认项与通路覆盖跨文档合并：低置信的 OCR 值无论来自哪一份都要浮到台面上
    pending_all: list[dict] = []
    road_cov: dict[str, dict] = {}
    dec_hit = {rd: 0 for rd in ("text", "ocr", "image", "xlsx", "nl")}
    for d in docs:
        for x in d["data"].get("pending") or []:
            pending_all.append({**x, "doc": d["name"]})
        for rd, v in (d["data"].get("road_coverage") or {}).items():
            road_cov.setdefault(rd, {"blocks": 0, "fields": 0})
            road_cov[rd]["blocks"] += int(v.get("blocks") or 0)
            road_cov[rd]["fields"] += int(v.get("fields") or 0)
        for rd, n in (d["data"].get("decisive_by_road") or {}).items():
            dec_hit[rd] = dec_hit.get(rd, 0) + int(n or 0)

    return tool_ok({
        "fields": merged,
        "pending": pending_all,
        "road_coverage": road_cov,
        "decisive_by_road": dec_hit,
        "missing": missing,
        "conflicts": conflicts,
        "questions": _questions(missing, int(cfg("max_question_rounds", 2)), merged),
        "rounds_left": int(cfg("max_question_rounds", 2)),
        "blocks_count": sum(d["data"].get("blocks_count") or 0 for d in docs),
        "coverage": {
            "decisive_hit": f"{len(DECISIVE) - len([m for m in missing if m in DECISIVE])}/{len(DECISIVE)}",
            "corrective_hit": f"{len([f for f in CORRECTIVE if f in merged])}/{len(CORRECTIVE)}",
            "bonus_hit": f"{len([f for f in BONUS if f in merged])}/{len(BONUS)}",
        },
        "multi": True,
        "sources": sources,
        "is_semantic_mock": any(not (d["data"].get("is_semantic_mock", True)) for d in docs) is False,
        "extractor": "rule+llm" if any(d["data"].get("extractor") == "rule+llm" for d in docs) else "rule_only",
        "llm": {
            "enabled": llm.available(),
            "provider": llm.provider() if llm.available() else None,
            "filled": sum((d["data"].get("llm") or {}).get("filled") or 0 for d in docs),
            "note": "多文档合并：各份分别抽取后按字段合并，冲突不自动取舍",
        },
    })


# --------------------------------------------------------------------------
# 对话式录入：一句话 → context 草稿（纯规则，0 token）
# --------------------------------------------------------------------------
_LEVEL_WORDS = [(r"L1|初级|应届", "L1"), (r"L2|中级", "L2"), (r"L3|高级|资深", "L3"), (r"L4|专家", "L4")]


def _parse_level(text: str) -> str | None:
    for pat, lv in _LEVEL_WORDS:
        if re.search(pat, text):
            return lv
    return None


def _parse_positions_nl(t: str) -> tuple[list[dict], list[str]]:
    """从自然语言里找"族 + 人数"。只有提到族但没给人数的不猜，放进 mentioned 供追问。"""
    out, mentioned, used = [], [], []
    for fam, kws in FAMILY_KEYWORDS.items():
        for kw in sorted(kws, key=len, reverse=True):
            for m in re.finditer(re.escape(kw), t):
                s, e = m.start(), m.end()
                if any(s < ue and e > us for us, ue in used):
                    continue
                tail, head = t[e:e + 12], t[max(0, s - 12):s]
                n, span = None, (s, e)
                m2 = re.match(r"\s*[（(]?\s*([0-9]+)\s*[）)]?\s*(?:人|个|名)", tail)
                if m2:
                    n = int(m2.group(1)); span = (s, e + m2.end())
                else:
                    m3 = re.search(r"([0-9]+)\s*(?:个|名|人)\s*$", head)
                    if m3:
                        n = int(m3.group(1)); span = (s - len(head) + m3.start(), e)
                if n is None:
                    mentioned.append(fam)
                    used.append((s, e))
                    continue
                used.append(span)
                seg = t[max(0, s - 14):e + 14]
                out.append({"job_family": fam, "headcount": n, "level": _parse_level(seg) or "L2"})
                break
            else:
                continue
            break
    return out, mentioned


def intake(text: str) -> dict:
    """把"我们在福州，118 人，想招 3 个后端"解析成 context 草稿 + 还缺什么。"""
    t = (text or "").strip()
    if not t:
        return tool_err(E_PARAM_MISSING, "text 不能为空")
    parsed: dict = {}
    notes: list[str] = []

    city = max((c for c in _city_names() if c in t), key=len, default=None)
    if city:
        parsed["city"] = city

    # 员工总数：排除"招 3 人"这类招聘口径
    for m in re.finditer(r"([0-9]+)\s*(?:名员工|人(?!力)|员工)", t):
        pre = t[max(0, m.start() - 12):m.start()]
        if re.search(r"招|补|扩|缺|计划|要", pre):
            continue
        parsed["employees"] = int(m.group(1))
        break

    m = re.search(r"预算[^0-9]{0,8}([0-9]+(?:\.[0-9]+)?)\s*(万元|万|w|W|元)", t)
    if m:
        parsed["budget"] = _to_yuan(float(m.group(1)), m.group(2))

    positions, mentioned = _parse_positions_nl(t)
    if positions:
        parsed["positions"] = positions
    if mentioned:
        notes.append("提到但没有人数：" + "、".join(sorted(set(mentioned))))

    m = re.search(r"(?:薪酬|薪资|年薪|工资|月薪)[^0-9]{0,8}([0-9]+(?:\.[0-9]+)?)\s*(万元|万|k|K|千|元)", t)
    if m:
        parsed["salary_band"] = {"min": _to_yuan(float(m.group(1)), m.group(2)),
                                 "max": _to_yuan(float(m.group(1)) * 1.2, m.group(2))}
        notes.append("薪酬带宽按单词值 ×1.2 推算，需人工确认上下限")

    missing = [f for f in DECISIVE if f not in parsed]
    # 对话录入也产出统一的 block，让主链的"输入 → 块 → 字段"三段对四种进料口一致
    nl_block = {"loc": "对话录入原文", "kind": "nl", "road": "nl", "text": t,
                "conf": 1.0, "page": None, "image": None, "why": None}
    return tool_ok({
        "context": parsed,
        "blocks": [nl_block],
        "parsed_fields": sorted(parsed.keys()),
        "missing": missing,
        "questions": _questions(missing, int(cfg("max_question_rounds", 2))),
        "notes": notes,
        "text_len": len(t),
        "extractor": "rule_only",
    })
