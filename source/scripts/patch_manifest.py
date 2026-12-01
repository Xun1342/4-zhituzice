"""给 manifest 补 R1-5 要求的完整段落：字段字典、合规声明、已知问题、版本。
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
P = ROOT / "data" / "raw" / "official" / "manifest.json"
man = json.loads(P.read_text(encoding="utf-8"))

man["version"] = "R1-v1.1"
man["crawl_window"] = "2026-11-24T14:20+08:00 ~ 2026-11-24T18:40+08:00"
man["schema"] = {
    "job_id": "岗位唯一标识。官方接口原值（腾讯 PostId、北森 jobAdId）；取不到时用 子域名-md5前8位 兜底",
    "company": "招聘企业名称，取自来源站点所属公司，不取自 JD 正文",
    "job_title": "岗位名称原样保留，不做删减或改写",
    "job_family": "岗位族，八枚举：后端/前端/算法/数据/测试/运维/产品/UI，由标题关键词 + 来源分类字段判定",
    "city": "岗位所在城市，二级市名，不带『市』，已丢弃海外与远程岗位",
    "duty": "工作职责正文，取自详情页『工作职责/岗位职责』段落，保留原文",
    "requirement": "任职要求正文，取自详情页『任职资格/任职要求/职位要求』段落，取自不到的置空",
    "skills": "技能标签，用 | 分隔，由标题、职责、要求三段抽取，词表见 skill_dict.csv",
    "publish_time": "发布时间，统一 YYYY-MM-DD；来源只给相对时间的置空，不推算",
    "url": "详情页可回访地址（凭证之一）",
    "crawl_time": "采集时刻，ISO8601 带时区（凭证之一）",
    "raw_hash": "职责+要求正文字符串的 md5 前 8 位（凭证之一），用于比对是否被改动",
}
man["compliance"] = {
    "只采公开信息": "全部数据来自企业公开招聘页面的公开岗位描述，不涉及任何登录后才可见的内容",
    "不采个人信息": "不采集、不存储任何个人简历、联系方式、身份证号等个人信息",
    "不绕过访问控制": "遇登录墙、验证码、WAF 拦截即停止并如实记录，不做绕过",
    "频率控制": "单站单线程、请求间隔 ≥1.2 秒，未做并发压测",
    "用途限定": "仅用于福州大学《数据采集与融合技术实践》课程项目，不对外分发原始数据",
}
man["known_issues"] = [
    "福州仅 4 条：星网锐捷当期社招为 0 个岗位（页面明示），新大陆 11 个社招中仅 1 个软件岗，网龙 15 个中仅 3 个软件岗",
    "科大讯飞、新大陆、网龙不公示薪资，salary_text 为空；东软公示月薪，已折算为万元/年写入附表",
    "东软有 4 条 JD 原文仅 3–18 字，无法支撑技能抽取，已移入 dropped 不计入主表",
    "产品族 175 条全部来自腾讯 CategoryName=产品，含游戏策划、产品运营，与『软件产品经理』口径不完全等同，用于技能需求统计时需标注",
    "requirement 4 条为空：腾讯该岗位详情接口未返回任职要求字段",
    "publish_time 1.25% 为空：北森 zhiye 列表页未展示发布时间",
    "行业口径偏大厂：腾讯占 586/639（91.7%），不能直接代表中小软件企业，定价环节已改用统计局面板数据做锚点",
]
man["dropped_files"] = {
    "zhiye_dropped.csv": "139 条非软件岗（游戏策划/美术/会计/销售等）丢弃明细，含公司、标题、原因",
}

P.write_text(json.dumps(man, ensure_ascii=False, indent=2), encoding="utf-8")
print("manifest 段落已补全，键：", list(man.keys()))
print("schema 字段数:", len(man["schema"]), "| known_issues:", len(man["known_issues"]))
