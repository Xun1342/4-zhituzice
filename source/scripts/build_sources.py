# -*- coding: utf-8 -*-
"""生成 data/sources.csv：全项目唯一的来源台账（计划书 5.2 / 第十二章）。

原则：
1 只登记真实用过的源；用了多少条、落在哪个文件，由脚本现算，不手填。
2 登记了但本轮没用上的（福州市统计局、统计年鉴、BOSS/拉勾）如实标 registered_unused，
  不写成"已使用"。
3 A 级必须带 URL；B 级只能做市场样本，不得作为结论唯一依据；C 级仅演示自造。
"""
import csv
import json
from collections import Counter
from pathlib import Path

R = Path(r"C:\Users\Wu\Desktop\zhitu-zhice")
OUT = R / "data" / "sources.csv"

iw = json.loads((R / "data/real/industry_wage.json").read_text(encoding="utf-8"))
iw_rows = iw.get("rows") or []
iw_regions = Counter(str(x.get("region")) for x in iw_rows)
iw_urls = sorted({str(x.get("source_url")) for x in iw_rows if x.get("source_url")})

cf = json.loads((R / "data/real/companies_full.json").read_text(encoding="utf-8"))
comps = cf.get("companies") or []
hk = [c for c in comps if str(c.get("stock_code", "")).endswith(".HK")]
a_share = [c for c in comps if not str(c.get("stock_code", "")).endswith(".HK")]

ms = json.loads((R / "data/real/market_samples.json").read_text(encoding="utf-8"))
ms_rows = ms if isinstance(ms, list) else (ms.get("samples") or [])
ms_cnt = Counter(str(x.get("source")) for x in ms_rows)

kb = [json.loads(l) for l in (R / "data/real/kb.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
kb_cnt = Counter(str(k.get("kind")) for k in kb)

official = R / "data/real/official_jobs_enriched.csv"
off_n = sum(1 for _ in official.open(encoding="utf-8-sig")) - 1 if official.exists() else 0

ROWS = [
    dict(source_id="S01", name="国家统计局·国家数据", level="A", type="统计接口",
         url="https://data.stats.gov.cn",
         license="政府公开信息，免费查询；引用须标注来源与年份",
         fields="行业平均工资、就业人员数、年度", access="网页逐项查询",
         used_in="", status="registered_unused",
         note="本轮全国参考分位（profiles 的 NATIONAL 7 行）由市场样本聚合，不是本接口数值；"
              "登记备查，不冒充已用，待补全国接口数值后再改状态"),
    dict(source_id="S02", name="人力资源和社会保障部·企业薪酬调查信息", level="A", type="分位校验",
         url="https://www.mohrss.gov.cn/SYrlzyhshbzb/laodongguanxi_/fwyd/202607/t20260708_579822.html",
         license="政府公开信息，引用标注来源与年份",
         fields="职业中类 P25/P50/P75（万元/年）", access="网页抓取一次，结果落 ingest_report.json",
         used_in="data/real/ingest_report.json（national_mohrss 段，用于校验本地分位不跑偏）",
         status="used", note="只做校验，不当报价依据"),
    dict(source_id="S03", name="福建省统计局·城镇单位就业人员年平均工资", level="A", type="统计公报",
         url="；".join(iw_urls),
         license="政府公开信息，引用标注来源与年份，不二次分发",
         fields="行业平均工资、增长率、年度", access="网页表格，人工转录",
         used_in=f"data/real/industry_wage.json（福建 {iw_regions.get('福建省', 0)} 行，2024/2025 两年）",
         status="used", note="行业工资趋势段的三段数据来源"),
    dict(source_id="S04", name="福州市统计局", level="A", type="统计公报",
         url="http://tjj.fuzhou.gov.cn",
         license="政府公开信息，引用标注来源与年份",
         fields="本地行业工资（计划用）", access="网页查询",
         used_in="", status="registered_unused",
         note="本轮未取到可用表格，报价仍用省级与市场样本；登记备查，不冒充已用"),
    dict(source_id="S05", name="巨潮资讯网（A 股年报）", level="A", type="年报原文",
         url="http://www.cninfo.com.cn",
         license="公开披露文件，引用标注公司、年度、页码，不二次分发 PDF",
         fields="员工人数、支付给职工的现金、营业收入、研发人员占比",
         access="按公司代码检索年度报告 PDF，PyMuPDF 取表",
         used_in=f"data/real/companies_full.json（A 股 {len(a_share)} 家）",
         status="used", note="每家公司 source_url 已写入 companies_full.json，可逐条回溯"),
    dict(source_id="S06", name="香港交易所披露易（港股年报）", level="A", type="年报原文",
         url="https://www.hkexnews.hk",
         license="公开披露文件，引用标注公司、年度、页码，不二次分发 PDF",
         fields="雇员总数、雇员福利开支、营业收入",
         access="按股票代码检索年报 PDF；港币列示先按当年平均汇率折算",
         used_in=f"data/real/companies_full.json（港股 {len(hk)} 家）；data/images/hk_nd/ 年报截图 3 张",
         status="used", note="腾讯「雇员福利开支」口径不可比，已按计划书剔除，不进人均比较"),
    dict(source_id="S07", name="上交所 / 深交所", level="A", type="原始披露场所",
         url="http://www.sse.com.cn；http://www.szse.cn",
         license="公开披露文件",
         fields="与巨潮同一批年报", access="本轮经巨潮镜像获取，未直接调两所接口",
         used_in="", status="registered_mirror",
         note="登记为原始披露场所，实际取数走巨潮；不重复计一次来源"),
    dict(source_id="S08", name="统计局年度页表格截图（图像源）", level="A", type="图像/OCR",
         url="；".join(iw_urls),
         license="政府公开信息截图，仅存档比对，不二次分发",
         fields="行业平均工资表（2024、2025 两页）", access="浏览器截表格区域 → 本机 OCR → 与接口值逐一比对",
         used_in="data/images/r3_stats/fj2024.png；data/images/r3_stats/fj2025.png；"
                 "data/processed/r3_stats_ocr_compare.json；data/processed/r3_stats_ocr_compare.md",
         status="used", note="项目「图像类异构数据」的正式证据，非可选校验"),
    dict(source_id="S09", name="IBM HR Analytics Attrition（Kaggle 开源）", level="开源", type="风险先验",
         url="https://www.kaggle.com/datasets/pavansubhasht/ibm-hr-analytics-attrition-dataset",
         license="Kaggle 公开数据集（社区许可），仅作特征先验",
         fields="1,470 条员工记录、237 条离职、岗位/职级/满意度等特征",
         access="下载 CSV，离线训练，产物落 data/processed/algo_review 与 family_risk_prior.json",
         used_in="data/real/family_risk_prior.json；data/real/model_calibration.json；data/processed/algo_review/",
         status="used", note="外部样本只提供排序先验；企业未填离职数据时只给分档不给比例"),
    dict(source_id="S10", name="中国统计年鉴", level="A", type="年鉴",
         url="https://www.stats.gov.cn/sj/ndsj/",
         license="政府公开信息，引用标注年份",
         fields="行业就业与工资（计划用）", access="网页查询",
         used_in="", status="registered_unused", note="本轮未取数，登记备查"),
    dict(source_id="S11", name="智联招聘·天池数据集", level="B", type="招聘平台样本",
         url="https://tianchi.aliyun.com/dataset/",
         license="平台公开数据集，仅用于市场样本聚合，不对外分发原始记录",
         fields="岗位名、城市、薪资、技能、JD 文本", access="离线 CSV，按 19 字段契约清洗",
         used_in=f"data/real/market_samples.json（{ms_cnt.get('zhilian_tianchi', 0)} 条）",
         status="used", note="只做分位样本，不用单条记录下结论"),
    dict(source_id="S12", name="猎聘（福建/福州在招岗位）", level="B", type="招聘平台样本",
         url="https://www.liepin.com",
         license="公开岗位卡片信息，仅采集卡片字段，不采简历与联系方式",
         fields="岗位名、城市、薪资、技能", access="限速抓取岗位卡片，遇验证码即停",
         used_in=f"data/real/market_samples.json（{ms_cnt.get('liepin_fujian', 0) + ms_cnt.get('liepin_fuzhou', 0)} 条）",
         status="used", note="地方样本主力；限速与熔断记录见采集日志"),
    dict(source_id="S13", name="牛客网·校招岗位", level="B", type="招聘平台样本",
         url="https://www.nowcoder.com",
         license="公开岗位卡片信息",
         fields="岗位名、城市、薪资、技能", access="按公司页抓取，失败即熔断",
         used_in=f"data/real/market_samples.json（{ms_cnt.get('nowcoder_school', 0)} 条）",
         status="used", note="校招样本偏低薪，分位时与社招分层统计"),
    dict(source_id="S14", name="深圳开放数据平台", level="B", type="政府开放数据（岗位）",
         url="https://opendata.sz.gov.cn",
         license="政府开放数据许可，允许再利用",
         fields="岗位名称、薪资区间、区域", access="下载 CSV",
         used_in=f"data/real/market_samples.json（{ms_cnt.get('sz_opendata', 0)} 条）",
         status="used", note="异地对标样本，用于验证口径而非本地报价"),
    dict(source_id="S15", name="企业官网招聘页（网易/用友等）", level="B", type="企业公开岗位",
         url="https://hr.163.com；https://www.yonyou.com",
         license="企业公开岗位页面，仅采公开卡片",
         fields="岗位名、职责、要求、技能、发布时间、原始链接", access="按官网列表页抓取，字段按 19 字段契约",
         used_in=f"data/real/official_jobs_enriched.csv（{off_n} 条）；data/real/skill_demand.json",
         status="used", note="R1 数据；技能聚类与岗位族边界的证据"),
    dict(source_id="S16", name="《中华人民共和国劳动合同法》", level="A", type="法规原文",
         url="https://www.mohrss.gov.cn/xxgk2020/fdzdgknr/zcfg/fl/202011/t20201102_394622.html",
         license="法律法规，公开引用",
         fields="试用期、工资支付、解除条款", access="人社部法规页原文，逐条入库",
         used_in=f"data/real/kb.jsonl（policy 类 {kb_cnt.get('policy', 0)} 条）",
         status="used", note="知识库三类来源之一；检索命中必须带条文定位"),
    dict(source_id="S17", name="内部人事规范示例（本项目自造）", level="C", type="演示文档",
         url="（无外部来源，本地自造）",
         license="本项目自造，仅演示用，不对外分发",
         fields="薪酬带宽、审批阈值、留人动作", access="手写入库",
         used_in=f"data/real/kb.jsonl（caliber 类 {kb_cnt.get('caliber', 0)} 条）",
         status="used", note="计划书允许的内部人事规范示例；页面已标注「非法规」，不得当合规依据"),
    dict(source_id="S18", name="BOSS 直聘 / 拉勾（渠道建议引用）", level="B", type="渠道信息",
         url="https://www.zhipin.com；https://www.lagou.com",
         license="仅引用渠道名称，不采数据",
         fields="渠道名称", access="不采集",
         used_in="", status="registered_unused",
         note="只出现在执行路径的渠道建议文案里，未取任何数据，登记以免误认为已采"),
]

HEAD = ["source_id", "name", "level", "type", "url", "license", "fields", "access",
        "used_in", "status", "note"]
OUT.parent.mkdir(parents=True, exist_ok=True)
with OUT.open("w", encoding="utf-8-sig", newline="") as f:
    w = csv.DictWriter(f, fieldnames=HEAD)
    w.writeheader()
    for r in ROWS:
        w.writerow(r)

print("wrote", OUT, OUT.stat().st_size, "bytes")
print("rows", len(ROWS), "level", Counter(r["level"] for r in ROWS))
print("status", Counter(r["status"] for r in ROWS))
print("industry regions", dict(iw_regions))
print("kb kinds", dict(kb_cnt))
print("market", dict(ms_cnt), "official", off_n)
