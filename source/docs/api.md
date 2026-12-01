# 接口文档（api.md）

本文件是前后端唯一对接依据。前端只按本文件对接，不看后端代码实现；后端改接口必须同步改本文件。
最后更新：2026-11-26（R4 优化版，补 4 个扩展接口与新增返回字段，错误码语义收紧）。

## 两条铁律

**一、响应体只有三个键。** 所有接口返回 `{"code": ..., "data": ..., "msg": "..."}`。`code` 为 0 表示成功，非 0 为业务错误码。HTTP 状态码一律 200（只有上传超限是 413），**不要用 HTTP 状态判断业务成败**。

**二、两层壳不许混用。** 工具层（`src/agent/tools.py`）返回 `ok / data / error`，供 Agent 判断降级还是追问；接口层返回 `code / data / msg`，供前端与评测脚本使用。前端拿不到 `ok` 字段，也不需要它。

## 错误码

| code | 含义 | 前端处理 |
| --- | --- | --- |
| 0 | 成功 | 正常渲染 |
| 1001 | 参数缺失 | 高亮缺失项，引导补填，不弹全局错误 |
| 1002 | 格式不支持 | 只接受 .docx，提示重新上传 |
| 1003 | 抽取失败 | 提示换文档或走"手工填写"入口 |
| 1004 | 样本不足 | 展示降级标注，不当作失败 |
| 1005 | 超步数 | 展示已完成的 trace 与降级说明 |

**1002 与 1003 的边界**：后缀不是 .docx → 1002；后缀是 .docx 但文件坏了/读不出文本 → 1003。**1001 与 1004 的边界**：岗位族未登记 → 1001（参数非法，别去补采）；族已登记但该城无样本 → 1004。**1005 只在请求侧可预判时触发**：岗位族与级别组合数 + 3（风险/预算/依据）超过 `max_steps` 就直接拒绝，让调用方分批，不等到第 6 步才交残缺方案。

## 单位与口径（必须遵守，写错会被评测抓到）

- 金额一律 **人民币元**。90 万请传 `900000`，不要传 `90`。
- 薪资为 **年包**（万元/年 只在展示层换算）。
- 分位口径 `fallback_level`：1 同城同族、2 同城全族、3 同区域、4 全国仅参考。**界面必须显示对应中文标注**，不许把 L2 到 L4 显示成"标准口径"。
- 城市是一级维度，缺城市直接 1001，不接受默认值。

---

## 1 上传 `POST /api/upload`

`multipart/form-data`，字段名 `file`，只收 `.docx`，上限 20MB。

```json
{"code": 0, "data": {"file_id": "a1b2...", "filename": "需求说明.docx", "size_bytes": 21843, "next": "/api/extract"}, "msg": "上传成功"}
```

## 2 抽取 `POST /api/extract`

```json
{"file_id": "a1b2..."}
```

返回里最关键的三块：

```json
{"code": 0, "data": {
  "fields": {
    "employees": {"value": 118, "evidence": "文档第 2 段", "raw": "现有员工 118 人", "alternatives": []},
    "city": {"value": "福州", "evidence": "文档第 5 段", "raw": "福州", "alternatives": []},
    "budget": {"value": 900000, "evidence": "文档第 7 段", "raw": "90 万元", "alternatives": []},
    "positions": {"value": [{"job_family": "后端开发", "headcount": 3}], "evidence": ["文档第 5 段"], "raw": "...", "alternatives": []}
  },
  "missing": ["salary_band"],
  "conflicts": [{"field": "employees", "type": "分部门相加与总数不符", "values": [110, 118], "evidence": ["文档表格 1 第 2 行"], "hint": "分部门合计 110 人，与总数 118 人相差 8 人"}],
  "questions": [{"field": "salary_band", "label": "现有岗位薪酬带宽", "question": "同岗位现有员工的薪酬带宽（下限与上限，月薪或年薪均可）是多少？"}],
  "rounds_left": 2,
  "coverage": {"decisive_hit": "4/5", "corrective_hit": "1/4", "bonus_hit": "1/2"},
  "is_semantic_mock": true,
  "extractor": "rule_only",
  "llm": {"enabled": false, "provider": null, "filled": 0, "note": null}
}, "msg": "抽取完成"}
```

`positions` 是**数组**，一个文档招多个岗位族时全部返回，前端按行渲染。
`conflicts` 里的每一项都必须让用户确认，**后端不会自行取舍**。前端给"以哪个为准"的选择，选完写进 `/api/complete` 的 `answers`。

**语义补全（2026-11-26 起）**：`llm.enabled` 且配了 key 时，规则抽不到的语义字段（`business_line`、`pain_points`）交给大模型补，补出来的值必须带原文段落定位，**定位对不上就丢弃**，绝不覆盖规则已抽到的数字字段。

- `extractor`：`rule_only` 规则抽取 / `rule+llm` 含大模型补全。
- `is_semantic_mock`：为 `true` 表示语义层仍是桩（未开模型或模型没补上任何值），界面据此标"演示数据"；**只有真正补到带定位的值才置 false**。
- `llm.filled`：本次补上的字段数；`llm.note`：没补上时的原因，前端可原样显示。
- 每次调用都记一行 `data/processed/llm_calls.jsonl`（时间、用途、耗时、token、成败），课程评分要的"使用次数与用途"从这里统计。

## 3 补全 `POST /api/complete`

```json
{"fields": {...上一步的 fields...}, "answers": {"salary_band": {"min": 150000, "max": 220000}}, "rounds_left": 2}
```

```json
{"code": 0, "data": {"merged": {...}, "still_missing": [], "rounds_left": 1, "can_plan": true, "note": "决定性字段齐全，可进入推演"}, "msg": "补全完成"}
```

限制：单轮最多 3 问、全程最多 2 轮，已读到的字段不再问（后端保证，前端不用去重）。
`can_plan` 为 false 只可能是缺 `city` 或 `positions`——这两项给不出方案。其余缺失只降级，不阻断。

## 4 推演 `POST /api/plan`

```json
{"context": {"employees": 118, "city": "福州", "budget": 900000,
  "positions": [{"job_family": "后端开发", "headcount": 3, "level": "L2"}],
  "salary_band": {"min": 150000, "max": 220000},
  "turnover_rate": 0.18,
  "headcount_by_family": {"后端开发": 30, "前端开发": 12}},
 "switches": {"market": true, "risk": true, "toolcall": true}}
```

`switches` 可省略，默认全开。**这是评测消融开关，前端正常使用不要传。**

**步数口径**：每个（岗位族, 级别）组合查一次分位，同族同级别不重复占步，再加风险、预算、依据三步。组合数 + 3 超过 `max_steps` 直接返回 1005，提示分批测算——不跑到第 6 步才交一份缺依据的方案。

返回结构（推演工作台三栏全靠它）：

```json
{"code": 0, "data": {
  "switches": {...},
  "blocks": {
    "summary": {"lines": ["...", "...", "..."], "employees": 118, "city": "福州"},
    "hiring_plan": [{"job_family": "后端开发", "headcount": 3, "level": "L2", "priority": "高", "reason": "..."}],
    "salary_advice": [{"job_family": "后端开发", "offer_range": [143000, 234000], "recommend": 183000, "market_percentile": "P50（口径 L1）", "band_check": "在带宽内"}],
    "retention": [{"job_family": "后端开发", "risk_level": "高", "headcount": 30, "action": "...", "cost": "..."}],
    "strategy": {"total_cost": 174600, "covered": 10, "cap": 325000, "unspent": 150506.55, "roi_total": 0.947,
                 "rows": [{"job_family": "后端开发", "risk_level": "高", "headcount": 34, "cover": 10, "raise_ratio": 0.1, "train": true, "cost": 174600, "benefit": 165386.25, "roi": 0.947, "mode": "保关键人", "constraints": [{"key": "band_ceiling", "pass": true, "note": "..."}], "reason": "..."}],
                 "order_trace": [{"key": "hard_constraint", "name": "是否违反预算与编制硬约束", "type": "veto", "pass": true, "note": "..."}],
                 "sensitivity": [{"raise_ratio": 0.05, "cost": 102300, "benefit": 124039.69, "roi": 1.213, "over_cap": false}],
                 "reading": "财务口径总 ROI ..."}
    "budget": {"recruit": 687000, "retain": 120000, "adjust": 0, "total": 807000, "budget": 900000, "margin": 93000, "compliant": true, "default_split": {...}, "note": "...", "replace_proxy": 201750},
    "execution": {"channel_priority": [...], "time_to_hire": {...}, "milestones": [...], "tradeoff_order": [...]},
    "evidence": [{"claim": "...", "source_type": "市场数据", "loc": "市场数据 福州后端开发 P50 样本 118 条，口径 L1"}],
    "risks": {"assumptions": [...], "gaps": [...], "not_applicable": [...], "disclaimer": "..."},
    "compliance": {"items": [{"id": "notice_duty", "name": "招聘告知义务", "status": "ok|todo|legal|na", "status_label": "已满足|按规办理|需法务确认|不适用", "detail": "...", "action": "..."|null, "has_source": true, "law": {"kb_id": "K183", "section": "第八条"}}], "counts": {"ok": 2, "todo": 4, "legal": 3, "na": 5}, "legal_items": ["..."], "todo_items": ["..."], "page": ["共 14 项：...", "交法务：...", "交 HR 执行：..."], "notice": "..."},
    "competitor": {"available": true, "city": "福州", "ours_avg_pay_wan": 15.33, "peer_mean_avg_pay_wan": 27.85, "relaxed": true, "companies": [{"name": "顶点软件", "stock_code": "603383.SH", "employees": 1672, "scale_ratio": 14.17, "avg_pay_wan": 20.04, "rd_ratio": 0.21, "year": 2025, "gap_wan": -4.71}], "lines": ["..."], "source": "上市公司年报（companies_full.json，带 source_url）", "note": "..."},
    "survey": {"filled": false, "questions": [{"id": "q1", "type": "number", "dim": "hard", "label": "...", "unit": "人", "hint": "..."}], "notice": "...", "hint": "..."}
  },
  "trace": [{"step": 1, "tool": "salary_percentile", "args": {...}, "ok": true, "summary": "...", "elapsed_ms": 3.1}],
  "degraded": ["未提供各岗位族在岗人数，风险测算与留人金额无法给出"],
  "steps_used": 5,
  "quality": {"steps_used": 5, "max_steps": 6, "step_ok": true, "evidence_count": 4, "degraded_count": 1, "has_gap": true},
  "decision": {
    "grade": "B", "label": "可执行，有条件", "pass_count": 2, "total": 4,
    "items": [
      {"name": "预算合规", "pass": true, "detail": "总成本 75.2 万，预算 90.0 万，结余 14.8 万"},
      {"name": "报价有实测依据", "pass": false, "detail": "0/1 个岗位族按实测分位报价，其余为职级折算或带宽兜底价"},
      {"name": "依据链充足", "pass": true, "detail": "8 条依据（门槛 3 条）"},
      {"name": "无降级项", "pass": false, "detail": "1 项：后端开发 样本 21.4 条低于 30 门槛（measured），报价仅参考"}
    ],
    "risks": ["..."], "rule": "..."
  }
}, "msg": "推演完成"}
```

`decision` 是决策卡评级：**只归拢 `blocks` 里已有的结论，不重新算数**。
- 四条判据：预算合规 / 报价有实测依据 / 依据链充足（门槛读 `config.yaml` 的 `decision.min_evidence`）/ 无降级项。
- 四条全过为 `A`；预算超支或未判定直接 `C`；其余 `B`。`detail` 必须带数字，前端用它做 hover 说明。
- `pass_count/total` 供前端显示"2/4 判据通过"，不要在前端重新数。

前端对应关系：
- 左栏渲染 `blocks` 十五块；`summary.lines` 三行照抄，不要改写。`strategy` 是留人决策表（每族 × 每档的成本、期望挽回、ROI、七条排序逐条判定、三档敏感性），页面折叠展示，导出第 6 节。
- 三块是 R13 新增、**只读不改算**：`compliance`（14 条合规清单，每条挂 kb 原文，找不到原文降为 `legal` 并注明"知识库未收录"）、`competitor`（同城上市公司年报对标，旁路调 `company_benchmark` 并写进 `trace`，不占推演步）、`survey`（未填给 8 题；已填只回显 `r_real/dimensions/top/advice/confidence`）。`survey.filled=true` 时风险块 `basis` 必为 `company_actual`，比例才允许对外显示。
- 中栏渲染 `trace`，每步一行：工具名 + 入参 + 摘要 + 耗时。
- 右栏"依据抽屉"渲染 `evidence`，点任意结论展开对应 `loc`。
- `degraded` 非空时在顶部显示黄色条，逐条列出。**不要隐藏**，这是"不许硬算"的证据。
- `budget.compliant` 可能为 `null`（预算未提供），此时显示"不可判定"，不要显示"合规"。

## 5 市场查询 `GET|POST /api/market`

参数 `job_family`、`city` 必填，`level` 可选。

- 岗位族未登记（如"销售"）直接 **1001**，不要当 1004 去补采。
- 族已登记但该城无样本 **1004**，`data` 为 `null`，`msg` 写明「城市·族」。
```json
{"code": 0, "data": {"samples": [{"company": "网龙", "job_title": "后端开发工程师（Java）", "salary_year": 19.4, "work_year": 3}], "total": 118}, "msg": "查询完成"}
```

`total` 是命中总条数，可能大于返回样本数（默认最多返回 50 条）。

## 6 分位查询 `GET|POST /api/percentile`

```json
{"code": 0, "data": {"p25": 14.6, "p50": 18.5, "p75": 23.7, "sample_size": 118, "fallback_level": 1, "updated_at": "2026-11-21T22:00:00+08:00", "fallback_label": "标准口径"}, "msg": "查询完成"}
```

- 未收录的岗位族直接 1001，**不会**降级到全市口径（否则等于把别的岗位价安到它头上）。
- 样本不足时依次降 L2、L3、L4，每级都回传真实 `fallback_level`。
- L4 时会带 `note`：「全国口径，仅作参考，不得作为该城定价依据」。

**新增字段（2026-11-26 起）**：`basis`（`measured` / `coefficient` / `region_anchor` / `national_anchor`）、`n_eff`（Kish 时间加权后的等效样本量）、`sample_size`（原始条数）、`era` / `mixed_era`（是否并入 2017–2019 历史批）、`method`（一句话说明这一格怎么来的）、`requested_level` / `matched_level`（请求职级与实际命中职级）、`note`（样本不足或降级时的必读提示）。
`basis=coefficient` 表示职级格实测不足 10 条，用「族 P50 × 职级系数」折算，**必须在界面标"非实测"**；`n_eff < percentile_min_sample(30)` 时保留数字但必须显示 note，不许静默当标准口径。

**新增字段（2026-11-30 起，R16）**：`cap_by_upper`（`{level, p50, ratio}`，仅折算格且被护栏改写时出现）、`p50_raw_coefficient`（护栏修正前的折算原值）。R17 起 `blocks.salary_advice[]` 也带 `cap_by_upper`，`market_percentile` 文案同步写明「按 L2 实测 P50 12.3 万 × 90% 封顶折算（原始折算值 15.6 万）」，页面与导出不再出现来路不明的折算价。
`basis=coefficient` 的结果若高于「同族更高职级 measured 格的 P50 × `percentile_level_cap_ratio`（默认 0.9）」，会被封顶并同比缩放 p25/p75，`method` 追加「职级单调性修正：按 L2 实测 P50 12.3 万 × 0.9 封顶（原折算 15.6 万）」，`note` 追加一句提示。原因是族 P50 混着 L3/L4，折算出的 L1 可能比 L2 实测还贵，导致"降一档招"算出更贵的总成本。实测格不受影响。

## 7 导出 `POST /api/export`

```json
{"blocks": {...上一步的 blocks...}}
```

返回结构化的 `document`（封面信息 + 十二节正文 + 依据附录 + 风险假设），八块不齐直接 1001，**不导出残缺方案**。

十二节顺序固定：1 决策备忘录、2 结论摘要、3 招聘组合、4 薪资建议、5 留人安排、6 留人策略计算、7 留人名单（脱敏名额）、8 JD 与谈薪话术、**9 合规检查清单**（14 行表：事项/判定/要做什么/依据）、**10 同行对标**（企业/代码/在岗/规模比/人均年薪/与我方差/年报 + 口径脚注）、11 预算分配、12 执行路径。第 9/10 节对应 `compliance` / `competitor` 块，块缺失就写一行"未生成"说明，不伪造表格。

- `render` 默认 `true`，直接返回可下载 docx（`renderer="python-docx"`、`download_url`）；`render=false` 只回 `document`（`renderer="skipped"`），交给前端渲染或浏览器打印。
- 首次导出约 25–30 秒是 Word 冷启动算目录页码，第二次约 4 秒；Word 不可用时自动跳过、只留 docx，不报错。

## 健康检查 `GET /api/health`

部署验收与云平台使用留痕都用它。

```json
{"code": 0, "data": {
  "status": "ok",
  "config_keys": 3,
  "tools": ["query_job_market", "salary_percentile", "attrition_risk", "budget_calc",
            "retrieve_policy", "company_benchmark", "industry_wage_trend", "cells_overview"],
  "mock_dir": "mock",
  "limits": {"upload_max_mb": 20, "upload_allowed_ext": [".docx"], "max_steps": 6,
             "tool_timeout_sec": 40, "percentile_min_sample": 30,
             "max_questions_per_turn": 3, "max_question_rounds": 2},
  "dataset": {"mode": "real", "samples": 3167, "cities": 86, "companies": 720,
              "cells": 251, "cells_over_threshold": 91, "threshold": 30}
}, "msg": "ok"}
```

- `limits` 自 2026-11-26 起提供，值直接来自 `config.yaml`。**前端不许再写死 20MB、6 步这类数字**，一律读这里；接口拿不到时才允许用本地兜底值。
- `dataset` 自 2026-11-26 起提供，按 `ZHITU_DATASET` 指向的数据目录现算（进程内缓存，切数据集需重启）：首页三张统计卡、报告里的"样本/城市/格子"都取这里。`mode` 为 `mock` 时页面必须标"可复现演示基线"，不得冒充当期采集批次。

---

## 8 企业可比 `GET|POST /api/benchmark`

参数 `city`、`employees`（本企业在职人数），可选 `top_k`。

- `band` 是 0.5–2.0 倍规模带；`relaxed=true` 表示同区间不足 2 家、已放宽到同城全部，`note` 写明放宽理由。
- 港股 `avg_pay_wan` 恒为 `null`（IFRS 雇员福利 vs A 股现金口径不可比），前端打"IFRS 不可比"徽标，不要显示成 0。
- `year` 为整数；跨年混排时前端必须提示"跨年比较需注意业务结构与物价变化"。

## 9 行业工资 `GET|POST /api/industry-wage`

参数 `industry`、`region`。返回三层结构：单位类型 → 岗位类别 → 年份序列。

每条含 `avg_wage`、`prev_year_wage`、`growth_rate_pub`（公布值）、`growth_rate_calc`（本年÷上年复算）、`gap_to_calc`、`check_pass`。前端并排显示公布与复算，`check_pass=true` 标"与公布值一致"。只作基准尺子，不得作报价主数据。

## 10 24 格定档矩阵 `GET|POST /api/cells`

`data` 含 `cells`（格数）、`unit`、`cities`、`families`、`rows`；每行 `city`、`job_family`、`p25`、`p50`、`p75`、`n`、`n_eff`、`fallback_level`、`fallback_path`。

`fallback_path` 取 `L1` / `L1→L2` / `L1→L2→L3` / `L1→含L4`。降级池是全部七个岗位族，矩阵只展示四列；`L1→L2` 的数值与 `profiles.json` 的 ALL 行一致。

## 11 图像通道 `GET /api/image-channel`

只作"图像通道可跑通"的证据（`engine`、`char_acc_avg`、`hit`、`needs_review`），不参与任何金额计算。

前端入口（R14 起）：`index.html` 统计卡下方的"图像通道"能力条，读 `engine / synth_count / real_count / char_acc_avg / hit / needs_review`；点"看样例"展开 `samples[]`（只显示 `ocr_head` 前 60 字，原文含误识人名，不外露）。接口不可用时整条隐藏。

`engine` 不再写死：产物行里带 `engine` 就用它（`scripts/ocr_channel.py` 以后各版可写入）；没有则按平台如实标注——Windows 回 `Windows.Media.Ocr (winocr, 离线, zh-Hans)`，Linux（华为云 ECS）回 `历史产物（Windows.Media.Ocr 采集，本机未运行 OCR）`。理由：服务器装不了 winocr，不能在线上声称"正在跑"。

## 12 多文档合并抽取 `POST /api/extract_multi`

入参 `{"file_ids": ["a1b2...", "c3d4..."]}`，先分别 `/api/upload` 拿 `file_id`，最多 10 份。

`data` 与 `/api/extract` 同构（`fields`、`missing`、`conflicts`、`questions`、`rounds_left`），另加 `file_ids`、`job_families`。合并规则：同一字段取置信度高者，值不同一律进 `conflicts`，不自动取舍。

## 13 对话式录入 `POST /api/intake`

入参 `{"text": "福州 118 人 招 3 个后端 预算 90 万"}`，一句话转成上下文字段。

`data` 与 `/api/extract` 同构，另加 `job_families`。解析不出的字段照样进 `missing`，不猜。

## 14 报价带宽校验 `POST /api/offer_check`

入参 `{"job_family": "后端开发", "city": "福州", "level": "L2", "offer_year": 180000, "band": {"min": 144000, "max": 216000}}`（`band` 可选，企业自报带宽）。

`data`：`offer_wan`、`p25/p50/p75`、`gap_to_p50`、`grade`（red/amber/green/gray）、`verdict`、`advice`、`approval`、`band_note`、`basis`。`gray` 表示该城该族无可用分位，结论不可对外承诺。

## 15 导出下载 `GET /api/export/download/<file_id>`

`/api/export` 返回 `file_id` 后调用，直接回 docx 文件流。`file_id` 只接受 32 位十六进制，防目录穿越。

## 16 裁片原图 `GET /api/crop/<stem>/<name>`

字段表里 OCR 行的"点开看原图裁片"。`stem` 是文档名去后缀，`name` 形如 `img01_l01.png`。只允许读 `data/processed/crops/` 下的 png。

## 17 三方案建议 `POST /api/advice`

入参 `{"context": {...}, "plans": [方案摘要...], "degraded": [降级说明...]}`。

`data`：`recommend`（推荐标签）、`reason`、`concerns`、`next_steps`、`dropped`（被数字回查剔除的句子）、`checked_numbers`（回查过的数字个数）、`rule_only`（无 key 时为 true，表示这是规则版，不是模型结论）、`llm_calls`。

## 18 决策存档 `POST /api/decision_log`

入参 `{"context": {...}, "plans": [...], "plan_label": "B", "advice_text": "..."}`。`context.city` 必填。

`data`：`id`（决策编号，回填用）、`stats`（三张表条数）。存档只记当时的预测，不做事后修改。

## 19 决策列表 `GET /api/decision_log?limit=20`

`data`：`items[]`（每条带 `executions`、`corrections`）、`stats`、`calibration`。

## 20 执行回填 `POST /api/execution_fill`

入参 `{"decision_id": "...", "horizon_days": 30|90, "days_to_hire": 47, "attrition": 9, "spend": 162000, "actual_offer_year": 162000}`，`horizon_days` 只接受 30 或 90。

`data`：`execution`（回填记录）、`calibration_events`（本次触发的系数更新，`risk_k` / `offer_ratio`）、`calibration`、`stats`。回填只改下一次的系数，不改当期结论。

## 21 字段纠错 `POST /api/correction`

入参 `{"decision_id": "...", "field": "positions.0.level", "old_value": "L2", "new_value": "L1", "reason": "岗位实际按初级招"}`。`field` 必填；`new_value` 与 `reason` 至少给一个，改了必须留痕。

`data`：`id`、`stats`。

## 22 校准状态 `GET /api/calibration`

`data`：`calibration`（风险 k、报价比值、各自样本数 n）、`stats`（decisions / executions / corrections 条数）。

前端入口（R14 起）：`market.html` 页尾"自我校准"卡，展示 k（带 `bounds` 与 `n`）、报价比值（取 `offer` 里 n 最大的一条，键 `城市|岗位族|级别` 换成"·"分隔）、`stats.decisions / executions / corrections`，并把 `note` 原样输出。无回填样本时显式写"先用默认 1.00"，不把默认值当实测。

## 23 离职归因问卷 `GET|POST /api/survey`

GET 返回 `questions`（8 题：q1–q3 硬数据、q4–q8 归因，选项值 0/0.15/0.4/0.7）、`notice`（"只算主动离职；分母取期初期末均值"）、`source`。

POST body `{"answers": {"q1": 18, "q2": 116, "q3": 120, "q4": 0.4, ...}}`（也接受直接传 8 个键），返回：

```json
{"code": 0, "data": {
  "result": {"r_real": 0.1525, "leave": 18.0, "head_start": 116.0, "head_end": 120.0, "avg_headcount": 118.0,
             "dimensions": {"pay": 0.296, "growth": 0.296, "manager": 0.111, "intensity": 0.296, "market": 0.0},
             "top": [{"dim": "pay", "name": "薪酬", "share": 0.296}, {"dim": "growth", "name": "成长", "share": 0.296}],
             "advice": ["薪酬占 30%：对齐同城 P50，按 policy 的分档调薪，不做全员普调", "..."],
             "confidence": "中", "warnings": [...], "notice": "..."},
  "patch": {"turnover_rate": 0.1525, "turnover_count": 18, "attrition_survey": {...}},
  "usage": "把 patch 合并进推演 context 后重跑 /api/plan，风险即由行业基线切到企业实测"}
```

`r_real` 缺失（没填 q1–q3）时返回 `null` 且 `patch` 只含 `attrition_survey`，**不猜 0**。平均在岗 <30 人时 `confidence=低`；>60% 时加"口径可能含非主动离职"告警。

## 前端注意事项（血泪版）

1. 不要在 `app.py` 里加路由。要新接口，提需求写进本文件，由后端加。
2. 不要在页面里写死 0.25、0.6、30 这类数字，全部来自接口返回值。
3. `trace` 是产品亮点，不是调试信息，答辩演示全靠它。
4. 上传前先查大小，20MB 以上直接拦在页面层，别等后端 413。
5. `is_mock` / `is_semantic_mock` 为 true 时，界面右上角标"演示数据"，**不许**当真实结论展示。
