# 职途智策（第 4 组）

面向 IT 行业的中小软件公司用人决策 Agent：HR 上传一份 Word，系统抽取组织与人力信息，
缺关键字段先追问，再调用市场数据工具做推演，输出八块用人方案，每条结论都能点回出处。

**核心原则：不许硬算。缺数据就降级或追问，每条结论都要能指回出处。**

> 状态时间：2026-11-26（R5 收口）。上一版 README 停在 11-21，数字与当前数据层不一致，已按当期重写。

## 现在能跑成什么样

| 项 | 当期实测 |
| --- | --- |
| 市场样本 | 3,167 条 · 720 家企业 · 86 个城市 |
| 可分位格子 | 251 格，其中 91 格有效样本（n_eff）≥ 30 |
| 福州后端参考值 | P25 12.95 / P50 18.2 / P75 27.0 万，n=82，n_eff 74.9，口径 L1 |
| 推演 | 一次 4 步 4 次工具调用、8 条依据，端到端约 1.7 秒（含备选方案二次推演） |
| 评测（十场景） | 完整 Agent 六项 0.6 / 1.0 / 1.0 / 0.467 / 0.483 / 0.99，4.2 步、209.5ms |
| 导出 | docx 渲染自检 14/14 |
| 接口 | 7 主接口 + 5 扩展，错误码 1001–1005 |

## 怎么跑

```powershell
python -m pip install -r requirements.txt    # 服务运行只需 Flask / PyYAML / python-docx
python scripts/gen_mock.py                   # mock 数据（固定 seed，可复现）
python scripts/smoke_test.py                 # 冒烟 37/37
python scripts/eval.py                       # 三路径两消融十场景，产物在 data/processed/eval/
python scripts/test_export.py                # docx 自检 14/14
python _run5000.py                           # 起服务，默认 127.0.0.1:5000
```

真实数据模式（R1–R3 实采 + 官方基准，线上就用这个）：

```powershell
$env:ZHITU_DATASET="real"; python _run5000.py
python scripts/smoke_real.py                 # 真实模式冒烟 15/15
```

页面：`/` 上传与画像 · `/workbench` 推演工作台 · `/market` 市场与分位 · `/mirror` 求职者视角。
健康检查：`http://127.0.0.1:5000/api/health`（含 `limits`：上传上限、步数、超时、分位门槛；
含 `dataset`：样本/城市/企业/格子数与 `mode`，首页三张统计卡就渲染这两个字段，所以切到 mock 数据时
页面会自己标"可复现演示基线"，不会顶着真实批次的数字对外讲）。

生产部署（Nginx + Gunicorn + Flask，2 核 4G，预算 300 元）见 **`deploy/README.md`**，
一键脚本 `deploy/install.sh`，服务端口 8001，静态资源由 Nginx 直出。

## 大模型接不接（默认不接）

默认 `config.yaml` 里 `llm.enabled: false`，抽取、推演、评测全部走规则 + 工具链，**不需要任何 key**，
回归数字与纯规则版完全一致。课程评分表里"大模型"单独占一分（A 级：使用五次以上并留痕），
要拿这一分时按下面三步开，不改代码：

```powershell
python -m pip install -r requirements-llm.txt     # 只装 openai，两家供应商通用
$env:DEEPSEEK_API_KEY = "sk-..."                  # key 只走环境变量，不进代码库与打包
# config.yaml: llm.enabled -> true
python scripts/smoke_llm.py                        # 自检：是否可用、补了哪些字段、调用统计
python scripts/test_llm_offline.py                 # 无 key 也能跑的契约测试（桩替换）
```

**更省事的开法（R18 起）**：在工程根建 `.env`，写两行 `DEEPSEEK_API_KEY=…` 与 `ZHITU_LLM_ENABLED=1`，
重启服务即生效；`.env` 不进 git、不进快照，换 key 只改这一处。线上对应 `/etc/zhitu/env`（systemd
`EnvironmentFile=`）与 `/opt/zhitu/.env`，两份同内容。自检：

```powershell
python -c "import json;from src.agent import llm;print(llm.state())"   # reason 为空即三件齐
```

**不想每次手贴 key**：用 `scripts/llm_key.ps1` 存一次，之后随时带 key 跑命令。它把 key 用
Windows DPAPI 加密后放在 `%LOCALAPPDATA%\zhitu\llm.key.dat`（不在工程目录、不进 zip，只有
本机 + 当前用户能解开），并顺带设 `ZHITU_LLM_ENABLED=1`，所以**不用改 config.yaml**：

```powershell
# Windows PowerShell 5.1（系统自带蓝窗口）里没有 pwsh，用 powershell -ExecutionPolicy Bypass -File；
# PowerShell 7 里把 powershell 换成 pwsh 即可。也可以直接双击 scripts\set_llm_key.bat。
powershell -ExecutionPolicy Bypass -File scripts\llm_key.ps1 set       # 粘贴一次，不回显、不进命令历史
powershell -ExecutionPolicy Bypass -File scripts\llm_key.ps1 status    # 只看状态，不打印 key
powershell -ExecutionPolicy Bypass -File scripts\llm_key.ps1 run python scripts\smoke_llm.py
powershell -ExecutionPolicy Bypass -File scripts\llm_key.ps1 run python _run5000.py
. .\scripts\llm_key.ps1                                   # 点号调用：注入当前窗口
powershell -ExecutionPolicy Bypass -File scripts\llm_key.ps1 clear     # 不用了删掉
```

边界要说清：DPAPI 防的是"文件被拷到别的电脑"和"别的 Windows 账户读取"，不防"同一账户下的
其他进程"。key 只要在可用状态，本机上任何以你身份运行的程序（包括 AI 助手的终端）都能调用它；
怕这个就别长期存，用完 `clear`，需要时再 `set`。

- 接的是 DeepSeek（`https://api.deepseek.com`、`deepseek-chat`）或火山方舟（把 `provider` 改 `ark`、
  `base_url` 换 `https://ark.cn-beijing.volces.com/api/v3`、`model` 填推理接入点 ID、`api_key_env` 改 `ARK_API_KEY`），
  两者都是 OpenAI 兼容协议，代码不动。
- 模型只做三件事：**语义字段补全（业务方向、痛点）、方案措辞、依据归纳**。数字字段、分位、预算、风险分档一律
  由工具链算，模型不许改——它不可校准、不可复现，拿它报概率是自欺。
- 补出来的值必须带"文档第 N 段"，对不上就丢弃；模型失败重试 2 次后回落规则结果，抽取不会因此报错。
- 每次调用写 `data/processed/llm_calls.jsonl`（时间、用途、耗时、token、成败），验收要的"调用次数与用途"直接统计。
- **开了模型要重跑 `eval.py`**：单次提示那条路径不再全 0，对照更真实；但同一文档两次输出可能不同，
  报告里要写清"温度 0 + 重试 2 次 + 失败降级"这套压随机性的做法。


## 依赖分层（别再往 requirements.txt 里塞重包）

| 文件 | 用途 | 装在哪 |
| --- | --- | --- |
| `requirements.txt` | 起服务：Flask / PyYAML / python-docx / gunicorn（仅 Linux） | 服务器必装 |
| `requirements-data.txt` | pandas / numpy / Pillow，重建数据时用 | 本机 |
| `requirements-dev.txt` | scikit-learn / xgboost，算法实验用 | 本机 |
| `requirements-ocr.txt` | winocr / pywin32，仅 Windows 图像通道 | 本机 |
| `requirements-collect.txt` | selenium / sentence-transformers / torch，采集与句向量 | 本机（含 288MB torch，不上服务器） |

上一版把 torch、selenium、pywin32 全塞进 `requirements.txt`，Linux ECS 上 `pip install` 会因
pywin32 无 Linux 轮子直接失败，2 核 4G 也背不动 288MB 的 torch —— 这是本轮修掉的部署阻断点。

## 目录与所有权

```
config.yaml                 唯一配置源，改它必须单独一次提交并写清影响
data/mock/                  可复现演示基线，评测数字以它为准
data/real/                  R1–R3 实采 + 官方基准（3,167 条市场样本、251 格分位）
data/raw/                   原始数据只增不改；raw/uploads/ 存上传文档（278MB 原始 CSV 不进部署包）
data/processed/             清洗产物、eval 结果、导出件、技能簇
deploy/                     Nginx / Gunicorn / systemd / 一键脚本 / 部署说明
docs/api.md                 前后端唯一对接依据，接口变更必须同步这里
docs/data_dict.md           数据字典与口径
src/common/                 配置、错误码、两层返回壳
src/agent/tools.py          五个工具，签名冻结（只许追加字段）
src/agent/extract.py        文档解析与字段抽取（规则层，带 evidence 定位）
src/agent/orchestrator.py   推演循环与八块组装
src/agent/scenarios.py      S1–S10 评测场景
src/web/app.py              应用工厂，只注册路由
src/web/api/routes.py       七个接口，只做校验与包装
src/web/export_docx.py      docx 排版渲染器（宋体 + eastAsia + 表格不跨页）
src/web/templates/          四个页面（前端独占）
src/web/static/             样式、脚本、离线兜底快照（demo_plan / demo_context / demo_market）
scripts/                    数据构建、评测、冒烟、审计（见下）
```

依赖方向单向：`common ← collectors → pipeline → agent → web`，**禁止反向 import**。

## 三条不能破的约定

1. **金额单位是元。** 90 万传 `900000`，万元只在展示层换算。
2. **两层返回壳不许混。** 工具层 `ok/data/error`，接口层 `code/data/msg`。
3. **降级必须如实标注。** `fallback_level` 为 2/3/4 时界面必须显示对应中文口径，
   样本低于 30 条必须标"仅参考"——否则就是把降级数据当标准口径用。

## 评测读数怎么讲

`scripts/eval.py` 的三条路径不是摆样子，差值就是结论（数字见 `data/processed/eval/eval_result.csv`）：

- **规则基线**预算合规 0.6，看着漂亮，但达价率只有 0.4 —— 六成岗位报价低于市场 P50，按这个价招不到人。这是假合规。
- **完整 Agent** 合规同为 0.6，达价率 0.467、风险覆盖 0.483、依据完整度 0.99 —— 合规没变，但方案能落地、每条有出处。
- **单次提示**（关工具）全项为 0：没有工具就没有方案，这条支撑"为什么必须有工具链"。
- **消融去市场数据**：薪资合理率与达价率归零（0 / 0.567），证明市场数据决定薪资结论。
- **消融去风险模型**：风险覆盖率归零、其余不变，证明风险模块是独立贡献。

> 达价率 0.4 与 0.467 的区别要在报告里讲清：差的是"报价是否达到市场 P50"，不是合规率。

## 算法实验读数怎么讲

`scripts/algo_review.py` 在 IBM HR 1,470 条上做五折交叉验证：

- **逻辑回归** AUC 0.8243±0.0231、前 25% 召回 0.6416、单次训练 19ms —— 最好也最快，小样本近似线性可分时加复杂度只会加过拟合。
- **随机森林** AUC 0.8103、召回 0.6757 —— 召回最高，所以排序用 LR 打分、RF 交叉验证。
- **XGBoost** 0.8158 / 141ms；**HistGradientBoosting** 0.7958 / 663ms，都跑不赢 LR。
- 旧仪表板 AUC 0.809、召回 64.4% 不可复现，只能标"历史对照"，不能当自己的结果。

## 已知缺口

- 抽取只走规则，大模型语义补全未接（`is_semantic_mock: true`）
- 留人金额依赖 `headcount_by_family`，缺了只给动作不给钱（前端已红框提示并给补录入口）
- 官网 200 条岗位无薪资字段，只能做族结构与技能需求
- `data/real/ingest_report.json` 是 11-24 首轮接入记录（platform 20 条那批），**不代表当期规模**；
  当期规模以 `data/real/market_samples.json` 与 `data/real/profiles.json` 计数为准
- 上传件与导出件按 `config.yaml` 的 `file_retention_days`（默认 7 天）保留，进程首次请求时清一次；
  到期后重新导出即可，前端下载失败会提示"文件不存在或已清理"
- `human_check.csv` 是人工对照空表，需三名成员盲评后填写，**不许预填**
- 导出的 docx 目录是 Word 域：本机有 Word 会自动更新页码，没有则打开后 Ctrl+A、F9
- 工程没有 `.git`，无法做分支合并；要恢复版本管理需 `git init` 后重建历史

## 交接口径

- 前端只读接口，不读 CSV；接口结构以 `docs/api.md` 为准
- 页面参数一律从 `config.yaml` / `/api/health` 取，不在模板里写死数字
- 对外数字必须与 `data/processed/eval/eval_result.csv` 一致，改一处要改到底
