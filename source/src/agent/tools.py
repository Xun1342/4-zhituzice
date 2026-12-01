"""五个工具函数。签名与返回结构按计划书表 19-2 冻结：
只许追加字段，不许改名、不许调换顺序、不许把 data 里的键挪位置。

统一约定：
- 返回 {"ok": bool, "data": ..., "error": None | {"code","message"}}
- 任何异常都在函数内部包成 tool_err，绝不外抛（Agent 层靠 ok 决定降级还是追问）
- 金额单位一律人民币元（CNY），万元换算只在展示层做
- 所有参数从 config.yaml 读，无魔法数字

数据来源在 R4-1 阶段是 data/mock/ 下的假数据；真实数据到位后
由 R3 产出同名文件替换，本文件的函数签名与逻辑不需要改，这是刻意的设计。
"""
from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

from src.common.config import cfg, data_path
from src.common import calibration
from src.common.errors import (
    E_SAMPLE_INSUFFICIENT,
    E_PARAM_MISSING,
)
from src.common.response import tool_err, tool_ok

# 数据集目录：默认 mock（可复现的演示基线，评测数字都以它为准）。
# 设环境变量 ZHITU_DATASET=real 改走 R1/R2 实采 + 官方基准，由 scripts/build_real.py 产出。
DATASET = os.environ.get("ZHITU_DATASET", "mock")
MOCK_DIR = data_path(DATASET)


# --------------------------------------------------------------------------
# 数据加载
# --------------------------------------------------------------------------
def _read_json(path: Path, default):
    if not path.exists():
        return default
    with path.open("r", encoding="utf-8-sig") as f:
        return json.load(f)


@lru_cache(maxsize=8)
def _profiles() -> tuple[dict, ...]:
    rows = _read_json(MOCK_DIR / "profiles.json", [])
    return tuple(rows)


@lru_cache(maxsize=8)
def _market_samples() -> tuple[dict, ...]:
    rows = _read_json(MOCK_DIR / "market_samples.json", [])
    return tuple(rows)


@lru_cache(maxsize=8)
def _regions() -> dict:
    return _read_json(MOCK_DIR / "regions.json", {})


@lru_cache(maxsize=8)
def _calibration() -> dict:
    return _read_json(MOCK_DIR / "model_calibration.json", {"base_rate": 0.1612, "source": "IBM HR 样本离职比例"})


@lru_cache(maxsize=8)
def _risk_prior() -> dict:
    return _read_json(MOCK_DIR / "family_risk_prior.json", {})


@lru_cache(maxsize=8)
def _policy_snippets() -> tuple[dict, ...]:
    path = MOCK_DIR / "policy_snippets.jsonl"
    if not path.exists():
        return ()
    out = []
    with path.open("r", encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return tuple(out)


@lru_cache(maxsize=8)
def _kb() -> tuple[dict, ...]:
    """统一知识库：政策规范 + 市场实测事实 + 口径说明 + 风险先验 + 图像通道结论。

    这是 R4-10 的改动点：原来只检索政策片段（65 条），现在把数据侧的事实也灌进同一个库，
    检索到的条目可以同时来自"制度"和"数据"，依据链才讲得完整。
    缺文件时回退到旧的政策片段，不改变工具签名。
    """
    path = MOCK_DIR / "kb.jsonl"
    if not path.exists():
        return _policy_snippets()
    out = []
    with path.open("r", encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return tuple(out)


# 岗位族别名归一表。
# 三套写法并存是客观事实：文档正文写"后端开发"，历史场景写"算法工程师"，
# 市场数据（R2 采集）按"后端""算法"这类短名入库。不归一就会出现
# "文档抽出来的族名查不到分位"——而且不报错，只是静默返回样本不足。
FAMILY_ALIAS = {
    "后端开发": "后端", "后端工程师": "后端", "Java开发": "后端", "Java工程师": "后端",
    "服务端开发": "后端", "后端研发": "后端", "java": "后端", "java工程师": "后端",
    "前端开发": "前端", "前端工程师": "前端", "web前端": "前端", "Web前端": "前端",
    "算法工程师": "算法", "算法研究员": "算法", "机器学习工程师": "算法",
    "大模型算法": "算法", "算法专家": "算法",
    "数据开发": "数据", "数据分析": "数据", "数据分析师": "数据", "数据仓库": "数据",
    "数据工程师": "数据", "大数据开发": "数据", "数据挖掘": "数据",
    "软件测试": "测试运维", "测试工程师": "测试运维", "测试": "测试运维",
    "运维": "测试运维", "运维工程师": "测试运维", "系统集成": "测试运维",
    "产品经理": "产品运营", "产品": "产品运营", "运营": "产品运营",
    "ui设计": "设计", "UI设计": "设计", "设计师": "设计", "视觉设计": "设计",
    "网页设计": "设计", "交互设计": "设计",
}


def reload_cache() -> None:
    """真实数据替换后调用，让缓存失效。测试里也用得到。"""
    for fn in (_profiles, _market_samples, _regions, _calibration, _risk_prior,
               _policy_snippets, _kb, _skill_clusters):
        fn.cache_clear()


# --------------------------------------------------------------------------
# 1. query_job_market
# --------------------------------------------------------------------------
def query_job_market(job_family: str, city: str, level: str | None = None) -> dict:
    """按岗位族与城市查市场薪资样本。

    data: {samples:[{company, job_title, salary_year, work_year}], total}
    total 是命中总条数（可能大于返回的样本条数），前端据此判断样本是否充足。
    """
    try:
        if not job_family or not city:
            return tool_err(E_PARAM_MISSING, "job_family 与 city 均为必填")
        # 族是硬维度：未登记的族不能当成"样本不足"，否则前端会把参数错误当缺数据去补采
        if canonical_family(job_family) not in _known_families():
            return tool_err(E_PARAM_MISSING,
                            f"未收录的岗位族：{job_family}，请先登记到岗位族词典再查询")

        hits = [
            r for r in _market_samples()
            if r.get("job_family") == canonical_family(job_family) and r.get("city") == city
        ]
        if level:
            hits = [r for r in hits if str(r.get("level") or "") == str(level)]
        if not hits:
            return tool_err(E_SAMPLE_INSUFFICIENT, f"「{city}·{job_family}」暂无市场样本")

        hits.sort(key=lambda r: r.get("salary_year") or 0, reverse=True)
        max_return = int(cfg("market_sample_return_max", 50))
        samples = [
            {
                "company": r.get("company"),
                "job_title": r.get("job_title"),
                "salary_year": r.get("salary_year"),
                "work_year": r.get("work_year"),
            }
            for r in hits[:max_return]
        ]
        return tool_ok({"samples": samples, "total": len(hits),
                        "skill_tags": _skill_tags(job_family)})
    except Exception as exc:  # noqa: BLE001 工具内绝不外抛
        return tool_err(E_SAMPLE_INSUFFICIENT, f"市场查询失败：{exc}")


# --------------------------------------------------------------------------
# 2. salary_percentile
# --------------------------------------------------------------------------
@lru_cache(maxsize=8)
def _known_families() -> frozenset[str]:
    """已入库的岗位族集合（含全部别名写法）。

    族名有三套写法并存：文档里写"后端开发"、场景定义写"算法工程师"、
    市场数据里是"后端"和"算法"。三处解耦靠 FAMILY_ALIAS 归一，
    不做归一就会出现"文档抽出来的族名查不到分位"这种静默失败。
    """
    fams = {r.get("job_family") for r in _profiles() if r.get("job_family") not in (None, "ALL")}
    fams = {f for f in fams if f}
    return frozenset(fams | set(FAMILY_ALIAS) | {canonical_family(f) for f in fams})


def canonical_family(name) -> str:
    """把族名归一到 profiles 里使用的那一套。未登记的原样返回。"""
    if not name:
        return name
    s = str(name).strip()
    return FAMILY_ALIAS.get(s, s)


@lru_cache(maxsize=2)
def _skill_clusters() -> tuple[dict, ...]:
    """技能簇产物（句向量 + KMeans），缺失时返回空，工具层不因此报错。"""
    path = Path(__file__).resolve().parents[2] / "data" / "processed" / "skill_clusters" / "clusters.json"
    return tuple((_read_json(path, {}) or {}).get("clusters") or [])


def _skill_tags(job_family: str) -> dict | None:
    """按族取最近的两个技能簇，只作画像补充标签，不参与任何金额计算。"""
    import re as _re

    _EN_OK = {"ai", "ui", "ml", "nlp", "sql", "go", "js", "h5", "qa", "k8s", "r", "c", "sre"}

    def _kw_ok(k: str) -> bool:
        if _re.search(r"[\u4e00-\u9fa5]", k):
            return len(k) >= 2
        return len(k) >= 4 or k.lower() in _EN_OK

    fam = canonical_family(job_family)
    hits = [c for c in _skill_clusters() if c.get("dominant_family") == fam]
    if not hits:
        return None
    hits.sort(key=lambda c: -int(c.get("size") or 0))
    kws: list[str] = []
    skills: list[str] = []
    for c in hits[:2]:
        for k in c.get("keywords") or []:
            if len(k) >= 2 and k not in kws:
                kws.append(k)
        for s in (c.get("top_skills") or {}):
            if s not in skills:
                skills.append(s)
    return {"clusters": [c.get("cluster") for c in hits[:2]],
            "keywords": [k for k in kws
                         if _kw_ok(k) and not any(k != x and k in x for x in kws)][:8],
            "skills": skills[:8],
            "note": "句向量聚类所得技能标签，只作画像补充，不参与薪资与预算计算"}


def _match_profile(job_family: str, city: str, level: str | None) -> dict | None:
    for r in _profiles():
        if (
            r.get("job_family") == job_family
            and r.get("city") == city
            and (level is None or r.get("level") in (level, "ALL"))
        ):
            return r
    return None


def salary_percentile(job_family: str, city: str, level: str | None = None) -> dict:
    """查某城某族的分位，样本不足时按四级降级。

    data: {p25, p50, p75, sample_size, fallback_level, updated_at}
    fallback_level 如实回传：1 同城同族、2 同城全族、3 同区域、4 全国仅参考。
    绝不把降级结果标成 1，这是计划书明令禁止的。

    level 为可选职级（L1–L4）。指定时会先试该职级格，实测不足则退回 CURRENT/ALL，
    并在 data 里回传 requested_level 与 matched_level——前端据此显示"按 L2 查询，
    该格实测不足，已退回不分职级口径"，不允许悄悄按别的职级出数。
    """
    try:
        if not job_family or not city:
            return tool_err(E_PARAM_MISSING, "job_family 与 city 均为必填")
        if job_family not in _known_families():
            return tool_err(E_PARAM_MISSING,
                            f"未收录的岗位族：{job_family}，请先登记到岗位族词典再查询")
        # 文档/场景/市场三套族名统一后再查，否则"后端开发"永远查不到"后端"的分位
        fam = canonical_family(job_family)
        region = _regions().get(city)
        min_sample = int(cfg("percentile_min_sample", 30))
        level_min = int(cfg("percentile_min_sample_level", 10))
        # 族级 P50（不分职级）：留人/调薪拿它当在岗薪酬基准。
        # 不能拿"本次招聘职级"的 P50 当在岗价——换个招聘职级，在岗调薪跟着变，
        # 降一档招反而多出几十万调薪预算，方案 B 就比 A 还贵。
        fam_row = _match_profile(fam, city, None) if level else None
        family_p50 = float(fam_row["p50"]) if fam_row and fam_row.get("p50") else None

        # 1 同城同族（指定职级时先试该职级，再退到 CURRENT/ALL）
        lv_order = ([level] if level else []) + ["CURRENT", "ALL", None]
        for lv in lv_order:
            row = _match_profile(fam, city, lv)
            # 职级格天然样本小，门槛从 config 取，不再写死 10：
            # 否则选 L2 永远够不到族级 30 条，职级查询就成了摆设。
            thr = level_min if (level and lv == level) else min_sample
            # 系数折算格 sample_size=0，但它确实给出了该职级的定价参考（会带 basis=coefficient、
            # confidence=low）。把它挡掉等于让用户查不到 L1，比显式标注更糟。
            coef_ok = bool(level) and lv == level and row and row.get("basis") == "coefficient"
            if row and (int(row.get("sample_size") or 0) >= thr or coef_ok):
                data = _shape(row)
                if coef_ok:
                    # L1 与 L2 共用一个系数（都是 0.75）时，降一档算不出差价，
                    # 先把 L1 按分档比例拆开，再过多一道单调性护栏
                    data = _split_l1_from_l2(data, fam, city, level)
                    data = _cap_by_upper_level(data, fam, city, level, level_min)
                if level:
                    data["requested_level"] = level
                    data["matched_level"] = row.get("level") or "ALL"
                    data["level_split"] = data["matched_level"] == level
                    if family_p50:
                        data["family_p50"] = family_p50
                    if data["matched_level"] != level:
                        note = data.get("note") or ""
                        data["note"] = (note + "；" if note else "") + \
                            f"请求 {level}，该格实测不足，已退回 {data['matched_level']} 口径"
                return tool_ok(data)
        first = _match_profile(fam, city, None) or _match_profile(fam, city, "ALL")

        # 2 同城全族
        row = _match_profile("ALL", city, None)
        if row and int(row.get("sample_size") or 0) >= min_sample:
            data = _shape(row, fallback=2)
            if level:
                # 该城没做职级切分时，族价里混着 L1–L4，直接当 L2 报价会虚高。
                # 不硬套系数（那等于凭空造价），但必须说清"这个价不分职级"，
                # 否则前端会以为降档能省钱，实际三档同价。
                data["requested_level"] = level
                data["matched_level"] = "ALL"
                data["level_split"] = False
                if family_p50:
                    data["family_p50"] = family_p50
                note = data.get("note") or ""
                data["note"] = (note + "；" if note else "") + \
                    f"{city}未按职级切分，返回族级 P50，不含 {level} 的职级差异；" \
                    f"换职级不会改变报价"
                data["method"] = (data.get("method") or "") + "；未分职级"
            return tool_ok(data)

        # 3 同区域
        if region:
            row = _match_profile(fam, f"REGION:{region}", None)
            if row and int(row.get("sample_size") or 0) >= min_sample:
                return tool_ok(_shape(row, fallback=3))
            # 3.5 区域全族：省级数据只发布了行业整体，没有分岗位族。
            # 这是可用的锚点，但必须写明"未分族"，不许让它看起来像族级样本。
            row = _match_profile("ALL", f"REGION:{region}", None)
            if row:
                data = _shape(row, fallback=3)
                data["note"] = (f"区域「{region}」全族口径，未分岗位族；"
                                "仅作价格锚点，需本地样本校准")
                return tool_ok(data)

        # 4 全国，仅参考。政府统计口径不给样本量，不能拿 sample_size 卡它
        row = _match_profile(fam, "NATIONAL", None)
        if row:
            data = _shape(row, fallback=4)
            data["note"] = "全国口径，仅作参考，不得作为该城定价依据"
            return tool_ok(data)

        if first:
            # 有数但样本始终不够，如实回传并标记，不用 1004 掩盖
            data = _shape(first)
            data["note"] = f"样本仅 {first.get('sample_size')} 条，低于阈值 {min_sample}，结论不可靠"
            return tool_ok(data)
        return tool_err(E_SAMPLE_INSUFFICIENT, f"「{city}·{job_family}」无可用分位，四级降级全部落空")
    except Exception as exc:  # noqa: BLE001
        return tool_err(E_SAMPLE_INSUFFICIENT, f"分位查询失败：{exc}")


_LV_ORDER = {"L1": 1, "L2": 2, "L3": 3, "L4": 4}


def _split_l1_from_l2(data: dict, fam: str, city: str, level: str) -> dict:
    """L1 折算价与 L2 折算价相等时，按分档比例把 L1 拆下来。

    职级系数表里 L1 与 L2 都是 0.75（data_dict 的既定口径），于是同一城同一族
    查 L1 与查 L2 拿到同一个 P50——"降一档招"一分钱不省，方案 B 与方案 A 同额。
    这里只在"两条系数格算出同一个价"时动手：L1 = L2 折算价 × level_coef_l1_discount。
    实测格、以及本来就有独立系数的城市，一律不碰。
    """
    if str(level).upper() != "L1" or data.get("basis") != "coefficient":
        return data
    p50 = data.get("p50")
    if not p50:
        return data
    row_l2 = _match_profile(fam, city, "L2")
    if not row_l2 or row_l2.get("basis") != "coefficient" or not row_l2.get("p50"):
        return data
    if abs(float(row_l2["p50"]) - float(p50)) > 1e-6:
        return data   # L1 本来就有独立系数，不再二次打折
    disc = float(cfg("level_coef_l1_discount", 0.82) or 0.82)
    for k in ("p25", "p50", "p75"):
        if data.get(k):
            data[k] = round(float(data[k]) * disc, 1)
    data["method"] = (f"{data.get('method') or ''}"
                      f"；L1 与 L2 共用职级系数 0.75，按 L1 分档比例 {disc:g} 下调")
    note = data.get("note") or ""
    data["note"] = (note + "；" if note else "") + \
        f"L1 无独立实测与独立系数，价格按 L2 折算价 × {disc:g} 估算，仅作参考"
    data["level_adjust"] = {"from": "L2", "to": "L1", "ratio": disc,
                            "why": "L1 与 L2 共用职级系数，按分档比例拆分"}
    return data


def _cap_by_upper_level(data: dict, fam: str, city: str, level: str,
                        level_min: int) -> dict:
    """职级单调性护栏：折算价不得高于「更高职级实测 P50 × cap_ratio」。

    系数折算 = 族 P50（各级混合）× 职级系数。族里 L3/L4 占比高时族 P50 被拉高，
    乘 0.9 以下仍可能超过 L2 的实测价——厦门后端 L1 折算 15.6 万 > L2 实测 12.3 万，
    于是"降一档招"算出来比原计划贵 9.6 万，方案对比直接失真。
    这里用上级实测价封顶，只动折算格，实测格一律不碰。
    """
    cur = _LV_ORDER.get(str(level).upper())
    p50 = data.get("p50")
    if not cur or not p50:
        return data
    cap_ratio = float(cfg("percentile_level_cap_ratio", 0.9) or 0.9)
    upper_level = upper_p50 = None
    for nxt in range(cur + 1, 5):
        row = _match_profile(fam, city, f"L{nxt}")
        if (row and row.get("basis") == "measured"
                and int(row.get("sample_size") or 0) >= level_min and row.get("p50")):
            upper_level, upper_p50 = f"L{nxt}", float(row["p50"])
            break
    if not upper_level or float(p50) <= upper_p50 * cap_ratio:
        return data
    cap = round(upper_p50 * cap_ratio, 1)
    ratio = cap / float(p50)
    for k in ("p25", "p75"):
        if data.get(k):
            data[k] = round(float(data[k]) * ratio, 1)
    data["p50_raw_coefficient"] = p50
    data["p50"] = cap
    data["cap_by_upper"] = {"level": upper_level, "p50": upper_p50, "ratio": cap_ratio}
    data["method"] = (f"{data.get('method') or ''}"
                      f"；职级单调性修正：按 {upper_level} 实测 P50 {upper_p50:g} 万 × "
                      f"{cap_ratio:g} 封顶（原折算 {float(p50):g} 万）")
    note = data.get("note") or ""
    data["note"] = (note + "；" if note else "") + \
        f"折算价高于 {upper_level} 实测价，已按 {cap} 万封顶"
    return data


def _as_level(value) -> int:
    """fallback_level 只认 1-4 的整数。外部数据常写成 "L1"，不转就会拼出 "LL1"、
    或者让前端按整数取文案时取到"口径未知"。"""
    if value is None:
        return 1
    if isinstance(value, bool):
        return 1
    if isinstance(value, (int, float)):
        return max(1, min(4, int(value)))
    text = str(value).strip().lstrip("L").lstrip("l")
    return max(1, min(4, int(text))) if text.isdigit() else 1


def _shape(row: dict, fallback: int | None = None) -> dict:
    """契约六字段在前、顺序不变；以下为追加字段（计划书 5.9.2 允许只追加）。

    n_eff   时间加权后的有效样本量（Kish）。sample_size 是原始条数，
            n_eff 才是分位可信度，两者一起给才看得出"条数够但加权掉下去"的情况。
    basis   measured / coefficient / provincial_anchor / national_anchor，
            标明这个数是实测还是推导，前端在依据抽屉里要照原样显示。
    method  一句话说明怎么算出来的，直接进依据链。
    """
    data = {
        "p25": row.get("p25"),
        "p50": row.get("p50"),
        "p75": row.get("p75"),
        "sample_size": row.get("sample_size"),
        "fallback_level": fallback if fallback is not None else _as_level(row.get("fallback_level")),
        "updated_at": row.get("updated_at"),
        # ---- 追加字段，不得前移 ----
        "n_eff": row.get("n_eff"),
        "basis": row.get("basis"),
        "method": row.get("method"),
        # era: current=当期实测；mixed=当期不足 30 条、并入 2017–2019 历史批并已标注
        "era": row.get("era") or "current",
        "mixed_era": bool(row.get("mixed_era")),
    }
    if row.get("note"):
        data["note"] = row["note"]
    # 有效样本分级标注：数字保留，但必须让调用方知道这一格能不能拿来报价
    thr = int(cfg("percentile_min_sample", 30))
    n_eff = row.get("n_eff")
    if isinstance(n_eff, (int, float)) and data.get("fallback_level") == 1 and not data.get("note"):
        if n_eff < 10:
            data["note"] = (f"有效样本仅 {n_eff} 条，属参考级：不建议直接据此报价，"
                            f"应改用上一级城市或族口径并说明")
        elif n_eff < thr:
            data["note"] = (f"有效样本 {n_eff} 条，低于 {thr} 条门槛：按计划书口径该格应降一级，"
                            f"这里保留实测数字并显式标注，不静默当标准口径")
    return data


# --------------------------------------------------------------------------
# 3. attrition_risk
# --------------------------------------------------------------------------
def attrition_risk(profile: dict) -> dict:
    """按企业实际离职率校准后的风险分档。

    data: {tiers:[{job_family, risk_level, headcount}], calibration:{r_real, b, source}}
    风险只给三档排序，不给百分比（IBM 是外部样本，只能提供特征先验）。
    """
    try:
        if not isinstance(profile, dict) or not profile:
            return tool_err(E_PARAM_MISSING, "profile 不能为空")

        headcount_by_family = profile.get("headcount_by_family") or {}
        if not headcount_by_family:
            return tool_err(E_PARAM_MISSING, "profile 缺少 headcount_by_family（各岗位族在岗人数）")

        prior = _risk_prior()
        base = float(_calibration().get("base_rate")
                     or (cfg("risk", {}) or {}).get("industry_baseline") or 0.1612)
        r_real = profile.get("r_real")
        self_reported = [str(x) for x in (profile.get("turnover_by_family") or [])]

        if r_real is None:
            # 计划书红线：企业文档没写离职人数时，不能拿 IBM 的 16.12% 当客户基线。
            # 改用同城同规模的行业估算值，标为"行业基线"，并把输出降一级：
            # 只给高/中/低分档与排序，不给比例数字，人数只留给预算测算用。
            calibrated = False
            b = 1.0
            source = f"行业基线 {base:.2%}（同城同规模估算，非企业实际）"
        else:
            calibrated = True
            r_real = float(r_real)
            if r_real <= 0:
                return tool_err(E_PARAM_MISSING, "r_real 必须为正数")
            b = round(r_real / base, 4)
            source = "企业实际离职率 / IBM 基准，只调水平不改排序"

        tiers = []
        for family, head in headcount_by_family.items():
            # 先验表用短名入库，进来的是文档里的写法，取先验前必须归一；
            # 但 tiers 里的 job_family 保持调用方传入的原名，否则上游按原名取分位会取空
            key = canonical_family(family)
            score = float(prior.get(key, prior.get("_default", 0.5)))
            # 企业填报的近 12 个月流失族是实测证据，权重高于外部先验：
            # 先验决定基础排序，实测只对它命中的族上浮，且单独标注来源
            measured = family in self_reported or key in self_reported
            if measured:
                score = min(1.0, score * 1.35)
            level = "高" if score >= 0.66 else ("中" if score >= 0.33 else "低")
            tiers.append({
                "job_family": family,
                "risk_level": level,
                "headcount": int(head),
                "risk_score": round(score, 3),
                "basis": "企业填报流失族 + 先验" if measured else "先验",
            })
        tiers.sort(key=lambda t: t["risk_score"], reverse=True)

        # b 的真正去处：把"族级相对倾向"折算成"这家企业一年大概走多少人"。
        # 先验只回答"谁比谁更容易走"（排序），b 回答"整体一年走多少"（水平）。
        # 所以这里归一化到均值 = r_level，族间比值不变、三档判定也不动，
        # 只有新增的 expected_leavers 会随 b 变化——这才是"只调水平不改排序"。
        r_level = r_real if r_real is not None else base
        # 执行结果回流：预测 12.3 人 / 实际 9 人这类对照会把总量系数 k 拉低，
        # 只改"一年大概走多少人"，不动族间排序，也不改企业自报口径本身
        k_local = calibration.risk_k()
        k_n = int(((calibration.load().get("risk") or {}).get("n") or 0))
        if k_n and k_local != 1.0:
            r_level = r_level * k_local
        # 按在岗人数加权守恒：Σ(head_i × p_i) 必须精确等于 r_level × 总在岗，
        # 否则"企业口径 8.5%"和"预计流失 20.8%"会自相矛盾，这种数一被追问就站不住。
        head_total = sum(t["headcount"] for t in tiers)
        w_sum = sum(t["headcount"] * t["risk_score"] for t in tiers)
        k = (r_level * head_total / w_sum) if w_sum else 0.0
        for t in tiers:
            p = t["risk_score"] * k
            t["p_annual"] = round(p, 4)
            t["expected_leavers"] = round(t["headcount"] * p, 1)
        expected_total = round(sum(t["headcount"] * t["p_annual"] for t in tiers), 1)

        return tool_ok({
            "tiers": tiers,
            "calibration": {"r_real": r_real, "b": b, "source": source, "calibrated": calibrated,
                            "r_base": round(base, 4), "r_level_used": round(r_level, 4),
                            "k_local": round(k_local, 4), "k_local_n": k_n,
                            "expected_total_leavers": expected_total,
                            # 下面四个字段是"这条风险到底算企业实测还是行业基线"的开关，
                            # 页面与导出按 percent_display 决定是否出现比例/人数这类承诺性数字
                            "basis": "company_actual" if calibrated else "industry_baseline",
                            "confidence": "中" if calibrated else "低",
                            # 是否允许对外出现比例/人数承诺；行业基线默认不给（config 可关掉这条保护）
                            "percent_display": (True if calibrated else
                                                bool((cfg("risk", {}) or {}).get(
                                                    "percent_display_when_baseline", False))),
                            "notice": (None if calibrated else
                                       "未获企业实际离职数据，风险判断仅基于同城同规模行业基线，"
                                       "置信度低；预计流失人数仅用于预算测算，不作承诺")},
            "disclaimer": "风险分档仅作排序与干预优先级，不代表具体离职概率",
        })
    except Exception as exc:  # noqa: BLE001
        return tool_err(E_PARAM_MISSING, f"风险测算失败：{exc}")


# --------------------------------------------------------------------------
# 4. budget_calc
# --------------------------------------------------------------------------
WAN = 10000.0


def _as_yuan(value, converted: list[str], label: str) -> float:
    """金额统一换算到元。

    分位表（profiles.json）里 p25/p50/p75 的单位是万元/年，而 budget_calc 的
    budget 与 band_max 单位是元。两套口径直接相乘会把招聘成本算小四个数量级。
    规则：传入值小于 1000 一律按万元处理并换算，同时记入 converted 由调用方回传，
    不做静默转换——前端要能看到"这个数被换过单位"。
    """
    f = float(value)
    if 0 < f < 1000:
        converted.append(f"{label}={f} 按万元口径换算为 {f * WAN:.0f} 元")
        return f * WAN
    return f


def budget_calc(items: list[dict], budget: float) -> dict:
    """按成本四项算总成本与结余，并做薪酬带宽倒挂检查。

    items 每项必须带 type，取值与成本口径见计划书表 8：
      recruit            新招成本 = 年薪(缺省取同城同族 P50) × 人数 × (1+招聘管理系数)
      retain_adjust      留人调薪 = 在岗年薪 × 涨幅(须在 raise_bands 内) × 覆盖人数
      retain_nonmonetary 非货币干预 = 培训人均 × 人数；或 mode=transfer 按月薪 × 适应月数
    budget 单位为元。返回 data 含 band_check：
      每项 {"item_index","job_family","offer","band_max","over_band","cap_suggestion"}
    薪酬带宽缺失时 band_check 如实给 null 并说明无法检查，绝不假装合规。
    """
    try:
        if items is None or budget is None:
            return tool_err(E_PARAM_MISSING, "items 与 budget 均为必填")
        if not isinstance(items, list) or not items:
            return tool_err(E_PARAM_MISSING, "items 必须是非空数组")
        budget = float(budget)
        if budget <= 0:
            return tool_err(E_PARAM_MISSING, "budget 必须为正数（单位：元）")

        overhead = float(cfg("recruit_overhead_ratio", 0.25))
        bands = [float(x) for x in cfg("raise_bands", [0.05, 0.10, 0.15])]
        train_range = cfg("retain_training_per_capita", [3000, 8000])
        adapt_months = float(cfg("transfer_adaptation_months", 1))

        recruit_cost = retain_noncash = adjust_cost = 0.0
        band_check: list[dict] = []
        unresolved: list[str] = []
        converted: list[str] = []

        for idx, item in enumerate(items):
            t = (item or {}).get("type")
            if t == "recruit":
                head = int(item.get("headcount") or 0)
                if head <= 0:
                    return tool_err(E_PARAM_MISSING, f"items[{idx}] recruit 的 headcount 必须为正整数")
                salary = item.get("offer_salary_year")
                if salary is None:
                    res = salary_percentile(item.get("job_family"), item.get("city"))
                    if not res["ok"]:
                        unresolved.append(f"items[{idx}] 取不到 P50，未计入成本")
                        band_check.append({"item_index": idx, "job_family": item.get("job_family"),
                                           "offer": None, "band_max": item.get("band_max"),
                                           "over_band": None, "cap_suggestion": None,
                                           "note": "缺市场分位或薪酬带宽，无法检查倒挂"})
                        continue
                    # 分位表的 P50 是万元/年，这里必须换成元再进成本
                    salary = _as_yuan(res["data"]["p50"], converted, f"items[{idx}].P50")
                else:
                    salary = _as_yuan(salary, converted, f"items[{idx}].offer_salary_year")
                salary = float(salary)
                recruit_cost += salary * head * (1 + overhead)
                band_max = item.get("band_max")
                if band_max is None:
                    band_check.append({"item_index": idx, "job_family": item.get("job_family"),
                                       "offer": salary, "band_max": None, "over_band": None,
                                       "cap_suggestion": None,
                                       "note": "企业未提供薪酬带宽，需向用户追问"})
                else:
                    band_max = _as_yuan(band_max, converted, f"items[{idx}].band_max")
                    over = salary > band_max
                    band_check.append({"item_index": idx, "job_family": item.get("job_family"),
                                       "offer": salary, "band_max": band_max, "over_band": over,
                                       "cap_suggestion": band_max if over else None,
                                       "note": "报价超带宽上限，需下调或申请特批" if over else "在带宽内"})

            elif t == "retain_adjust":
                head = int(item.get("headcount") or 0)
                salary = float(item.get("current_salary_year") or 0)
                ratio = float(item.get("raise_ratio") or 0)
                if head <= 0 or salary <= 0:
                    return tool_err(E_PARAM_MISSING, f"items[{idx}] retain_adjust 缺 headcount 或在岗年薪")
                if not any(abs(ratio - b) < 1e-9 for b in bands):
                    return tool_err(E_PARAM_MISSING,
                                    f"items[{idx}] 涨幅 {ratio} 不在允许档位 {bands} 内")
                adjust_cost += salary * ratio * head

            elif t == "retain_nonmonetary":
                head = int(item.get("headcount") or 0)
                if head <= 0:
                    return tool_err(E_PARAM_MISSING, f"items[{idx}] retain_nonmonetary 缺 headcount")
                if item.get("mode") == "transfer":
                    salary = float(item.get("salary_year") or 0)
                    if salary <= 0:
                        return tool_err(E_PARAM_MISSING, f"items[{idx}] transfer 模式缺 salary_year")
                    retain_noncash += salary * adapt_months * head
                else:
                    per = float(item.get("per_capita") or 0) or float(train_range[0])
                    if not (float(train_range[0]) <= per <= float(train_range[1])):
                        return tool_err(E_PARAM_MISSING,
                                        f"items[{idx}] 培训人均 {per} 超出区间 {train_range}")
                    retain_noncash += per * head
            else:
                return tool_err(E_PARAM_MISSING, f"items[{idx}] 未知 type：{t}")

        total = recruit_cost + retain_noncash + adjust_cost
        margin = round(budget - total, 2)
        payload = {
            "recruit_cost": round(recruit_cost, 2),
            "retain_cost": round(retain_noncash, 2),
            "adjust_cost": round(adjust_cost, 2),
            "total": round(total, 2),
            "margin": margin,
            "compliant": total <= budget,
            "band_check": band_check,
            "unit": "CNY",
            "unresolved": unresolved,
            # 追加字段：替换成本只作对照，不进 total
            "replace_proxy": round(total * float(cfg("replace_cost_ratio", 0.25)), 2),
            "replace_proxy_note": "按总成本×25%折算的估算值，非净收益，未扣政策执行成本",
            # 追加字段：单位换算留痕。空数组表示入参本来就是元
            "unit_converted": converted,
        }
        return tool_ok(payload)
    except Exception as exc:  # noqa: BLE001
        return tool_err(E_PARAM_MISSING, f"预算测算失败：{exc}")


# --------------------------------------------------------------------------
# 5. retrieve_policy
# --------------------------------------------------------------------------
def _doc_text(d: dict) -> str:
    """检索索引文本 = 条款号 + 项目标注词 + 正文。

    tags 是入库时人工打的场景词（如"押金""社保登记"），不是法条原文，
    只参与召回、不进返回体——否则口语化提问捞不到长条文（长文本 TF-IDF 被摊薄）。
    """
    tags = d.get("tags") or []
    tag_s = " ".join(str(t) for t in tags) if isinstance(tags, (list, tuple)) else str(tags)
    return f"{d.get('section') or ''} {tag_s} {d.get('text') or ''}".strip()


def _tfidf_scores(query: str, docs: tuple[dict, ...]) -> list[float] | None:
    """字符 n-gram 的 TF-IDF 余弦相似度。中文不分词也能用，比逐字重合稳。
    依赖缺失（部署机没装 sklearn）时返回 None，由调用方退回字符重合打分。"""
    try:
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.metrics.pairwise import cosine_similarity
    except Exception:  # noqa: BLE001
        return None
    try:
        # 章节名也进索引：政策条目正文常写"带宽上限"，标题才是"薪酬带宽管理"
        texts = [_doc_text(d) for d in docs] + [query]
        vec = TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 3), min_df=1)
        mat = vec.fit_transform(texts)
        return [float(x) for x in cosine_similarity(mat[-1], mat[:-1]).ravel()]
    except Exception:  # noqa: BLE001
        return None


def _terms_of(q: str) -> list[str]:
    import re
    return [t for t in re.split(r"[\s,，、/·]+", q) if len(t) >= 2]


def _coverage(terms: list[str], text: str) -> float:
    """查询词逐个命中率。TF-IDF 排序会把"福州"这种高频地名抬得过高，
    用词覆盖压一压，制度类查询才捞得到条文。

    无分隔符的长句（"入职后多久办社保"）按二字片段算部分命中，
    否则整串不可能出现在条文里，覆盖率恒为 0，法条永远排在口径条目后面。
    """
    if not terms:
        return 0.0
    scores = []
    for t in terms:
        if t in text:
            scores.append(1.0)
        elif len(t) > 4:
            grams = [t[i : i + 2] for i in range(len(t) - 1)]
            scores.append(sum(1 for g in grams if g in text) / max(len(grams), 1))
        else:
            scores.append(0.0)
    return sum(scores) / len(terms)


def retrieve_policy(query: str, top_k: int = 3) -> dict:
    """检索知识库，返回带来源定位的原文片段。

    R4-10 起库内不再只有政策：市场实测分位、口径说明、风险先验、图像通道结论都在里面，
    所以同一次检索既能捞到"制度怎么规定"，也能捞到"本地数据是多少"。
    """
    try:
        if not query:
            return tool_err(E_PARAM_MISSING, "query 不能为空")
        top_k = int(top_k or 3)
        q = str(query)
        docs = _kb()
        if not docs:
            return tool_err(E_SAMPLE_INSUFFICIENT, "知识库为空")

        tf = _tfidf_scores(q, docs)
        terms = _terms_of(q)
        scored = []
        if tf is not None:
            for s, d in zip(tf, docs):
                text = _doc_text(d)
                cov = _coverage(terms, text)
                mixed = 0.6 * s + 0.4 * cov
                if mixed > 0.02:
                    scored.append((mixed, d))
        if not scored:  # 向量不可用或全零：退回字符重合
            for d in docs:
                text = str(d.get("text") or "")
                score = sum(1 for ch in set(q) if ch in text) / max(len(set(q)), 1)
                if score > 0:
                    scored.append((score, d))
        if not scored:
            return tool_err(E_SAMPLE_INSUFFICIENT, f"知识库未命中：{query}")

        scored.sort(key=lambda x: x[0], reverse=True)
        snippets = [
            {
                "snippet_id": d.get("kb_id") or d.get("snippet_id"),
                "source": d.get("source"),
                "text": d.get("text"),
                "source_type": d.get("source"),
                "locator": d.get("section") or "",
                # 追加：让前端能区分"制度条文"与"数据事实"，旧字段一个没动
                "kind": d.get("kind") or "policy",
                # 溯源三件套：原文出处 URL、定位说明、是否构造占位（新库应全为 false）
                "origin": d.get("origin") or "",
                "source_locator": d.get("source_locator") or "",
                "is_mock": bool(d.get("is_mock")),
                "score": round(float(s), 4),
            }
            for s, d in scored[:top_k]
        ]
        return tool_ok({"snippets": snippets, "kb_size": len(docs)})
    except Exception as exc:  # noqa: BLE001
        return tool_err(E_SAMPLE_INSUFFICIENT, f"知识库检索失败：{exc}")


# --------------------------------------------------------------------------
# 6. company_benchmark —— 同城同规模上市公司对标（R3-6 第一段）
# --------------------------------------------------------------------------
PROC_DIR = Path(__file__).resolve().parents[2] / "data" / "processed"
REAL_DIR = Path(__file__).resolve().parents[2] / "data" / "real"


@lru_cache(maxsize=4)
def _companies() -> tuple[dict, ...]:
    d = _read_json(REAL_DIR / "companies_full.json", {})
    return tuple(d.get("companies", []))


def company_benchmark(city: str, employees: float, top_k: int = 5) -> dict:
    """同城同规模公司对标。规模带 = 本企业员工数的 0.5–2.0 倍。

    不足 2 家时放宽到同城全部并置 relaxed=True。福州本地四家上市公司最少 1,672 人，
    120 人规模的本地科技企业本来就找不到可直接类比的对象——这是数据结构问题，
    必须显式声明，不能拿 1 万人公司的人均数冒充"同规模可比"。
    """
    try:
        if not city or not employees:
            return tool_err(E_PARAM_MISSING, "city 与 employees 均为必填")
        emp = float(employees)
        lo, hi = emp * 0.5, emp * 2.0
        pool = [c for c in _companies() if c.get("city_hq") == city and c.get("employees")]
        matched = [c for c in pool if lo <= float(c["employees"]) <= hi]
        relaxed = len(matched) < 2
        if relaxed:
            matched = pool
        matched.sort(key=lambda c: abs(float(c["employees"]) - emp))
        items = []
        for c in matched[:top_k]:
            ratio = round(float(c["employees"]) / emp, 2) if emp else None
            yr = c.get("year")
            try:  # companies_full 里年度是字符串，统一成整数，免得下游当字符串排序/做减法
                yr = int(str(yr)) if yr not in (None, "") else None
            except (TypeError, ValueError):
                yr = None
            items.append({
                "name": c.get("name"), "stock_code": c.get("stock_code"),
                "employees": int(float(c["employees"])),
                "scale_ratio": ratio,
                "avg_pay_wan": c.get("avg_pay") or None,
                "rev_per_head_wan": c.get("rev_per_head") or None,
                "rd_ratio": c.get("rd_ratio") or None,
                "year": yr,
                "provenance": c.get("provenance", {}),
            })
        return tool_ok({
            "city": city, "employees": emp, "band": [lo, hi],
            "relaxed": relaxed, "companies": items,
            "note": ("同城无同规模可比对象，已放宽到同城全部上市公司，规模差异见 scale_ratio，"
                     "不可直接当同规模结论使用" if relaxed else "同规模同城可比"),
        })
    except Exception as exc:  # noqa: BLE001
        return tool_err(E_SAMPLE_INSUFFICIENT, f"公司对标失败：{exc}")


# --------------------------------------------------------------------------
# 7. industry_wage_trend —— 行业工资趋势（R3-6 第三段）
# --------------------------------------------------------------------------
@lru_cache(maxsize=4)
def _industry_wage() -> tuple[dict, ...]:
    import csv as _csv
    p = PROC_DIR / "r3_industry_wage.csv"
    if not p.exists():
        return ()
    with p.open(encoding="utf-8-sig") as f:
        return tuple(_csv.DictReader(f))


IT_INDUSTRY = "信息传输、软件和信息技术服务业"


def industry_wage_trend(industry: str = IT_INDUSTRY, region: str = "福建省") -> dict:
    """行业年平均工资趋势。按单位类型分列：城镇非私营 / 城镇私营 / 规模以上。

    数据为省统计局公告页的原文数值，growth_rate_pub 是页面公布的，growth_rate_calc 是复算的，
    两者差值 gap_to_calc 一并返回，下游可直接看出这条数是否可信。
    """
    try:
        rows = [r for r in _industry_wage()
                if r.get("industry") == industry and r.get("region") == region]
        if not rows:
            return tool_err(E_SAMPLE_INSUFFICIENT, f"未收录该行业工资：{industry}")
        # 三层：单位类型 → 岗位类别（规模以上才有分岗位数据）→ 年份序列
        by_unit: dict[str, dict[str, list]] = {}
        for r in rows:
            pc = r.get("post_category") or "全部"
            by_unit.setdefault(r["unit_type"], {}).setdefault(pc, []).append({
                "year": int(r["year"]),
                "avg_wage": float(r["avg_wage"]) if r["avg_wage"] else None,
                "prev_year_wage": float(r["prev_year_wage"]) if r["prev_year_wage"] else None,
                "growth_rate_pub": float(r["growth_rate_pub"]) if r["growth_rate_pub"] else None,
                "growth_rate_calc": float(r["growth_rate_calc"]) if r["growth_rate_calc"] else None,
                "gap_to_calc": float(r["gap_to_calc"]) if r["gap_to_calc"] else None,
                "check_pass": r["check_pass"],
            })
        for cats in by_unit.values():
            for v in cats.values():
                v.sort(key=lambda x: x["year"])
        return tool_ok({
            "industry": industry, "region": region, "series": by_unit,
            "unit": "元/年", "caliber": "年平均工资（税前，含单位缴纳部分之外的应付职工薪酬）",
            "source": "福建省统计局年度公告页",
        })
    except Exception as exc:  # noqa: BLE001
        return tool_err(E_SAMPLE_INSUFFICIENT, f"行业工资查询失败：{exc}")


# --------------------------------------------------------------------------
# 8. cells_overview —— 24 格定档矩阵（六城 × 四族，含降级路径）
# --------------------------------------------------------------------------
@lru_cache(maxsize=4)
def _cells() -> tuple[dict, ...]:
    import csv as _csv
    p = PROC_DIR / "r3_24cells.csv"
    if not p.exists():
        return ()
    with p.open(encoding="utf-8-sig") as f:
        return tuple(_csv.DictReader(f))


def cells_overview(city: str | None = None) -> dict:
    """六城 × 后端/前端/算法/测试运维 的 24 格定档。

    每格回传 p25/p50/p75、原始与有效样本、fallback_level 与 fallback_path（L1 / L1→L2 …）。
    path 是"这一格经过几次降级才凑够样本"的完整链路，比一个级别数字更能说明可信度——
    前端必须把路径画出来，不能只显示 L1 就让人以为全是实测。
    """
    try:
        rows = list(_cells())
        if not rows:
            return tool_err(E_SAMPLE_INSUFFICIENT, "24 格定档表未生成，请先运行 build_24cells.py")
        if city:
            rows = [r for r in rows if r.get("city") == city]
            if not rows:
                return tool_err(E_SAMPLE_INSUFFICIENT, f"未收录该城市的定档：{city}")
        items = []
        for r in rows:
            def _f(k):
                try:
                    return float(r[k]) if r.get(k) not in ("", None) else None
                except (TypeError, ValueError):
                    return None
            items.append({
                "city": r.get("city"), "job_family": r.get("job_family"),
                "p25": _f("p25"), "p50": _f("p50"), "p75": _f("p75"),
                "sample_size": int(float(r["n"])) if r.get("n") not in ("", None) else 0,
                "n_eff": _f("n_eff"),
                "fallback_level": _as_level(r.get("fallback_level")),
                "fallback_path": r.get("fallback_path") or f"L{_as_level(r.get('fallback_level'))}",
                "downgrade_reason": r.get("downgrade_reason") or "",
            })
        cities, families = [], []
        for it in items:
            if it["city"] not in cities:
                cities.append(it["city"])
            if it["job_family"] not in families:
                families.append(it["job_family"])
        return tool_ok({"cells": len(items), "cities": cities, "families": families,
                        "rows": items, "unit": "万元/年"})
    except Exception as exc:  # noqa: BLE001
        return tool_err(E_SAMPLE_INSUFFICIENT, f"24 格查询失败：{exc}")


TOOLS = {
    "query_job_market": query_job_market,
    "salary_percentile": salary_percentile,
    "attrition_risk": attrition_risk,
    "budget_calc": budget_calc,
    "retrieve_policy": retrieve_policy,
    "company_benchmark": company_benchmark,
    "industry_wage_trend": industry_wage_trend,
    "cells_overview": cells_overview,
}
