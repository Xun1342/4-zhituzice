"""重建知识库 kb.jsonl：把"政策条文 + 市场实测事实 + 口径说明 + 风险先验"灌进同一个检索库。

背景：旧 CCF 方案里知识库是"工资数据 + 员工画像 + 决策规则"的向量库。
本项目语料不同（政策规范 + 招聘市场样本 + 口径），但检索结构可以照搬，
于是统一成同一种记录，交给 retrieve_policy 用 TF-IDF 检索，替掉原来的字符重合打分。

产物：data/real/kb.jsonl 与 data/mock/kb.jsonl（两份一致，跟随 ZHITU_DATASET 切换）
"""
import json
import shutil
from pathlib import Path

ROOT = Path(r"C:\Users\Wu\Desktop\zhitu-zhice")
REAL = ROOT / "data" / "real"
MOCK = ROOT / "data" / "mock"
OUT_REAL = REAL / "kb.jsonl"
OUT_MOCK = MOCK / "kb.jsonl"

FAM_ALL = ["后端", "前端", "算法", "数据", "测试运维", "产品运营", "设计"]

rows = []
seq = [0]


def add(kind, source, section, text, origin, is_mock):
    seq[0] += 1
    rows.append({"kb_id": f"K{seq[0]:03d}", "kind": kind, "source": source,
                 "section": section, "text": text, "origin": origin, "is_mock": is_mock})


# 1) 政策与内部规范：原样搬入，标 is_mock=True（示例制度，非真实企业文件）
pol = REAL / "policy_snippets.jsonl"
for line in pol.read_text(encoding="utf-8-sig").splitlines():
    if not line.strip():
        continue
    s = json.loads(line)
    add("policy", s.get("source") or "内部人事规范示例", s.get("section") or "",
        s.get("text") or "", "data/real/policy_snippets.jsonl", True)

# 2) 市场实测事实：每个 (城市, 岗位族) 当前口径分位，一条一句
prof = json.load(open(REAL / "profiles.json", encoding="utf-8")) if (REAL / "profiles.json").exists() else []
for p in prof:
    if p.get("level") != "CURRENT":
        continue
    n = int(p.get("sample_size") or 0)
    if n < 30:
        continue
    lvl = p.get("fallback_level", 1)
    add("market_fact", "R2 招聘市场实测样本", f"{p['city']}·{p['job_family']}",
        f"{p['city']} {p['job_family']} 当期中位 {p['p50']} 万元/年，"
        f"P25 {p['p25']} 万、P75 {p['p75']} 万，可算样本 {n} 条"
        f"（有效样本 {p.get('n_eff', n)}），口径 L{lvl} 实测。",
        "data/real/profiles.json", False)

# 3) 口径说明：答辩最常被追问的六件事，写成可检索的条目
cal = json.load(open(REAL / "model_calibration.json", encoding="utf-8")) if (REAL / "model_calibration.json").exists() else {}
add("caliber", "口径说明", "样本门槛",
    "可算样本少于 30 条时不给该城市该族的分位，降级到省级或全国口径，页面标注口径等级 L2/L3/L4。",
    "config.yaml percentile_min_sample", False)
add("caliber", "口径说明", "分位降级",
    "分位降级四级：同城同族实测 → 同城全族 → 同省同族 → 全国同族；每降一级都在依据链标注，不静默替换。",
    "src/agent/tools.py salary_percentile", False)
add("caliber", "口径说明", "IBM 基准校准",
    f"IBM HR 样本离职比例 {cal.get('base_rate', 0.1612):.4f} 只用于校准风险水平，不改变岗位间排序；"
    "界面不承诺具体离职概率。", "data/real/model_calibration.json", False)
add("caliber", "口径说明", "替换成本",
    "替换成本按招聘与调薪总成本的 25% 折算，是行业经验代理值，不是净收益，不能当 ROI 承诺。",
    "config.yaml replace_cost_ratio", False)
add("caliber", "口径说明", "留人预算",
    "留人预算上限为总预算的 30%，留人覆盖比例 40%，报价上限取带宽 0.95 倍，超限须走特批。",
    "config.yaml budget_split / retain_coverage_ratio / band_fallback_ratio", False)
add("caliber", "口径说明", "数据年份",
    "市场样本跨年份混合：智联源以 2019 年为主，牛客源为校招批次，深圳开放数据为 2025 年，猎聘为当期；"
    "跨年份比较只用于趋势参考，定价一律取当期口径。", "data/real/market_samples.json", False)

# 4) 风险先验：每个岗位族一条，供风险分档检索引用
rp = json.load(open(REAL / "family_risk_prior.json", encoding="utf-8")) if (REAL / "family_risk_prior.json").exists() else {}
for f in FAM_ALL:
    if f in rp and isinstance(rp[f], (int, float)):
        add("risk", "岗位族流失先验", f,
            f"{f} 流失风险先验 {rp[f]:.2f}，由 IBM HR 特征重要性与岗位族画像映射得出，仅用于排干预优先级。",
            "data/real/family_risk_prior.json", False)

# 5) 图像通道事实：真实截图与 OCR 结论，让"图像"这一路在依据链里可被引用
add("image_fact", "猎聘页面截图", "图像通道",
    "真实招聘页截图 46 张（福州 21、厦门 20、泉州 5），OCR 平均识别 681 字符，95.7% 能读到薪资候选，"
    "但横杠与单位 k 常丢失，金额只作线索，定价以文本字段为准。",
    "data/images/real_shots_manifest.csv", False)

with OUT_REAL.open("w", encoding="utf-8") as f:
    for r in rows:
        f.write(json.dumps(r, ensure_ascii=False) + "\n")
MOCK.mkdir(parents=True, exist_ok=True)
shutil.copyfile(OUT_REAL, OUT_MOCK)

import collections
print("kb 条数", len(rows))
print("kind:", dict(collections.Counter(r["kind"] for r in rows)))
print("样例 market_fact:", next((r["text"] for r in rows if r["kind"] == "market_fact"), "-"))
print("写入", OUT_REAL, "与", OUT_MOCK)
