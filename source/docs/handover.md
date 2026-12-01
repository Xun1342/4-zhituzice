# 模块交接说明（最终版，2026-11-27）

## 一、先看这张表

| 模块 | 目录 | 谁改 | 交接给谁 | 冻结的契约 |
|---|---|---|---|---|
| 采集与企业官网 | `src/collectors/`、`data/raw/` | 崔佳静（R1）、王昊（R2） | 韩尔洋 | 19 字段契约、`utf-8-sig`、city 不带「市」 |
| 数据层与画像 | `data/real/`、`src/data/` | 韩尔洋（R3） | 蔡靖熹 | `profiles.json` 字段清单、四级 `fallback_level` |
| 后端与 Agent | `src/agent/`、`src/web/api/`、`src/common/` | 蔡靖熹（R4） | 吴政迅 | 五个工具签名、`ok/data/error`、五类错误码 |
| 前端与交付 | `src/web/templates/`、`src/web/static/`、`docs/` | 吴政迅（R5） | 全员 | 只读接口，不写死参数 |

依赖方向单向：`common ← collectors ← pipeline ← agent ← web`。下游可以读上游，上游不许读下游。

## 二、怎么跑起来

```powershell
cd C:\Users\Wu\Desktop\zhitu-zhice
python _run5000.py                 # 端口 5000，pid 写 _srv.pid
python scripts\smoke_test.py       # 37 项接口冒烟
python scripts\e2e_accept.py       # 18 步浏览器验收，含导出
$env:ZHITU_DATASET="real"; python scripts\eval.py    # 六指标主表 + 场景表 + 通路对照
python scripts\check_sources.py    # 来源台账校验（未登记不得进下游）
python scripts\quality_report.py   # 数据质量五数值 + 异常明细
```

改 Python 或模板后必须重启（Flask 非 debug）。`_run5000.py` 不读环境变量也能起，但只有设了 `DEEPSEEK_API_KEY` 与 `ZHITU_LLM_ENABLED=1` 才会真调模型；否则走规则版并在返回里标 `rule_only`。

## 三、五个工具（签名冻结，只许追加字段）

| 工具 | 入参 | 返回要点 |
|---|---|---|
| `query_job_market` | job_family, city, level? | `samples[]`、`total`、`basis` |
| `salary_percentile` | job_family, city, level? | `p25/p50/p75`、`sample_size`、`n_eff`、`fallback_level`、`basis` |
| `attrition_risk` | profile{headcount_by_family, r_real?, turnover_by_family?} | `tiers[]`（三档 + `risk_score`）、`calibration`（含 `basis`、`percent_display`、`notice`） |
| `budget_calc` | items[], budget（元） | 四项成本、`margin`、`compliant`、`band_check`、`replace_proxy` |
| `retrieve_policy` | query, top_k | `snippets[]`（每条带 `snippet_id`、`source`、`locator`） |

全部统一返回 `{ok, data, error}`；异常不外抛，失败写清原因，由 Agent 决定降级还是追问。`budget_calc` 的 `band_check` 是倒挂检查的唯一入口。

## 四、参数与配置

`config.yaml` 是唯一参数来源，代码里不写死数字。计划书点名的九项键名不许改：`replace_cost_ratio 0.25`、`raise_bands [0.05,0.10,0.15]`、`time_to_hire_weeks`、`budget_split 6:3:1`、`max_steps 6`、`tool_timeout_sec 40`、`percentile_min_sample 30`、`llm_temperature 0`。

本轮追加两组（不改上面九项）：

- `budget_split_rules`：核心岗有流失风险 → 留人 4 成；一次补 3 人以上视为扩编 → 招聘 7 成；两条同时命中取 5:4:1，理由随 `budget.split_basis` 返回。
- `risk.industry_baseline 0.1612`、`risk.percent_display_when_baseline false`：企业没填离职人数时只给分档，不显示比例与人数承诺。

回填产生的系数不写 `config.yaml`（会毁注释），落 `data/processed/calibration.json`。

## 五、接口与错误码

22 个端点，逐条见 `docs/api.md`。错误码五类固定：1001 参数缺失、1002 格式不支持、1003 抽取失败、1004 样本不足、1005 超步数。响应统一 `{code, data, msg}`，不返堆栈。

## 六、交接时必须一起交的产物

- `data/sources.csv`：来源台账 18 条，A 级 10 条均带 URL；`check_sources.py` 校验落盘位置与知识库来源对应。
- `data/real/kb.jsonl`：218 条，三类来源（统计局口径、年报研发章节、内部人事规范示例）+ 法规原文；检索命中带出处。
- `data/samples/企业信息模板.docx`：三档字段 + 每项"为什么需要它"，抽取器实测 5 个决定性字段全命中、`missing` 为空。
- `docs/data_dict.md`、`docs/data_quality.md`、`docs/api.md`、本文件。
- `data/processed/algo_review/`：四算法五折对比表（含 TabNet 替换说明）。
- `data/processed/eval/`：六指标主表、场景表、通路对照表、人工对照空表。
- `tests/scenarios/S1–S10.docx` 与 `场景清单.md`：十个模拟企业文档。

## 七、已知限制（不要当缺陷重新报）

1. 部署上线与博客不在本轮范围；云平台与大模型使用证据表随部署一起做。
2. `winocr` 没有逐字置信度，OCR 行的 `conf`（0.30–0.95）是代理分，页面已写明"不是模型概率"；OCR 把「2.3」读成「23」这类小数点丢失无法自动恢复，只能标 `review.ocr`。
3. 企业文档没填离职人数时，风险只给高/中/低分档，页面不出现"预计流失 N 人"；人数仍参与预算测算，并在详情里注明"仅用于预算测算"。
4. 无花名册时只给"岗位 + 序号"名额，不点名。
5. `data/raw/` 里的原始大文件（智联 291MB 等）不进交付包，只保留清洗后数据与来源台账。
6. 留人策略（R11）：`src/agent/policy_engine.py` 是纯函数，规则在 `policy.yaml`、参数在 `config.yaml: policy`；留人 P50 只覆盖本次招聘岗位族，其余族缺基准价只给动作，不虚构金额。改策略只改这两个文件并重跑 `scripts/policy_check.py`，不要改引擎里的数字。

## 八、改代码前的三条纪律

- 改 `src/web/app.py` 或 `src/web/api/` 属后端职责；前端只动 `templates` 与 `static`。
- 新增字段只许追加，不许改名或调换顺序；五个工具与 19 字段契约同理。
- 改数字必须改到底：页面、导出、评测表、说明文档四处一致，否则按"对外数字不一致"退回。

## 九、R13 追加（七项落地，2026-11-27）

1. 新增三块只读块：`compliance`（14 条，每条挂 kb 原文；缺原文降 `legal`）、`competitor`（旁路调 `company_benchmark`，写进 trace，不占步）、`survey`（8 题/回显）。三块都不改钱，演示总成本仍 74.9 万。
2. 新增两个入口：`GET|POST /api/survey`（计分 + patch_context，回填后风险 basis 切 company_actual）；导出改 12 节（第 9 合规、第 10 对标）。
3. 两个模型功能（A3 追问、A4 润色）默认关，`llm.enabled=false` 时行为与 R11 完全一致；开启后有硬闸（不许新增字段/不许编数字；标记齐全/字数漂移≤40%/数字序列一致），不过就整段丢弃并记原因。
4. B2 预算：`llm.budget` 单次 600、会话 5 次/60 分钟、缓存 TTL 30 天、润色 1600；超预算先截输入标 `trimmed`，截不动就拒绝。
5. C1 回测在 `scripts/build_c1.py`（生成 20 份）+ `scripts/c1_eval.py`（跑分）。文档层与卡片真实带链接；HC 用卡片条数代理、预算按未提供；结果层只有公开代理（是否仍在招、年报人均差），**没有录用结果，不许称命中率**。
6. 改动文件：`compliance.py`、`survey.py`（新）、`llm.py`（重写）、`extract.py`、`orchestrator.py`、`export_docx.py`、`routes.py`、`workbench.html`、`config.yaml`、`scripts/smoke_test.py`（导出声望 10→12 节）。

## 十、R14 追加（字段外置与前端，2026-11-27）

1. 字段定义只认一份：`src/agent/fields.yaml`（14 字段，key/label/type/tier/unit/ask/hint/normalize）+ 两段策略 `question_policy`（每轮 3 问、每问 ≤40 字、只问 decisive、不给建议）与 `extract_policy`（evidence 必带定位、冲突不取舍、数字字段不进模型）。加字段只改 yaml，不碰 Python。
2. 加载器 `src/agent/fields.py`：`by_tier()/questions()/semantic_targets()/hint()` 是唯一出口，导入即跑 `check()`（key 唯一 / 五 decisive 齐全 / tier 合法 / ask 不含数字 / max_per_round 1–5）。读不到 yaml 会退五字段最小集并 warning，不静默失败。
3. `extract.py` 只保留正则与流程；`_Q_SYS` 的 40 字上限读 `question_policy().max_chars`。**改字段语义请改 yaml 的 ask/hint，不要改 ask 里的数字**（check 会拦）。
4. 前端素材：三张图来自 Unsplash（License 免费商用，不强制署名），台账在 `docs/design_assets.md`；旧 AI 图在 `static/img/_legacy_ai/`，**页面不得再引用**，打包脚本已排除该目录。换图时保持 1600/900 双档 + webp，首屏 < 3s。
5. 排版层在 `style.css` 末尾 v13 段：字号十档（11/12/13/14/15/16/19/22/26/34）、圆角 12、描边 `#E3E9F0`、阴影两级、数字 `tabular-nums`。新增组件 `.capbar/.capdrawer/.calgrid/.calcell/.calnote`。改样式请改这一段，不要再另起一套 token。
6. 新增两个前端入口：首页「图像通道」条读 `GET /api/image-channel`，市场页「自我校准」卡读 `GET /api/calibration`；两者无数据时整块隐藏，不显示 0 值假象。
7. 坑位记录：`.photo.cap-below` 不要写内联 `height`（父级 `overflow:hidden` 会裁掉图注，且内联压过类选择器）；`[hidden]` 在 flex 容器上要显式 `display:none !important`。

## 十一、R15 部署（华为云 ECS，2026-11-30）

1. 从零操作看 `deploy/README.md` 第"零"节：买 2C4G Ubuntu 24.04 → 安全组开 80 → scp zip → `sudo ZHITU_SRC=$(pwd) bash deploy/install.sh` → 四页验收。不要选 EulerOS/CentOS（脚本走 apt）。
2. `install.sh` 的 rsync **必须保留运行时排除**：`data/zhitu.db`（决策日志 sqlite）、`data/processed/exports|crops|tmp`、`calibration.json`、`llm_calls.jsonl`、`llm_semantic_cache.json`、`data/raw/uploads`。删掉任何一条，重部署都会清掉演示期数据。
3. `data/images` 只随包带 `ocr_result.jsonl`（首页能力条）；图片本体不上服务器。`/api/image-channel` 的 `engine` 按平台标注，Linux 上不得回 winocr。
4. 线上三条固定限制：导出 docx 无目录页码（无 Word/COM）；不跑新图 OCR（无 winocr）；裸 IP 可访问，绑域名要先 ICP 备案。

## 十二、R16 三方案报价（2026-11-30 晚）

1. **职级系数折算必须过单调性护栏**：`tools.py::_cap_by_upper_level()`，折算格若高于「同族更高职级 measured 格 P50 × `percentile_level_cap_ratio`（config，默认 0.9）」就封顶，p25/p75 同比缩放，`method`/`note`/`cap_by_upper` 留痕。根因是族 P50 混着 L3/L4，厦门后端 L1 折算 15.6 万 > L2 实测 12.3 万，于是"降一档"更贵。**改折算系数或护栏比例前先想清楚会不会破单调性。**
2. **前端减人不能只减最后一个岗位**：`workbench.html::runAlt()` 的 reduced 方案改减 headcount 最大的岗位，全是 1 人时去掉一族（0 人不合法）。原写法 `Math.max(1, h-1)` 在末位岗位只有 1 人时等于没减，"少招 1 人"会和原计划同额。
3. 复发自查：厦门 50 人 / 预算 100 万 / 后端 2×L2 + 前端 1×L2，应得 A 50.48 / B 47.00 / C 35.11 万（B 少花 3.48、C 少花 15.38）。任何一轮改报价链路都复跑这组数。

## 十三、R17 文案与逻辑校准（2026-11-30 深夜）

1. **改文案时不要连 id 一起删**：`workbench.html` 的 `#budgetName` 在前一轮替换里被整段吃掉，页面渲染到堆叠条就抛 `Cannot set properties of null`，三方案卡整块空白而控制台只报一句。每次改完先跑 `scripts/r17_dom_check.py`（模板内 `EL("#id")` 与 `id="id"` 比对，拼接前缀 `c_/f_/q_` 会误报，可忽略）。
2. **报价口径三处必须同时出现**：`tools.py` 的 `cap_by_upper` → `orchestrator` 的 `salary_advice.cap_by_upper` 与文案 → 页面薪资块 / 导出。只改一处会出现"页面 11.1 万，说不清哪来的"。
3. **C 方案在两卡与三卡之间切换**：`runAlt()` 里 `reduceNote/cancelFam` 决定文案与脚注；`renderCmp(a, alts, n, note)` 第四参数是脚注；`#cmpBox` 类名按卡数在 `cmp three` / `cmp two` 间切换，`style.css` 两套都要有。
4. **模型开关的解释**：`llm.state()` 只读环境与配置，不回传 key 值；页面只写"规则引擎结论 · 未接入大模型"，原因（`llm.enabled=false` / 无 Key / 无 SDK）放折叠。交付包默认 `enabled: false` 且不带 key，属安全约定，不是 bug。

## 十四、R18 模型接通与公开访问（2026-11-30）

1. **`.env` 是本机唯一的 key 落点**：`src/agent/llm.py::_load_dotenv()` 启动时读工程根 `.env`（两行：`DEEPSEEK_API_KEY=…`、`ZHITU_LLM_ENABLED=1`）。该文件不进 git、不进快照（打包白名单不收它）；已存在的同名环境变量优先，不会被文件覆盖。线上另有一份 `/etc/zhitu/env`（systemd `EnvironmentFile=`，root:zhitu 640）与 `/opt/zhitu/.env`（zhitu 600），两处同内容，写一处也能起。
2. **预算闸门曾经"永远拦"**：`per_call_tokens: 600` 与 `max_tokens: 800` 并存，旧 `_gate` 把 800 整份计入 600，任何调用都超——有 key 也一次都调不通。修法：输出先按 35% 预留（不超过 `max_tokens`），余量留给输入，输入超了截中段，系统提示本身放不下才拒绝；配置 600→1400、memo 1600→2400。**以后调这两组数，必须跑一次真调用验证，单测走 mock 不会触发闸门。**
3. **线上缺 SDK**：ECS 的 venv 没装 `openai`，`llm.state()` 报 `has_sdk: false`；补装（3.60.0）后 `used_llm` 才为 true。`requirements-llm.txt` 要在部署脚本里装上。
4. **公开访问**：`/etc/nginx/conf.d/zhitu.conf` 两行 `auth_basic` 已注释（备份 `.bak-r18`），`nginx -t && systemctl reload nginx` 后公网四页 200。htpasswd 保留，要恢复认证只需取消注释。滥用防护留在应用层：上传 20MB 上限、每浏览器 20 次/小时模型调用、单次 token 闸门；首页上传框下加了"文档用于字段抽取与方案推演；开启模型抽取时，相关文本会发送至 DeepSeek 接口"。
5. **key 已出现在聊天记录里**：建议去 DeepSeek 控制台轮换一次，换完只改 `.env`（本机）与 `/etc/zhitu/env`（线上）并重启，不动代码。

