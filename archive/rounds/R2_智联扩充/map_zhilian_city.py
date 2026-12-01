# -*- coding: utf-8 -*-
"""从智联 JD 正文反推城市 ID -> 城市名映射（数据驱动，无外部码表）"""
import re
import json
import pathlib
from collections import Counter, defaultdict

SRC = pathlib.Path(r"C:\Users\Wu\Desktop\table2_jd.txt")
OUT_DIR = pathlib.Path(r"C:\Users\Wu\Desktop\zhitu-zhice\data\processed\r2")
OUT_CSV = OUT_DIR / "city_id_mapping.csv"
OUT_REPORT = OUT_DIR / "city_id_mapping_report.json"

CITIES = [
    "北京", "上海", "天津", "重庆", "广州", "深圳", "杭州", "南京", "成都", "武汉",
    "西安", "苏州", "长沙", "郑州", "青岛", "济南", "合肥", "福州", "厦门", "宁波",
    "无锡", "大连", "沈阳", "长春", "哈尔滨", "昆明", "南昌", "贵阳", "南宁", "兰州",
    "太原", "石家庄", "唐山", "保定", "廊坊", "邯郸", "秦皇岛", "张家口", "承德", "沧州",
    "衡水", "邢台", "呼和浩特", "包头", "鄂尔多斯", "赤峰", "通辽", "乌鲁木齐", "银川", "西宁",
    "拉萨", "海口", "三亚", "珠海", "中山", "江门", "佛山", "东莞", "惠州", "汕头",
    "湛江", "肇庆", "茂名", "揭阳", "潮州", "梅州", "河源", "清远", "韶关", "阳江",
    "云浮", "汕尾", "温州", "嘉兴", "湖州", "绍兴", "金华", "台州", "舟山", "衢州",
    "丽水", "义乌", "余姚", "慈溪", "常州", "南通", "徐州", "扬州", "盐城", "泰州",
    "镇江", "淮安", "连云港", "宿迁", "昆山", "常熟", "张家港", "江阴", "宜兴", "芜湖",
    "蚌埠", "安庆", "马鞍山", "滁州", "阜阳", "宿州", "六安", "亳州", "黄山", "池州",
    "宣城", "铜陵", "淮南", "淮北", "淄博", "潍坊", "烟台", "威海", "日照", "临沂",
    "济宁", "泰安", "德州", "聊城", "滨州", "东营", "菏泽", "枣庄", "洛阳", "开封",
    "新乡", "安阳", "焦作", "平顶山", "许昌", "漯河", "南阳", "信阳", "周口", "商丘",
    "驻马店", "三门峡", "濮阳", "鹤壁", "襄阳", "宜昌", "荆州", "黄冈", "孝感", "十堰",
    "荆门", "黄石", "咸宁", "随州", "恩施", "鄂州", "株洲", "湘潭", "衡阳", "岳阳",
    "常德", "益阳", "郴州", "永州", "怀化", "娄底", "邵阳", "张家界", "桂林", "柳州",
    "梧州", "北海", "玉林", "钦州", "贵港", "百色", "河池", "贺州", "来宾", "崇左",
    "防城港", "遵义", "六盘水", "安顺", "毕节", "铜仁", "凯里", "都匀", "兴义", "绵阳",
    "德阳", "宜宾", "泸州", "南充", "达州", "乐山", "自贡", "内江", "遂宁", "广安",
    "眉山", "资阳", "广元", "巴中", "雅安", "攀枝花", "西昌", "曲靖", "玉溪", "大理",
    "丽江", "红河", "蒙自", "文山", "普洱", "昭通", "保山", "临沧", "楚雄", "景洪",
    "延安", "咸阳", "宝鸡", "渭南", "榆林", "汉中", "安康", "商洛", "铜川", "天水",
    "白银", "酒泉", "张掖", "武威", "平凉", "庆阳", "定西", "陇南", "临夏", "嘉峪关",
    "金昌", "固原", "吴忠", "石嘴山", "中卫", "神木", "格尔木", "哈密", "吐鲁番",
    "库尔勒", "喀什", "伊宁", "石河子", "克拉玛依", "阿克苏", "昌吉", "香港", "澳门",
    "台北", "高雄", "新竹", "台中", "台南", "桃园", "基隆", "嘉义",
]

PAT = re.compile("|".join(sorted(CITIES, key=len, reverse=True)))

per_city = defaultdict(Counter)
rows = defaultdict(int)
bad_line = 0

with SRC.open(encoding="utf-8", errors="replace") as f:
    for line in f:
        p = line.rstrip("\n").split("\t")
        if len(p) < 18:
            bad_line += 1
            continue
        cid = p[3]
        rows[cid] += 1
        body = "\t".join(p[17:])
        for hit in PAT.findall(body):
            per_city[cid][hit] += 1

results = []
for cid, n in rows.items():
    cnt = per_city[cid]
    mc = cnt.most_common(2)
    c1_name, c1_hits = (mc[0] if mc else ("", 0))
    c2_name, c2_hits = (mc[1] if len(mc) > 1 else ("", 0))
    ratio = (c1_hits / c2_hits) if c2_hits else (float(c1_hits) if c1_hits else 0.0)
    if n >= 300 and c1_hits >= 20 and ratio >= 3:
        conf = "high"
    elif c1_hits >= 10 and ratio >= 2:
        conf = "medium"
    else:
        conf = "low"
    results.append({
        "city_id": cid, "total_rows": n,
        "top1_city": c1_name, "top1_hits": c1_hits,
        "top2_city": c2_name, "top2_hits": c2_hits,
        "ratio": round(ratio, 2), "confidence": conf,
    })

results.sort(key=lambda r: -r["total_rows"])

OUT_DIR.mkdir(parents=True, exist_ok=True)
import csv
with OUT_CSV.open("w", encoding="utf-8-sig", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(results[0].keys()))
    w.writeheader()
    w.writerows(results)

summary = {
    "total_rows": sum(rows.values()),
    "bad_lines": bad_line,
    "city_ids": len(rows),
    "high": sum(1 for r in results if r["confidence"] == "high"),
    "medium": sum(1 for r in results if r["confidence"] == "medium"),
    "low": sum(1 for r in results if r["confidence"] == "low"),
    "rows_high": sum(r["total_rows"] for r in results if r["confidence"] == "high"),
    "rows_medium": sum(r["total_rows"] for r in results if r["confidence"] == "medium"),
    "rows_low": sum(r["total_rows"] for r in results if r["confidence"] == "low"),
    "top10": results[:10],
}
OUT_REPORT.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(summary, ensure_ascii=False, indent=2)[:1800])
