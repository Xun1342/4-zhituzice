"""生成 R1-4 技能词典 skill_dict.csv。

思路：技能条目不手工编，从 639 条真实岗位的 skills 字段里统计；
每个技能归到哪个岗位族，也由它在语料中实际出现的族频次决定，而不是拍脑袋。
同义写法（LLM/大模型、K8s/Kubernetes、NLP/自然语言处理…）合并为标准名。
"""
from __future__ import annotations

import csv
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OFF = ROOT / "data" / "raw" / "official"
OUT = ROOT / "data" / "processed" / "r1_probe" / "skill_dict.csv"

FAMILIES = ["后端", "前端", "算法", "数据", "测试", "运维", "产品", "UI"]
OUT_FIELDS = ["skill_id", "skill_std", "aliases", "job_families", "primary_family",
              "skill_type", "corpus_freq"]

# 同义写法 → 标准名（只合并语义确实等同的）
ALIAS_TO_STD = {
    "LLM": "大模型", "大语言模型": "大模型",
    "NLP": "自然语言处理", "CV": "计算机视觉",
    "K8s": "Kubernetes", "Golang": "Go",
    "PS": "Photoshop", "JS": "JavaScript", "TS": "TypeScript",
    "小程序": "小程序开发", "测试用例": "测试用例设计",
    "指标": "指标体系", "原型": "原型设计",
    "服务器": "服务端开发", "存储": "存储系统",
    "安全": "安全合规", "监控": "监控告警",
    "分布式": "分布式系统", "高并发": "高并发架构",
}

SOFT = {"沟通能力", "跨团队协作", "项目管理", "数据驱动", "敏捷"}

PROF = {"需求分析", "用户研究", "竞品分析", "产品设计", "产品策划", "设计规范",
        "视觉设计", "交互设计", "原型设计", "指标体系", "数据分析", "广告", "支付",
        "风控", "游戏引擎", "云计算", "云原生", "数据仓库", "数据建模", "推荐系统",
        "召回", "排序", "模型部署", "模型压缩"}

# 族专属技能：这些词即使在大族岗位里高频出现，主族也应归本族
FAMILY_EXCLUSIVE = {
    "测试": {"自动化测试", "测试用例设计", "黑盒测试", "白盒测试", "回归测试",
             "缺陷管理", "性能测试", "安全测试", "移动端测试", "DQA"},
    "运维": {"Kubernetes", "Docker", "监控告警", "CI/CD", "DevOps", "云原生",
             "Prometheus", "Grafana", "Shell"},
    "数据": {"SQL", "数据仓库", "数据建模", "Hadoop", "ClickHouse", "Flink",
             "Spark", "数据挖掘"},
    "前端": {"React", "Vue", "Angular", "JavaScript", "TypeScript", "Node.js",
             "小程序开发", "跨端", "Android", "iOS", "Web开发"},
    "UI": {"Figma", "Sketch", "Axure", "Photoshop", "视觉设计", "交互设计",
           "设计规范", "UI设计"},
    "产品": {"项目管理", "竞品分析", "用户研究", "需求分析", "产品设计",
             "产品策划", "指标体系"},
    "算法": {"PyTorch", "TensorFlow", "深度学习", "机器学习", "强化学习",
             "Transformer", "多模态", "自然语言处理", "计算机视觉", "推荐系统",
             "召回", "排序", "模型训练", "大模型", "模型部署"},
    "后端": {"Java", "Go", "C++", "微服务", "分布式系统", "高并发架构",
             "MySQL", "Redis", "消息队列", "Spring Cloud", "服务端开发",
             "存储系统", "安全合规"},
}

TOOLS = {"PyTorch", "TensorFlow", "Linux", "Docker", "Kubernetes", "MySQL", "Redis",
         "Spark", "Flink", "Hadoop", "ClickHouse", "Figma", "Photoshop", "Sketch",
         "Axure", "Unity", "UE4", "UE5", "Unreal", "Prometheus", "Grafana",
         "Git", "Jenkins", "Shell", "SQL", "Node.js", "React", "Angular", "Vue",
         "Spring Cloud", "Android", "iOS", "小程序开发", "CI/CD", "DevOps",
         "TCP/IP", "消息队列", "微服务"}


def load(p: Path) -> list[dict]:
    with p.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


rows = load(OFF / "official_jobs.csv") + load(OFF / "zhiye_jobs.csv")
raw_counts: dict[str, int] = Counter()
raw_fam: dict[str, Counter] = defaultdict(Counter)
canon_aliases: dict[str, set[str]] = defaultdict(set)

for r in rows:
    for s in (r["skills"] or "").split("|"):
        s = s.strip()
        if not s:
            continue
        std = ALIAS_TO_STD.get(s, s)
        raw_counts[std] += 1
        raw_fam[std][r["job_family"]] += 1
        if s != std:
            canon_aliases[std].add(s)

records = []
for std, freq in raw_counts.items():
    famc = raw_fam[std]
    total = sum(famc.values())
    # 某族占比 ≥15% 且出现 ≥2 次 → 认为该族适用
    fams = [f for f in FAMILIES if famc[f] >= 2 and famc[f] / total >= 0.15]
    primary = famc.most_common(1)[0][0]
    # 族专属技能优先：小众族（测试/运维/数据）的技能不会被大族频次压掉
    for fam, words in FAMILY_EXCLUSIVE.items():
        if std in words:
            primary = fam
            if fam not in fams:
                fams.append(fam)
            break
    if std in SOFT:
        fams, stype = FAMILIES[:], "软技能"
    elif std in PROF:
        stype = "专业能力"
    elif std in TOOLS:
        stype = "工具/平台"
    else:
        stype = "技术"
    if not fams:
        fams = [primary]
    records.append({
        "skill_std": std,
        "aliases": "|".join(sorted(canon_aliases[std])) if std in canon_aliases else "",
        "job_families": "|".join(fams),
        "primary_family": primary,
        "skill_type": stype,
        "corpus_freq": freq,
    })

records.sort(key=lambda x: (-x["corpus_freq"], x["skill_std"]))
for i, rec in enumerate(records, 1):
    rec["skill_id"] = f"SK{i:03d}"

OUT.parent.mkdir(parents=True, exist_ok=True)
with OUT.open("w", encoding="utf-8-sig", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=OUT_FIELDS)
    w.writeheader()
    w.writerows([{k: r[k] for k in OUT_FIELDS} for r in records])

# 自检
fams_covered = {r["primary_family"] for r in records}
all_families_used = {f for r in records for f in r["job_families"].split("|")}
print(f"词条 {len(records)} 条，主族覆盖 {len(fams_covered)}/8：{sorted(fams_covered)}")
print(f"全部族覆盖 {len(all_families_used)}/8")
print("主族分布:", dict(Counter(r["primary_family"] for r in records).most_common()))
print("类型分布:", dict(Counter(r["skill_type"] for r in records)))
assert len(records) >= 120, f"条数不足 120：{len(records)}"
assert fams_covered == set(FAMILIES), f"主族未全覆盖：{sorted(set(FAMILIES) - fams_covered)}"
print(f"\n已写出 {OUT}")
for r in records[:15]:
    print(f"  {r['skill_id']} {r['skill_std']:<14} 主族={r['primary_family']} "
          f"适用={r['job_families']} 频次={r['corpus_freq']}")
