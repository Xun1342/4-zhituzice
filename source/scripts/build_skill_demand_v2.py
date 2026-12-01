# 按七族统计技能需求（族技能矩阵底表），读 v5 全量。
# 关键修正：v4 的前端族混进了 342 条 "soc前端设计/数字IC前端设计/UI设计/美工"，
# 会让矩阵显示"前端要 Photoshop"。这里按标题二次核验，前端只留真 Web/客户端岗。
import csv, json, pathlib, collections

ROOT = pathlib.Path(r"C:\Users\Wu\Desktop\zhitu-zhice")
SRC = ROOT / "data/raw/r2/r2_jobs_merged_v5.csv"
ENR = ROOT / "data/raw/r2/r2_enriched_v5.csv"
OUT = ROOT / "data/real/skill_demand.json"
BAK = ROOT / "data/real/skill_demand.pre_v4.json"

FAMS = ["后端", "前端", "算法", "数据", "测试运维", "产品运营", "设计"]
IT = ("计算机软件", "互联网", "IT服务", "计算机硬件", "电子商务", "电子/半导体",
      "通信设备", "科技金融", "人工智能", "大数据", "云计算", "信息安全")

FE_MUST = ("前端", "web", "WEB", "Web", "客户端", "H5", "全栈", "移动端")
FE_BAN = ("UI", "ui", "界面设计", "视觉", "美工", "平面", "soc", "SOC", "IC", "数字前端",
          "芯片", "layout", "模拟", "硬件")

ind = {}
for r in csv.DictReader(open(ENR, encoding="utf-8-sig")):
    ind[r["job_id"]] = r.get("industry", "")

cnt = {f: collections.Counter() for f in FAMS}
rows = collections.Counter()
dropped = collections.Counter()

for r in csv.DictReader(open(SRC, encoding="utf-8-sig")):
    fam = (r.get("job_family") or "").strip()
    if fam not in FAMS:
        continue
    k = ind.get(r["job_id"], "")
    if k and not any(w in k for w in IT):
        continue
    title = r.get("job_title") or ""
    if fam == "前端":
        if not any(w in title for w in FE_MUST) or any(w in title for w in FE_BAN):
            dropped["前端_标题不是Web前端"] += 1
            continue
    sk = (r.get("skills") or "").strip()
    if not sk:
        continue
    rows[fam] += 1
    for s in sk.split("|"):
        s = s.strip()
        if s:
            cnt[fam][s] += 1

out = {}
for f in FAMS:
    out[f] = [{"skill": s, "count": c} for s, c in cnt[f].most_common(30)]

if OUT.exists() and not BAK.exists():
    BAK.write_text(OUT.read_text(encoding="utf-8"), encoding="utf-8")
OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")

print("有技能标注的岗位:", dict(rows))
print("剔除:", dict(dropped))
for f in FAMS:
    print(f"{f:6s} 技能点 {len(cnt[f]):3d}  前 5: {[x['skill'] for x in out[f][:5]]}")
