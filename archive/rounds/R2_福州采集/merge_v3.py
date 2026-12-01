# -*- coding: utf-8 -*-
"""把福州猎聘样本合并进 R2 主表，产出 v3 + 对比报告
路径按本文件位置推导，整个交付包可任意目录解压运行
"""
import csv, json, hashlib, collections, os
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = HERE.parent / "R2_智联扩充" / "r2_jobs_merged_v2.csv"
FZ = HERE / "fuzhou_liepin_jobs.csv"
OUT = HERE / "r2_jobs_merged_v3.csv"

F19 = ["job_id", "source", "company", "job_title", "job_family", "city",
       "salary_min", "salary_max", "salary_months", "salary_raw", "salary_year",
       "work_year", "education", "skills", "jd_text", "company_size",
       "publish_time", "url", "crawl_time"]

def key(r):
    if r["job_id"] and not r["job_id"].startswith("lp_"):
        return r["job_id"]
    s = f"{r['company']}|{r['job_title']}|{r['city']}|{r['salary_raw']}"
    return hashlib.md5(s.encode()).hexdigest()

base = []
with open(BASE, encoding="utf-8-sig") as f:
    for r in csv.DictReader(f):
        base.append({k: r.get(k, "") for k in F19})
fz = []
with open(FZ, encoding="utf-8-sig") as f:
    for r in csv.DictReader(f):
        fz.append({k: r.get(k, "") for k in F19})

print(f"主表 v2 {len(base)} 条 | 福州新增 {len(fz)} 条")

seen = {key(r) for r in base}
merged, dup = list(base), 0
for r in fz:
    # 猎聘内部用 job_id 唯一；跨源仅在非匿名公司时按复合键去重
    if r["company"].startswith("某"):
        if r["job_id"] in {x["job_id"] for x in merged if x["source"] == "liepin_fuzhou"}:
            dup += 1; continue
    else:
        k = key(r)
        if k in seen:
            dup += 1; continue
        seen.add(k)
    merged.append(r)

with open(OUT, "w", encoding="utf-8-sig", newline="") as f:
    w = csv.DictWriter(f, fieldnames=F19); w.writeheader(); w.writerows(merged)

def stat(rows, tag):
    fzc = sum(1 for r in rows if r["city"] == "福州")
    print(f"{tag}: 总 {len(rows)} | 福州 {fzc} | 源 {dict(collections.Counter(r['source'] for r in rows))}")
    return fzc

a = stat(base, "v2")
b = stat(merged, "v3")

# 福州 IT 七族（v3 含猎聘）
IT_F = ["后端", "前端", "算法", "数据", "测试运维", "产品运营", "设计"]
def q(v, p):
    v = sorted(v); i = (len(v)-1)*p; lo = int(i); hi = min(lo+1, len(v)-1)
    return v[lo] + (v[hi]-v[lo])*(i-lo)

print("\n=== v3 福州 IT 七族 vs v2（万元/年）===")
print(f"{'族':8s}{'v3_n':>6s}{'v3_P50':>9s}{'v2_n':>6s}{'v2_P50':>9s}")
bench = {}
for fam in IT_F:
    v3 = [float(r["salary_year"]) for r in merged if r["city"] == "福州" and r["job_family"] == fam and r["salary_year"]]
    v2 = [float(r["salary_year"]) for r in base if r["city"] == "福州" and r["job_family"] == fam and r["salary_year"]]
    p50_3 = round(q(v3,.5),1) if v3 else None
    p50_2 = round(q(v2,.5),1) if v2 else None
    print(f"{fam:8s}{len(v3):6d}{str(p50_3):>9s}{len(v2):6d}{str(p50_2):>9s}")
    if v3:
        bench[fam] = {"n": len(v3), "p25": round(q(v3,.25),2), "p50": p50_3, "p75": round(q(v3,.75),2)}

rep = {"before": len(base), "after": len(merged), "added": len(merged)-len(base),
       "fuzhou_before": a, "fuzhou_after": b, "dup_skipped": dup,
       "fuzhou_it_bench": bench}
json.dump(rep, open(r"C:\Users\Wu\Desktop\职途智策_交付物\R2_福州采集\merge_v3_report.json", "w", encoding="utf-8"),
          ensure_ascii=False, indent=1)
print(f"\n合并完成：{len(merged)} 条，福州 {a} -> {b}，跳过重复 {dup}")
