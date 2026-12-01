"""生成 R1-1 入口探测表（utf-8-sig）。

数据全部来自本轮实测（scripts/_probe_r1*.py 十一次探测的记录），不引用二手结论。
"""
from __future__ import annotations

import csv
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "data" / "processed" / "r1_probe"
OUT.mkdir(parents=True, exist_ok=True)

HEADER = ["公司", "页面地址", "类型", "可获取字段", "是否需要登录", "结论", "实测证据"]

ROWS = [
    ["腾讯", "https://careers.tencent.com/search.html", "静态壳页 + 可直连 JSON 接口",
     "岗位名/城市/类别/事业群/职责全文/要求年限/更新时间/详情页 URL", "否", "可采",
     "页面 2,238B 无数据；接口 POST /tencentcareer/api/post/Query 直返 JSON，Count=2,073"],
    ["泛微", "https://www.weaver.com.cn/recruit/social.html", "静态 HTML 列表 + 静态详情页",
     "岗位名/部门分类/岗位职责/职位要求", "否", "可采（量小，9 条）",
     "列表页 22,966B 含 9 个 <a href=job1.html?link=N><span>岗位名</span>；详情页 14,324B 含职责正文"],
    ["用友", "https://career.yonyou.com/SU67ac41886202cc7916ae3029/pb/index.html", "SPA（Hotjob 托管）+ WAF 拦截",
     "无（直连拿不到）", "否", "放弃直采，需浏览器渲染",
     "页面 3,734B 实为 WAF 拦截页（内联 block_url_tips）；接口 POST /positionInfo/listPosition/ 恒返 405"],
    ["顶点软件", "https://wecruit.hotjob.cn/SU62d669e0bef57c0f7dbabacf/pb/social.html", "SPA（Hotjob 托管）+ WAF 拦截",
     "无（直连拿不到）", "否", "放弃直采，需浏览器渲染",
     "页面 3,738B 同为 WAF 拦截页；与用友 vendor.js 哈希一致，同一套前端"],
    ["金蝶", "https://app.mokahr.com/campus-recruitment/kingdeehr/166565", "SPA（Moka 托管）",
     "无（直连拿不到）", "否", "放弃直采，需浏览器渲染",
     "页面 82,391B，内嵌配置见 siteId=166565；无 jobName/jobId 字段；/api/outer/list 等候选全 404"],
    ["科大讯飞", "https://iflytek.zhiye.com/social", "SPA（北森 zhiye）",
     "无（直连拿不到）", "否", "放弃直采，需浏览器渲染",
     "campus.iflytek.com 302 到 zhiye；页面 33,823B，未知 /api/ 路径统一回落首页，已知接口 500"],
    ["网龙", "https://nd.zhiye.com/social", "SPA（北森 zhiye）",
     "无（直连拿不到）", "否", "放弃直采，需浏览器渲染",
     "hr.nd.com.cn 302 到 nd.zhiye.com；页面 45,049B 仅门户配置，无岗位字段"],
    ["新大陆", "https://newland.zhiye.com/social", "SPA（北森 zhiye）",
     "无（直连拿不到）", "否", "放弃直采，需浏览器渲染",
     "newlandcomputer.com 502，正确入口 newland.com.cn；官网直挂 newland.zhiye.com，页面 33,180B 无数据"],
    ["星网锐捷", "https://www.star-net.cn/career/", "静态导航页 → SPA（北森 zhiye）",
     "仅栏目文案", "否", "放弃直采，需浏览器渲染",
     "导航页 27,629B，社招/校招按钮 window.open('https://starnet.zhiye.com/')；zhiye 页 17,143B 无数据"],
    ["东软", "https://www.neusoft.com/cn/careers/", "静态介绍页 → SPA（北森 zhiye）",
     "仅栏目文案", "否", "放弃直采，需浏览器渲染",
     "介绍页 114,706B；岗位入口为 neusoft-career.zhiye.com/social 与 neusoft-campus.zhiye.com"],
    ["中科软", "http://www.sinosoft.com.cn/", "无法访问（连接超时）",
     "无", "—", "放弃",
     "首页与 /join、/hr、/rlzy 连续三次 ConnectTimeout；/rlzy 单次返回 404"],
    ["软通动力", "https://career.isoftstone.com/", "自建 SPA（无岗位列表）",
     "无", "否", "放弃直采，需浏览器渲染",
     "页面 40,659B 无岗位关键词，仅 jQuery 与 yzb.js；官网校招页 168,823B 同样无岗位数据"],
]

NOTES = """
# R1-1 入口探测说明

## 结论
十二家里只有 **2 家** 能靠 HTTP 直连拿到岗位正文：腾讯（JSON 接口，2,073 条）、泛微（静态 HTML，9 条）。
其余 10 家不是"页面没内容"，而是被平台化：要么挂在 Hotjob / Moka / 北森 zhiye 这三个招聘 SaaS 上，
首屏由前端渲染；要么直接被 WAF 拦在门外（用友、顶点的响应体里写着"您的请求ID是"，是拦截提示页）。

## 和上一版探测表的差别
上一版把用友/金蝶/讯飞/软通/顶点记为"需渲染"，依据是 html_len 只有 145/34/9 字节。
那是 WAF 或跳转壳的长度，不是真实页面 —— 这次的证据是：抓到的 3,734 字节里含 `block_url_tips`，
是拦截模板，说明对方根本没把页面给出来。这个区别很重要：拦截页说明"换个 UA 也未必有用"，
壳页说明"换个路径还有机会"。所以本版对每家的结论都附了判据。

## 平台归属（这是下一轮能否开锁的关键）
| 平台 | 公司 | 站点 |
|---|---|---|
| Hotjob（旺才） | 用友、顶点软件 | career.yonyou.com / wecruit.hotjob.cn |
| Moka | 金蝶 | app.mokahr.com |
| 北森 zhiye | 科大讯飞、网龙、新大陆、星网锐捷、东软 | *.zhiye.com |

一句话：**十二家里有七家共用三个招聘 SaaS**。想把它们采下来，不是重新写十二个爬虫，
而是攻三个平台的前端接口，或者用浏览器渲染一次、把渲染后的 DOM 取下来。
这两条都比现在硬猜接口省事，但都不在今天这一轮里做。

## 没做成的原因，逐条记
1. Hotjob：前端 JS 里已经把接口写明了（`/positionInfo/listPosition/` + 站点 ID），
   但请求一律返回 405，且页面本身是 WAF 拦截页 —— 说明这层拦截在网关，不在参数。
2. 北森 zhiye：未知的 `/api/*` 路径会回落到 SPA 首页（45,049 字节，等于首页大小），
   已知的老接口 `/api/JobAd/GetJobAdList` 返 500，说明该接口已下线。新接口名在业务 chunk 里，
   当前页面只加载了 62KB 的壳 chunk，没带业务代码。
3. Moka：页面内嵌的是门户配置（主题、导航、siteId），没有岗位数组；`/api/outer/*` 全 404。

## 下一步建议（按性价比排序）
1. **先把腾讯吃满**：接口 Count=2,073，现在只采了 200 条（10%）。这是唯一确定的增量，
   且字段里自带职责全文，能把 requirement 空值率从 99.5% 压下来。
2. **泛微 9 条全采**：量不大，但它是唯一一家"静态页可解析"的软件公司，作为异构数据类型的实证有意义。
3. 若要补福州样本（网龙/星网锐捷/顶点/新大陆），只能上浏览器渲染；
   本项目 11-30 前不安排，写进"已知缺口"即可 —— 编造城市比缺城市严重得多。
"""


def main() -> int:
    csv_path = OUT / "R1-1_入口探测表.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(HEADER)
        w.writerows(ROWS)
    (OUT / "R1-1_入口探测说明.md").write_text(NOTES.strip() + "\n", encoding="utf-8")
    print(f"写出 {csv_path}（{len(ROWS)} 行）")
    print(f"写出 {OUT / 'R1-1_入口探测说明.md'}")
    for r in ROWS:
        print(f"  {r[0]:6} {r[5]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
