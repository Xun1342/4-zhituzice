# 数据字典（R4 工具层与前端唯一入口）

版本：2026-11-25　适用数据集：`ZHITU_DATASET=mock`（默认，演示与评测基线）与 `real`（实采融合）

任何字段改名、单位变化都算破坏契约。只允许追加字段，不允许调换顺序。

## 一、profiles.json（岗位族薪资画像，116 行）

一个"城市 × 岗位族 × 职级"一格一行。level 有 `CURRENT`（不区分职级）与 `L1`–`L4` 四档。

| 字段 | 类型 | 单位 | 说明 |
|---|---|---|---|
| job_family | str | — | 七族之一：后端、前端、算法、测试运维、数据、产品运营、设计 |
| city | str | — | 86 城，福建九城为主 |
| level | str | — | CURRENT / L1 / L2 / L3 / L4 |
| p25 / p50 / p75 | float | 万元/年 | 年包口径，含年终与发薪月数 |
| sample_size | int | 条 | 原始条数；派生格可能为 0，表示职级分位由族级折算 |
| fallback_level | int | 1–4 | 1 同城同族、2 同城全族、3 同区域、4 全国仅参考 |
| n_eff | float | 条 | Kish 时间加权后的**有效样本**，分位可信度看这个，不看 sample_size |
| basis | str | — | measured 实测 / coefficient 职级系数折算 / provincial_anchor / national_anchor |
| method | str | — | 一句话说明怎么算的，直接进依据链 |
| updated_at | str | ISO8601 | 生成时间 |

**样本分档（2026-11-25 现状）**：116 格中 `n_eff ≥ 30` 的 62 格，`10 ≤ n_eff < 30` 的 40 格，`n_eff < 10` 的 14 格。福州七族全部达标（后端 74.9、测试运维 74.1、产品运营 52.6、算法 40.0、数据 37.9、前端 34.1、设计 28.6）；广州、成都、杭州、北京、上海各族普遍 1–27 条，属参考级。

工具层对 `fallback_level=1` 且 `n_eff < 30` 的格会在返回里追加 `note`：
- `n_eff < 10`：参考级，不建议据此报价
- `10 ≤ n_eff < 30`：低于门槛，按口径应降一级，保留数字并显式标注

设计族（福州，n_eff 28.6）即属第二种，页面上会看到这条 note，这是刻意保留的诚实标注。

## 二、market_samples.json（市场岗位样本，3,168 条）

| 字段 | 说明 |
|---|---|
| job_id | 平台内唯一 ID，前缀可辨来源（lp_ 猎聘、nk_ 牛客等） |
| source | liepin_fujian / liepin_fuzhou / nowcoder_school / sz_opendata / zhilian_tianchi |
| company / job_title | 原样保留，标题不做清洗，避免丢信息 |
| job_family | 七族归一结果；"其他"不入画像 |
| city | 城市名，已归一 |
| salary_year | 万元/年，年包口径；无法解析的为空 |
| work_year | 原文年限要求字符串，不转数字，避免误判 |
| level | L1–L4，由年限映射 |
| publish_time / url | 原始时间与详情页链接，用于回溯 |

## 三、kb.jsonl（知识库，113 条）

| 字段 | 说明 |
|---|---|
| kb_id | K001 起编号，依据链直接引用 |
| kind | policy 65 / market_fact 34 / caliber 6 / risk 7 / image_fact 1 |
| source | 来源文件名或文号 |
| section | 章节标记，检索时与正文一起入索引 |
| text | 原文片段，不改写、不概括 |
| origin | 溯源路径（policy_snippets、profiles、config.yaml 等） |
| is_mock | 是否为构造数据，true 的条目在页面标注"示例" |

检索口径：TF-IDF 字符 n-gram(2,3) 与词覆盖混合打分（0.6 / 0.4），返回 `kind` 与 `score` 两个追加字段。

## 四、policy_snippets.jsonl（内部规范，65 条）

字段：`snippet_id`、`source`、`section`、`text`、`is_mock`。这是 kb 里 policy 类的原始层，kb 只是加了 id 与 kind。

## 五、其他配置型数据

- `family_risk_prior.json`：七族先验（算法 0.78、后端 0.62、产品 0.55、数据 0.48、前端 0.41、设计 0.38、测试 0.33），来自 IBM HR 1,470 条的特征映射，只表示相对倾向，不是概率。
- `model_calibration.json`：`base_rate 0.1612`（IBM 实际离职率）；企业实测率进来后由 `b = r_real / base` 校准水平。
- `regions.json`：城市与区域映射，用于 L3 降级。
- `skill_demand.json`：技能需求聚合，前端矩阵用。
- `skill_clusters/clusters.json`：句向量（bge-small-zh-v1.5，512 维）+ KMeans(K=10) 产物，2,787 条 IT 七族 JD，轮廓系数 0.097、平均族纯度 78.6%，只作画像技能标签，不参与金额。

## 六、原始层

`data/raw/r2/r2_jobs_merged_v5.csv`，9,301 行 × 19 列：job_id、source、company、job_title、job_family、city、salary_min、salary_max、salary_months、salary_raw、salary_year、work_year、education、skills、jd_text、company_size、publish_time、url、crawl_time。

质量五数值见 `data/processed/quality_report.json`：字段完整率 95.37%、城市完整率 100%、薪资可解析率 96.07%、重复率 0.24%、异常值 695 条（构成拆成四类，见该报告 md）。

## 七、口径红线（评审必问）

1. 年包 = 月薪 × 发薪月数，含年终；15 薪与 12 薪不能直接比中位月薪。
2. 行业判定不放宽：主表 4,966 条"其他"族（销售、生产、客服等）一律不入画像、不入聚类。前端 35 条、设计 32 条偏少是接受的结果，宁可少不混。
3. 降级必须如实写 `fallback_level`，绝不允许退到全国口径还标成 1。
4. 图像通道只作截图存档与复核：年报表格 OCR 直接可用 56.5%、修复后 78.3%，因此金额不入库。
5. 风险分档只给三档排序与年度流失人数期望，不给个人离职概率。
