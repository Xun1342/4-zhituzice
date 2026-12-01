"""质量报告：按计划书 R3-5 的五个必查数值算，不写"良好"这类形容词。

2026-11-26 修订（对齐 R3 口径卡）：
质量指标必须**分域**报，否则会和 R3 的 99.51%/0.11% 打架——两个数都对，只是分母不同。
  · full_table            全表 9,301 条，回答"采集面有多脏"
  · contract_it           七族 + 年包有效 + 0<x≤200 万，回答"能进分位计算的样本有多干净"
  · contract_it_current   在上者中剔除智联 2017–2019 历史批，回答"当期口径有多干净"

五指标定义：
- 字段完整率：关键五字段（job_title/job_family/city/salary_year/url）逐条非空，取平均
- 城市完整率：city 非空占比
- 薪资可解析率：salary_raw 非空的行里，salary_year 能算出数的占比
- 重复率：company+job_title+city+salary_raw 拼串 md5，重复条数 / 总条数
- 异常值：salary_year <3 或 >300（核对线）、salary_min > salary_max、work_year >40
"""
import hashlib
import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "data" / "raw" / "r2" / "r2_jobs_merged_v5.csv"
OUT_DIR = ROOT / "data" / "processed"
OUT_DIR.mkdir(parents=True, exist_ok=True)

KEY_COLS = ["job_title", "job_family", "city", "salary_year", "url"]
FAMS = ["后端", "前端", "算法", "数据", "测试运维", "产品运营", "设计"]
HIST_SRC = "zhilian_tianchi"
ENR = ROOT / "data" / "raw" / "r2" / "r2_enriched_v5.csv"
IT = ("计算机软件", "互联网", "IT服务", "计算机硬件", "电子商务", "电子/半导体",
      "通信设备", "科技金融", "人工智能", "大数据", "云计算", "信息安全")


GLOBAL_BAND = (3.0, 300.0)      # 全局回退线（万元/年）
CITY_MIN_N = 30                  # 城市样本低于此数不单独设线


def city_bands(df: pd.DataFrame) -> dict:
    """按城市分层定异常线：下限 = 本城 P5 × 0.6，上限 = 本城 P95 × 4。
    固定 3 万的下限会把福州大量 4–6k 月薪的正常岗位误判成异常，分层后更贴合本地分布。"""
    bands = {}
    for city, g in df.groupby("city"):
        s = pd.to_numeric(g["salary_year"], errors="coerce").dropna()
        if len(s) >= CITY_MIN_N:
            bands[city] = (round(max(1.0, s.quantile(0.05) * 0.6), 2),
                           round(s.quantile(0.95) * 4, 2), int(len(s)))
    return bands


def metrics_of(df: pd.DataFrame, bands: dict | None = None) -> dict:
    n = len(df)
    if n == 0:
        return {"rows": 0}
    field_rates = {c: round(float(df[c].notna().mean()), 4) for c in KEY_COLS}
    field_ok = round(sum(field_rates.values()) / len(field_rates), 4)

    has_raw = df["salary_raw"].notna()
    salary_parse = round(float(df.loc[has_raw, "salary_year"].notna().mean()), 4) if has_raw.any() else 0.0

    key = (df["company"].fillna("") + "|" + df["job_title"].fillna("") + "|"
           + df["city"].fillna("") + "|" + df["salary_raw"].fillna(""))
    digest = key.map(lambda s: hashlib.md5(s.encode("utf-8")).hexdigest())
    dup_rate = round(float(digest.duplicated().mean()), 4)

    sy = pd.to_numeric(df["salary_year"], errors="coerce")
    smin = pd.to_numeric(df["salary_min"], errors="coerce")
    smax = pd.to_numeric(df["salary_max"], errors="coerce")
    wy = pd.to_numeric(df["work_year"], errors="coerce")

    b = bands or {}
    low_flag = (sy < GLOBAL_BAND[0]).fillna(False)
    high_flag = (sy > GLOBAL_BAND[1]).fillna(False)
    # 反证：若沿用 R3 的 6 万/年下限，会把多少条真实低薪岗位误判为异常
    alt_low = (sy < 6).fillna(False)
    outlier = low_flag | high_flag | (smin > smax) | (wy > 40)
    outlier_n = int(outlier.fillna(False).sum())
    breakdown = {
        "薪资低于 3 万/年": int(low_flag.sum()),
        "薪资高于 300 万/年": int(high_flag.sum()),
        "薪资区间下界大于上界": int((smin > smax).fillna(False).sum()),
        "工作年限大于 40 年": int((wy > 40).fillna(False).sum()),
    }
    return {
        "rows": n,
        "metrics": {
            "字段完整率": field_ok,
            "城市完整率": round(float(df["city"].notna().mean()), 4),
            "薪资可解析率": salary_parse,
            "重复率": dup_rate,
            "异常值条数": outlier_n,
        },
        "detail": {"field_rates": field_rates, "salary_raw_rows": int(has_raw.sum()),
                   "dup_rows": int(digest.duplicated().sum()), "outlier_breakdown": breakdown,
                   "city_band_reference": {c: list(v[:2]) for c, v in b.items()},
                   "counterfactual_6wan_lower_bound": int(alt_low.sum()),
                   "counterfactual_note": "分层硬线（P5×0.6）实测会把 3–7 万的真实岗位误判，故判定仍用绝对线，"
                                          "分位带只作参考；此处给出 6 万下限的反证条数。"},
    }


def run() -> dict:
    df = pd.read_csv(SRC, low_memory=False)
    sy = pd.to_numeric(df["salary_year"], errors="coerce")

    # 行业过滤必须与 build_profiles.py 同一条线，否则画像说 1,382、质检说 2,189，评审一问就穿
    enr = pd.read_csv(ENR, low_memory=False)
    ind = dict(zip(enr["job_id"], enr["industry"].fillna("")))
    df["_industry"] = df["job_id"].map(ind).fillna("")
    it_mask = df["_industry"].apply(lambda k: any(w in k for w in IT) if k else True)

    contract = df[df["job_family"].isin(FAMS) & sy.notna() & (sy > 0) & (sy <= 200) & it_mask]
    contract_cur = contract[contract["source"] != HIST_SRC]

    full = metrics_of(df)
    it = metrics_of(contract, city_bands(contract))
    it_cur = metrics_of(contract_cur, city_bands(contract_cur))

    by_source = []
    for src, g in df.groupby("source"):
        gs = pd.to_numeric(g["salary_year"], errors="coerce")
        by_source.append({
            "source": src, "rows": int(len(g)),
            "salary_parse_rate": round(float(gs.notna().mean()), 4),
            "city_rate": round(float(g["city"].notna().mean()), 4),
            "median_salary_year": round(float(gs.median()), 2) if gs.notna().any() else None,
            "era": "historical" if src == HIST_SRC else "current",
        })

    rep = {
        "generated_at": pd.Timestamp.now().strftime("%Y-%m-%dT%H:%M:%S+08:00"),
        "source_file": str(SRC.relative_to(ROOT)),
        "rows": len(df),
        "scopes": {
            "full_table": {**full, "caliber": "全表 9,301 条，含非 IT 岗位与无效薪资，回答采集面完整度"},
            "contract_it": {**it, "caliber": "七族 + 年包 0<x≤200 万，回答可进分位的样本干净度"},
            "contract_it_current": {**it_cur, "caliber": "在上者剔除智联 2017–2019 历史批，当期口径"},
        },
        "by_source": by_source,
        "caliber": {
            "分域原因": "R3 的 99.51% 是契约域、本项目历史曾报 95.37% 是全表，两个数都对，分母不同，必须分域并报",
            "字段完整率": "关键五字段逐条非空后取平均，不是只看某一列",
            "城市完整率": "city 非空占比，直接决定该条能否进城市口径分位",
            "薪资可解析率": "分母为 salary_raw 非空的行；未提供薪资的岗位不计入分母",
            "重复率": "company|job_title|city|salary_raw 四段 md5，重复条数占总条数",
            "异常值条数": "salary_year<3 或 >300 万元、salary_min>salary_max、work_year>40；核对线不等于硬边界（硬边界 200 万已用于分位）",
        },
    }
    (OUT_DIR / "quality_report.json").write_text(
        json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")

    md = ["# 数据质量报告（R2 合并主表 v5，分域）", "",
          f"生成时间：{rep['generated_at']}　文件：`{rep['source_file']}`　全表 **{len(df):,}** 条", "",
          "## 一、三域并列（口径不同，不许混着引用）", "",
          "| 口径域 | 条数 | 字段完整率 | 城市完整率 | 薪资可解析率 | 重复率 | 异常值 |",
          "|---|---|---|---|---|---|---|"]
    for k, v in rep["scopes"].items():
        m = v["metrics"]
        md.append(f"| {k} | {v['rows']:,} | {m['字段完整率']:.2%} | {m['城市完整率']:.2%} | "
                  f"{m['薪资可解析率']:.2%} | {m['重复率']:.2%} | {m['异常值条数']} |")
    md += ["", "域含义："]
    for k, v in rep["scopes"].items():
        md.append(f"- **{k}**：{v['caliber']}")
    md += ["", f"> {rep['caliber']['分域原因']}", "",
          "## 二、契约域异常值构成（不是所有异常都是错数据）", ""]
    for k, v in rep["scopes"]["contract_it"]["detail"]["outlier_breakdown"].items():
        md.append(f"- {k}：**{v}** 条")
    md += ["", "## 三、分来源", "",
           "| 来源 | 条数 | 时段 | 薪资可解析率 | 城市完整率 | 薪资中位（万/年） |", "|---|---|---|---|---|---|"]
    for r in by_source:
        md.append(f"| {r['source']} | {r['rows']:,} | {r['era']} | {r['salary_parse_rate']:.2%} | "
                  f"{r['city_rate']:.2%} | {r['median_salary_year']} |")
    md += ["", "## 四、字段完整率明细（契约域）", ""]
    for c, v in rep["scopes"]["contract_it"]["detail"]["field_rates"].items():
        md.append(f"- `{c}`：{v:.2%}")
    md += ["", "异常值不删除，保留在原始表，只在分位计算时剔除并记录条数，便于回溯。"
            "智联天池 2017–2019 历史批不计入当期分位，单列在 `profiles_historical.json` 作时代对照。"]
    (OUT_DIR / "quality_report.md").write_text("\n".join(md), encoding="utf-8")
    return rep


if __name__ == "__main__":
    r = run()
    for k, v in r["scopes"].items():
        print(k, v["rows"], json.dumps(v["metrics"], ensure_ascii=False))
