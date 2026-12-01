# 职途智策 · 招聘 Agent 决策系统

一句话进来，出三档能签的方案：城市、招谁几个、预算多少，系统按在岗分布、市场薪酬分位、流失风险算总成本，给出「按计划招 / 降一档 / 少招一人」三版对比，并标出每版失去什么。

线上演示：<http://121.36.74.98/studio>（评审账号见课程提交说明，仓库不存放密码）

## 仓库结构

| 目录 | 内容 |
|---|---|
| `source/` | 可运行源码：Flask 后端、`/studio` 对话推演、Agent 编排、数据管道脚本、部署配置 |
| `data/processed/` | 建模产物：薪酬分位、24 格画像、企业样本、校准参数 |
| `data/raw/` | 采集与整理后的数据：官网岗位、统计局截图、年报 PDF、合并表 |
| `data/raw-large/` | 两个超大原始表，7z 压缩存放，见下方「大数据」 |
| `data/samples/`、`data/mock/`、`data/test/` | 少量样例与测试夹具，保证不接外部数据也能跑 |
| `docs/` | R5–R24 每轮改了什么、口径与来源、每日进展 |
| `deliverables/reports/` | 项目报告书、计划书、建议书样张 |
| `deliverables/slides/` | 13 页 / 20 页汇报、5 分钟讲稿 |
| `deliverables/screenshots/` | R7–R24 真实页面截图 |
| `deliverables/packages/` | R24 部署包（24.1 MB，线上同版本） |
| `archive/rounds/` | R1–R4 历史轮次的采集与分析材料 |
| `archive/team/` | 队员提供的原始材料与模拟企业文档 |

## 快速启动

在仓库根目录执行（源码在 `source/`，数据在 `data/`，程序会自动识别两种目录布局）：

```bash
# Windows PowerShell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r source\requirements.txt
$env:DEEPSEEK_API_KEY="sk-..."      # 可跳过，不配也能跑
python source\_run5000.py

# macOS / Linux
python3 -m venv .venv
source .venv/bin/activate
pip install -r source/requirements.txt
export DEEPSEEK_API_KEY=sk-...      # 可跳过
python source/_run5000.py
```

打开 `http://127.0.0.1:5000/studio`（换端口用 `ZHITU_PORT=5055`）。只依赖 Flask / PyYAML / python-docx，不装 torch、不连 MySQL。

不配 key 也能跑：自由问答走规则兜底，抽取走规则解析，三档方案和所有金额不受影响。

**数据集开关**：默认 `mock`（可复现演示基线）；要与线上页面、交付截图完全一致，加 `ZHITU_DATASET=real`（Windows：`$env:ZHITU_DATASET="real"`）再启动。

**一条验收基准**：福州，118 人公司，招 3 个后端开发（中级），预算 90 万 → A/B/C 总成本应为 **78.7 / 72.9 / 59.5 万**（`/studio` 点第一个示例或调 `POST /api/studio/plan`）。数字对得上，说明数据层与推演链路都正常。

生产部署见 `source/deploy/README.md`（gunicorn + systemd + Nginx，端口 8001 反代 80）。

## 大数据（未直接入库的两个原表）

GitHub 单文件上限 100 MB，下面两个原表压缩后仍超限，因此放了 7z 归档，用时解压：

| 归档 | 解压后 | 说明 |
|---|---|---|
| `data/raw-large/zhilian_jobs_csv.7z` | `zhilian_jobs.csv`（278 MB） | 智联招聘岗位原始表，R2 数据层输入 |
| `data/raw-large/table2_jd_txt.7z` | `table2_jd.txt`（274 MB） | 课程大数据集 JD 表，字段与岗位文本来源 |

```bash
7z x data/raw-large/zhilian_jobs_csv.7z -odata/raw/r2
7z x data/raw-large/table2_jd_txt.7z -odata/raw-large
```

不装 7z 的话，`data/processed/` 里的分位、画像和校准参数已经是从这两张表算出来的结果，直接跑系统不需要原表。

## 三档口径

- A 按计划招：编制、要求不降，按市场 P50 报价。
- B 降一档：级别降一级，人数不变，省的是人均成本，代价是产出当量下降。
- C 少招一人：砍一个编制，总成本最低，代价是交付节奏。

所有金额分两个口径：**年现金**（对外报价）与**含社保公积金全成本**（系数 1.25）。页面和导出里都标了口径，不混着说。

## 文档索引

- `docs/00_先读我.md`：项目定位、演示路径、交付清单
- `docs/R24_人数可改与验收_2026-12-01.md`：最新一轮，人数增删改、自由问句路由、验收结果
- `docs/R23_自由对话与整句解析_2026-12-01.md`：整句解析与口语数词
- `docs/R22_自由问答与档位口径_2026-12-01.md`：接入模型自由问答
- `docs/R21_对话推演改版_2026-12-01.md`：`/studio` 左右分栏改版
- `docs/R5`–`docs/R20`：早期数据层、前端、合规、留人、导出各轮
- `docs/01_口径与源/`：数据来源台账、口径说明、每日进展

## 未入库的内容

- `.env`（模型 key）与部署凭据，公开仓库不放。
- `data/raw/uploads/`：运行时上传的需求文档，含用户材料，不入库。
- 运行缓存、决策日志库、导出文件：本地生成，`.gitignore` 已排除。

## 说明

数据来自公开招聘网站、统计年鉴、上市公司年报与课程提供的大数据集，仅用于课程项目与本地演示，不二次分发原始简历或企业敏感信息。
