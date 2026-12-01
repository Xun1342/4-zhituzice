# 设计素材台账（前端图片与字体）

> 本表只登记「页面视觉素材」，不登记数据来源。数据来源见 `data/sources.csv`（由 `scripts/check_sources.py` 校验），两者不混。
> 最后更新：2026-11-27（R14 前端改版）

## 一、为什么换掉上一批图

R13 之前站点上的三张配图是模型生成图（`desk_long_table.webp` / `city_bw_air.webp` / `desk_laptop_prep.webp`），问题有三：

1. 生成图的光影与实景不一致，放在"投研/咨询报告"风格的页面上会显得假；
2. 无法给出可核验的来源与许可，交付材料里说不清出处；
3. 图内文字与场景细节常有硬伤（例如杯子数量、桌面材质与说明不符）。

本轮改为使用 Unsplash 上的实拍照片（Unsplash License，允许免费用于商业与非商业用途，不强制署名）。旧图已移入 `src/web/static/img/_legacy_ai/` 归档，页面不再引用，也不参与打包。

## 二、当前在用的三张照片

| 文件名 | 尺寸 | 体积 | 用在 | 主体 |
| --- | --- | --- | --- | --- |
| `office_corridor.webp` | 1600×1068 | 72 KB | 首页 hero（`index.html`） | 现代办公楼玻璃隔断走廊，尽头是空工位 |
| `office_corridor@900.webp` | 900×601 | 32 KB | 同上（窄屏 srcset） | 同上 |
| `city_skyline.webp` | 1600×640（按 16:6.4 裁） | 211 KB | 市场页题头带（`market.html`） | 傍晚城市天际线，高层写字楼群 |
| `city_skyline@900.webp` | 900×360 | 66 KB | 同上（窄屏 srcset） | 同上 |
| `team_work.webp` | 1600×1067 | 94 KB | 求职者视角页尾图（`mirror.html`） | 长桌上几人各自对着笔记本写代码 |
| `team_work@900.webp` | 900×600 | 42 KB | 同上（窄屏 srcset） | 同上 |

### 来源与许可

| 素材 | 原始直链（Unsplash photo ID） | 许可 | 署名（页面写法） |
| --- | --- | --- | --- |
| office_corridor | `https://images.unsplash.com/photo-1497366754035-f200968a6e72` | Unsplash License | `Photo · Unsplash License` |
| city_skyline | `https://images.unsplash.com/photo-1477959858617-67f85cf4f1df` | Unsplash License | `Photo · Unsplash License` |
| team_work | `https://images.unsplash.com/photo-1522071820081-009f0129c71c` | Unsplash License | `Photo · Unsplash License` |

下载日期：2026-11-27。处理方式：原图 2200px 宽下载 → Pillow 转 WEBP（质量 72–78，method 6）→ 1600/900 两档；城市横幅额外裁成 16:6.4 以压缩体积（全宽 1600 时不裁会有 330 KB）。

许可说明：Unsplash License 允许免费下载、复制、修改、分发与商用，不要求署名（https://unsplash.com/license）。本项目仍在图注与页脚标注来源，属于自愿加注，便于评审核验。

作者名：Unsplash 的图片直链只带 photo ID，不含作者字段；本项目未臆造作者名，统一写 `Photo · Unsplash License`。若需逐张标注作者，可打开 `https://unsplash.com/photos/<photo-id>` 页面取作者名后补到本表与图注，不需要改代码。

### 选图时排除的素材

- **Unsplash+ / Getty 供稿图**：标 "Unsplash+" 的图属付费许可（订阅制），不能当作免费素材用于交付，全部排除。
- 带真实人物正脸且可能被误认为"候选人/员工"的肖像图：排除（避免暗示具体个人）。
- 含明确品牌标识、政治符号的图：排除。

## 三、字体

| 字体 | 文件 | 体积 | 许可 | 用法 |
| --- | --- | --- | --- | --- |
| DM Sans（latin 子集 400/500/700 可变） | `fonts/dm-sans-latin-400-500-700.woff2` | 36 KB | SIL Open Font License 1.1 | 正文拉丁与数字 |
| Space Grotesk（latin 子集 500/600 可变） | `fonts/space-grotesk-latin-500-600.woff2` | 22 KB | SIL Open Font License 1.1 | 标题、KPI 数字、刻度标签 |

两者随包分发，不联外网（`@font-face` 本地路径，`font-display:swap`）。中文字形走系统栈（PingFang SC / 微软雅黑 / Segoe UI），不额外打包中文字体，避免首屏体积失控。

## 四、体积与首屏

- 首页首屏图片：`office_corridor.webp` 72 KB（窄屏 32 KB），另有 `fetchpriority="high"`。
- 市场页横幅 211 KB（旧黑白航拍 330 KB），`loading="lazy"`，不在首屏关键路径。
- 三页图片文件合计 514 KB（1600 + 900 两档全算），旧图合计 498 KB；差别主要在城市横幅从 330 KB 降到 211 KB，首页仍是 72 KB，首屏不额外加载 900 档以外的资源。

## 五、复现命令

```powershell
# 重新生成三张站点素材（需 requests + Pillow）
python $env:TEMP\make_assets.py     # office / team 两档
python $env:TEMP\make_city.py       # 城市横幅裁切 + 压
```

处理脚本属一次性工具，未进仓库；如需长期复现，可从本表第二节的直链按相同参数重跑（2200px 下载 → 1600/900 → WEBP q72–78）。
