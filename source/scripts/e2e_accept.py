"""端到端验收：四页 + 全部 GET 接口 + 上传→抽取→补齐→推演→导出 全链路。

一切以 HTTP 实际返回为准，不直接调函数；这样验的是用户真实走的那条路。
"""
import json
import sys
from pathlib import Path

import requests

BASE = "http://127.0.0.1:5000"
ROOT = Path(r"C:\Users\Wu\Desktop\zhitu-zhice")
DOC = ROOT / "data" / "test" / "golden" / "c01_标准企业文档.docx"

results = []


def rec(name, ok, detail=""):
    results.append({"step": name, "ok": bool(ok), "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + (f" | {detail}" if detail else ""))


def main():
    # 1 页面
    for path in ["/", "/workbench", "/market", "/mirror"]:
        r = requests.get(BASE + path, timeout=10)
        rec(f"GET {path}", r.status_code == 200, f"{r.status_code} {len(r.content)}B")

    # 2 基础接口
    h = requests.get(BASE + "/api/health", timeout=10).json()
    rec("GET /api/health", h.get("code") == 0, f"tools={len(h['data']['tools'])}")

    p = requests.get(BASE + "/api/percentile", params={"city": "福州", "job_family": "后端"}, timeout=10).json()
    d = p["data"]
    rec("GET /api/percentile 福州后端", p.get("code") == 0,
        f"p50={d['p50']} n={d['sample_size']} n_eff={d['n_eff']} L{d['fallback_level']}")

    pd = requests.get(BASE + "/api/percentile", params={"city": "福州", "job_family": "设计"}, timeout=10).json()["data"]
    rec("设计族样本门槛标注", bool(pd.get("note")) and pd["p50"] == 18.0,
        str(pd.get("note"))[:60])

    m = requests.get(BASE + "/api/market", params={"city": "福州", "job_family": "后端"}, timeout=10).json()
    rec("GET /api/market + 技能簇", m.get("code") == 0 and bool(m["data"].get("skill_tags")),
        f"total={m['data']['total']} kw={m['data']['skill_tags']['keywords'][:3]}")

    ic = requests.get(BASE + "/api/image-channel", timeout=10).json()
    rec("GET /api/image-channel", ic.get("code") == 0, f"keys={list(ic.get('data') or {})[:4]}")

    # 3 上传→抽取
    with open(DOC, "rb") as f:
        up = requests.post(BASE + "/api/upload", files={"file": (DOC.name, f)}, timeout=30).json()
    rec("POST /api/upload", up.get("code") == 0, f"file_id={str(up.get('data', {}).get('file_id'))[:8]}")
    fid = (up.get("data") or {}).get("file_id")

    ex = requests.post(BASE + "/api/extract", json={"file_id": fid}, timeout=30).json()
    ed = ex.get("data") or {}
    fields = {k: v.get("value") for k, v in (ed.get("fields") or {}).items()}
    rec("POST /api/extract", ex.get("code") == 0 and not ed.get("missing"),
        f"字段 {list(fields)}，缺失 {ed.get('missing')}，冲突 {len(ed.get('conflicts') or [])}")
    rec("抽取值核对", fields.get("employees") == 120 and fields.get("budget") == 900000,
        f"employees={fields.get('employees')} budget={fields.get('budget')} band={fields.get('salary_band')}")

    # 4 补齐
    cp = requests.post(BASE + "/api/complete",
                       json={"fields": ed.get("fields"), "answers": {}}, timeout=30).json()
    ctx = (cp.get("data") or {}).get("merged") or {}
    if ctx.get("employees") and ctx.get("turnover_count"):
        ctx["turnover_rate"] = round(float(ctx["turnover_count"]) / float(ctx["employees"]), 4)
    rec("POST /api/complete", cp.get("code") == 0 and bool(ctx.get("positions")),
        f"merged keys={list(ctx)[:8]} still_missing={cp.get('data', {}).get('still_missing')}")

    # 5 推演
    pl = requests.post(BASE + "/api/plan", json={"context": ctx}, timeout=60).json()
    b = (pl.get("data") or {}).get("blocks") or {}
    trace = (pl.get("data") or {}).get("trace") or []
    rec("POST /api/plan", pl.get("code") == 0 and bool(b.get("evidence")),
        f"总成本={b.get('budget', {}).get('total')} 依据={len(b.get('evidence') or [])} 步数={len(trace)}")
    exp = (b.get("risks") or {}).get("exposure")
    rec("风险降级（文档未给分族在岗）", exp is None,
        "缺 headcount_by_family 时风险工具跳过，不编造敞口，属预期降级")

    # 补上分族在岗后再跑一次：这一条验的是"给了数据就必须算出敞口"
    ctx2 = dict(ctx)
    ctx2["headcount_by_family"] = {"后端开发": 30}
    pl2 = requests.post(BASE + "/api/plan", json={"context": ctx2}, timeout=60).json()
    b2 = (pl2.get("data") or {}).get("blocks") or {}
    exp2 = (b2.get("risks") or {}).get("exposure") or {}
    tiers = (b2.get("retention") or [])
    rec("风险敞口（补分族在岗后）", bool(exp2),
        f"预计流失={exp2.get('expected_leavers_total')} b={exp2.get('b')} 留人条目={len(tiers)} 步数={len((pl2.get('data') or {}).get('trace') or [])}")

    # 6 导出
    ex2 = requests.post(BASE + "/api/export", json={"blocks": b2}, timeout=60).json()
    eid = (ex2.get("data") or {}).get("export_id")
    rec("POST /api/export", ex2.get("code") == 0 and bool(eid), f"export_id={str(eid)[:8]}")
    if eid:
        dl = requests.get(BASE + f"/api/export/download/{eid}", timeout=30)
        rec("GET 建议书下载", dl.status_code == 200 and len(dl.content) > 10000,
            f"{dl.status_code} {len(dl.content)}B")

    ok = sum(1 for r in results if r["ok"])
    print(f"\n{ok}/{len(results)} 通过")
    Path(ROOT / "data" / "processed" / "e2e_accept.json").write_text(
        json.dumps({"base": BASE, "passed": ok, "total": len(results), "steps": results},
                   ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
