"""R3 定稿前的一致性审计：kb、24 格与画像、公司全量、上下文包、行业工资、质量报告。

只报事实与异常，不做修复，修复另起脚本。
"""
import csv
import json
from pathlib import Path

ROOT = Path(".")
rows = []


def chk(ok, name, detail=""):
    rows.append((bool(ok), name, detail))
    print(("PASS " if ok else "FAIL ") + name + (f" ｜ {detail}" if detail else ""))


# ---------- 1. kb ----------
kb = [json.loads(l) for l in (ROOT / "data/real/kb.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
ids = [r["kb_id"] for r in kb]
chk(len(ids) == len(set(ids)), "kb kb_id 唯一", f"{len(ids)} 条")
chk(all(r.get("is_mock") is False for r in kb), "kb 无 is_mock=true", f"{sum(1 for r in kb if r.get('is_mock'))} 条残留")

pol = [r for r in kb if r.get("kind") == "policy"]
chk(all(str(r.get("origin", "")).startswith("http") for r in pol), "policy 全部带 URL 出处",
    f"{sum(1 for r in pol if not str(r.get('origin','')).startswith('http'))} 条缺")
chk(all(str(r.get("source", "")).startswith("《") for r in pol), "policy source 带书名号",
    f"{sum(1 for r in pol if not str(r['source']).startswith('《'))} 条不合规")
short = [r["kb_id"] for r in pol if len(r.get("text", "")) < 25]
chk(not short, "policy 正文长度", f"过短：{short}")
notag = [r["kb_id"] for r in pol if not r.get("tags")]
chk(notag == [], "policy 全部有场景 tags", f"缺 tags：{notag}")

kinds = {r.get("kind") for r in kb}
chk(kinds <= {"policy", "caliber", "market_fact", "risk", "image_fact"}, "kind 取值合法", str(sorted(kinds)))
dup_text = [t for t in {r["text"] for r in kb} if sum(1 for r in kb if r["text"] == t) > 1]
chk(not dup_text, "kb 正文无重复", f"{len(dup_text)} 组")

# ---------- 2. 24 格 vs 画像 ----------
cells = list(csv.DictReader((ROOT / "data/processed/r3_24cells.csv").open(encoding="utf-8-sig")))
chk(len(cells) == 24, "24 格行数", f"{len(cells)} 行")
prof_raw = json.loads((ROOT / "data/real/profiles.json").read_text(encoding="utf-8"))
prof = prof_raw.get("rows") if isinstance(prof_raw, dict) else prof_raw
chk(isinstance(prof, list), "profiles 可解析为行列表", f"{len(prof) if isinstance(prof, list) else type(prof)}")

mismatch = []
if isinstance(prof, list):
    for c in cells:
        # L1 格对"同城同族当期"（CURRENT）；降级格对"同城全族"（ALL/ALL），两级口径不同不许混比
        if str(c.get("fallback_level")) == "1":
            hits = [p for p in prof if p.get("city") == c["city"] and p.get("job_family") == c["job_family"]
                    and p.get("level") == "CURRENT"]
        else:
            hits = [p for p in prof if p.get("city") == c["city"] and p.get("job_family") == "ALL"
                    and p.get("level") == "ALL"]
        if not hits:
            mismatch.append(f"{c['city']}/{c['job_family']}: 画像无对应行")
            continue
        p50 = float(hits[0].get("p50"))
        if abs(p50 - float(c["p50"])) > 0.05:  # 24 格落盘保留 1 位，画像保留 2 位
            mismatch.append(f"{c['city']}/{c['job_family']}(L{c['fallback_level']}): 24格 {c['p50']} vs 画像 {p50}")
chk(not mismatch, "24 格 p50 与画像一致", "；".join(mismatch[:4]) or "24 格全部对齐")

paths = {c.get("fallback_path") for c in cells}
chk(paths <= {"L1", "L1→L2", "L1→L2→L3", "含L4", "L1→含L4"}, "fallback_path 取值合法", str(sorted(paths)))
bad_path = [f"{c['city']}/{c['job_family']}={c.get('fallback_path')}" for c in cells
            if c.get("fallback_path") == "L1" and int(float(c.get("fallback_level", 1))) != 1]
chk(not bad_path, "L1 直出与 fallback_level 自洽", str(bad_path[:3]))

# 分位单调、有效样本不超过原始样本、矩阵无缺格——三类低级错误一旦混进页面就是硬伤
bad_order = [f"{c['city']}/{c['job_family']}: {c.get('p25')}/{c.get('p50')}/{c.get('p75')}" for c in cells
             if not (float(c["p25"]) <= float(c["p50"]) <= float(c["p75"]))]
chk(not bad_order, "24 格分位单调（p25≤p50≤p75）", str(bad_order[:3]))
bad_neff = [f"{c['city']}/{c['job_family']}: n_eff={c.get('n_eff')} n={c.get('n')}" for c in cells
            if not (0 < float(c.get("n_eff") or 0) <= float(c.get("n") or 0) + 0.05)]
chk(not bad_neff, "24 格 n_eff 落在 (0, n]", str(bad_neff[:3]))
want = {(city, fam) for city in ["福州", "厦门", "北京", "上海", "深圳", "杭州"]
        for fam in ["后端", "前端", "算法", "测试运维"]}
got = {(c["city"], c["job_family"]) for c in cells}
chk(want == got, "24 格城市×族全覆盖", f"缺 {sorted(want - got)} 多 {sorted(got - want)}")

# ---------- 3. 公司全量 ----------
comp = json.loads((ROOT / "data/real/companies_full.json").read_text(encoding="utf-8"))
clist = comp if isinstance(comp, list) else comp.get("companies") or comp.get("rows")
chk(len(clist) == 12, "公司全量行数", f"{len(clist)} 家")
bad_emp = [c.get("name") for c in clist if not isinstance(c.get("employees"), (int, float))]
chk(not bad_emp, "employees 全为数值", str(bad_emp))
bad_pay = [c.get("name") for c in clist if c.get("avg_pay") not in (None, "")
           and not isinstance(c.get("avg_pay"), (int, float))]
chk(not bad_pay, "avg_pay 数值或留空", str(bad_pay))
noprov = [c.get("name") for c in clist if not c.get("provenance")]
chk(not noprov, "每家带 provenance", str(noprov))
years = [c.get("year") for c in clist if c.get("year") not in (None, "")]
chk(all(isinstance(y, int) and 2020 <= y <= 2026 for y in years), "年度为整数且取值合理",
    "types=" + str(sorted({type(y).__name__ for y in years})) + " vals=" + str(sorted(years)))

# ---------- 4. 上下文包 ----------
ctx = json.loads((ROOT / "data/processed/context_package_v2.json").read_text(encoding="utf-8"))
segs = ctx.get("segments") or ctx.get("parts") or ctx
chk(isinstance(segs, (list, dict)), "上下文包可解析", f"{type(segs).__name__}")
print("   上下文包顶层键:", list(ctx)[:8] if isinstance(ctx, dict) else "list")

# ---------- 5. 行业工资 ----------
with (ROOT / "data/processed/r3_industry_wage.csv").open(encoding="utf-8-sig") as f:
    wage = list(csv.DictReader(f))
chk(len(wage) == 329, "行业工资行数", f"{len(wage)} 行")
gap = []
for w in wage:
    if w.get("growth_rate_pub") and w.get("growth_rate_calc") and w.get("check_pass", "").lower() not in ("true", "1", ""):
        gap.append(w)
chk(len(gap) == 0, "行业工资自校列一致", f"{len(gap)} 行未通过")

# ---------- 6. 质量报告 ----------
qr = json.loads((ROOT / "data/processed/quality_report.json").read_text(encoding="utf-8"))
scopes = qr.get("scopes") or {}
chk(len(scopes) == 3, "质量报告三域", str(list(scopes)[:3]))

print("\n汇总：", sum(1 for r in rows if r[0]), "/", len(rows), "PASS")
fails = [r[1] + "｜" + r[2] for r in rows if not r[0]]
if fails:
    print("未通过：")
    for f in fails:
        print(" -", f)
