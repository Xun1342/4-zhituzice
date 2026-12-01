# -*- coding: utf-8 -*-
"""重建 market_samples.json 与 regions.json（真实数据）

market_samples 是"查市场样本"工具的数据源，给的是明细而不是分位：
  Agent 需要看到"福州后端这 30 条分别来自哪家公司、什么薪资"，才能在依据链里引用。
regions 是城市→省级区域的映射，供分位降级的第 3 级使用。
"""
import csv, json, pathlib

DELIV = pathlib.Path(r"C:\Users\Wu\Desktop\职途智策_交付物")
MAIN = pathlib.Path(r"C:\Users\Wu\Desktop\zhitu-zhice\data\raw\r2\r2_jobs_merged_v5.csv")   # v5：v4 + 福建九城 1,153 条（2026-11-25 增量）
ENR = pathlib.Path(r"C:\Users\Wu\Desktop\zhitu-zhice\data\raw\r2\r2_enriched_v5.csv")
ROOT = pathlib.Path(r"C:\Users\Wu\Desktop\zhitu-zhice")

FAMS = ["后端", "前端", "算法", "数据", "测试运维", "产品运营", "设计"]
IT = ("计算机软件", "互联网", "IT服务", "计算机硬件", "电子商务", "电子/半导体",
      "通信设备", "科技金融", "人工智能", "大数据", "云计算", "信息安全")

PROV = {
    "北京": "北京", "上海": "上海", "天津": "天津", "重庆": "重庆",
    "广州": "广东", "深圳": "广东", "东莞": "广东", "佛山": "广东", "珠海": "广东",
    "中山": "广东", "惠州": "广东", "汕头": "广东", "湛江": "广东",
    "杭州": "浙江", "宁波": "浙江", "温州": "浙江", "嘉兴": "浙江", "绍兴": "浙江",
    "台州": "浙江", "金华": "浙江", "湖州": "浙江",
    "南京": "江苏", "苏州": "江苏", "无锡": "江苏", "常州": "江苏", "南通": "江苏",
    "徐州": "江苏", "扬州": "江苏", "镇江": "江苏", "盐城": "江苏", "泰州": "江苏",
    "福州": "福建", "厦门": "福建", "泉州": "福建", "漳州": "福建", "莆田": "福建",
    "宁德": "福建", "龙岩": "福建", "三明": "福建", "南平": "福建",
    "成都": "四川", "绵阳": "四川",
    "武汉": "湖北", "宜昌": "湖北", "襄阳": "湖北",
    "西安": "陕西", "咸阳": "陕西",
    "长沙": "湖南", "株洲": "湖南", "湘潭": "湖南",
    "郑州": "河南", "洛阳": "河南",
    "济南": "山东", "青岛": "山东", "烟台": "山东", "潍坊": "山东", "临沂": "山东",
    "合肥": "安徽", "芜湖": "安徽",
    "南昌": "江西", "赣州": "江西",
    "沈阳": "辽宁", "大连": "辽宁",
    "长春": "吉林", "哈尔滨": "黑龙江",
    "石家庄": "河北", "唐山": "河北", "保定": "河北",
    "太原": "山西", "呼和浩特": "内蒙古",
    "南宁": "广西", "桂林": "广西", "柳州": "广西",
    "贵阳": "贵州", "昆明": "云南", "海口": "海南", "三亚": "海南",
    "兰州": "甘肃", "西宁": "青海", "银川": "宁夏", "乌鲁木齐": "新疆",
    "拉萨": "西藏", "香港": "香港", "澳门": "澳门", "台北": "台湾",
    # 第二批：主表实际出现但首批未覆盖的
    "信阳": "河南", "商丘": "河南", "安阳": "河南",
    "邯郸": "河北", "邢台": "河北", "张家口": "河北", "秦皇岛": "河北",
    "包头": "内蒙古", "鄂尔多斯": "内蒙古",
    "泰安": "山东", "淄博": "山东", "滨州": "山东",
    "淮安": "江苏", "遵义": "贵州", "阜新": "辽宁",
}

ind = {r["job_id"]: r.get("industry", "") for r in csv.DictReader(open(ENR, encoding="utf-8-sig"))}


def nlevel(w):
    w = w or ""
    if "应届" in w or "1年以下" in w: return "L1"
    if "1-3" in w or "1年以上" in w or "2年以上" in w: return "L2"
    if "3-5" in w or "3年以上" in w or "5年以下" in w: return "L3"
    if "5-10" in w or "5年以上" in w or "10年" in w: return "L4"
    return ""


samples, cities = [], set()
# 猎聘详情页的"线下测试创建的职位"是采集占位记录，不是真实招聘岗位：
# 混进样本会被当成一条 16.8 万的"三明前端 L4"，直接污染分位与依据链
PLACEHOLDER = ("测试创建的职位", "线下测试", "测试职位", "职位名称", "暂无职位")
for r in csv.DictReader(open(MAIN, encoding="utf-8-sig")):
    v = (r["salary_year"] or "").strip()
    if not v: continue
    f = float(v)
    if f <= 0 or f > 200: continue
    title = (r.get("job_title") or "").strip()
    if not title or any(w in title for w in PLACEHOLDER): continue
    k = ind.get(r["job_id"], "")
    if k and not any(w in k for w in IT): continue
    if not k and r["job_family"] not in FAMS: continue
    cities.add(r["city"])
    samples.append({
        "job_id": r["job_id"], "source": r["source"],
        "company": (r.get("company") or "").strip() or "未披露",
        "job_title": r["job_title"], "job_family": r["job_family"],
        "city": r["city"], "salary_year": round(f, 2),
        "work_year": r.get("work_year") or "", "level": nlevel(r.get("work_year")),
        "publish_time": r.get("publish_time") or "", "url": r.get("url") or "",
    })

samples.sort(key=lambda x: (x["city"], x["job_family"], -x["salary_year"]))
print(f"market_samples: {len(samples)} 条")
print(f"城市数: {len(cities)}")

unk = sorted(c for c in cities if not c)
regions = {c: PROV[c] for c in cities if c in PROV}
missing = sorted(c for c in cities if c and c not in PROV)
print(f"regions 覆盖 {len(regions)}/{len(cities)} 个城市，未映射: {missing}")

for d in ("real", "mock"):
    p = ROOT / "data" / d
    p.mkdir(parents=True, exist_ok=True)
    with (p / "market_samples.json").open("w", encoding="utf-8") as f:
        json.dump(samples, f, ensure_ascii=False)
    with (p / "regions.json").open("w", encoding="utf-8") as f:
        json.dump(regions, f, ensure_ascii=False, indent=1)
    print(f"写入 {p}")

from collections import Counter
c = Counter((x["city"], x["job_family"]) for x in samples)
print("\n福州各族样本条数:")
for fam in FAMS:
    print(f"  {fam:6s}{c[('福州', fam)]:4d}")
