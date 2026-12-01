"""真实数据模式（ZHITU_DATASET=real）的冒烟测试。

和 smoke_test.py 的区别：那套跑 mock，断言的是"分位齐、样本足"的演示态；
这套跑 R1/R2 实采 + 官方基准，断言的是"样本稀疏时系统仍然不崩、
且把口径如实标出来"——这才是 11-30 真实上线要保证的事。

跑法：python scripts/smoke_real.py（内部自己把环境变量设好，不用手动 set）
判定：全部 PASS。
"""
from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["ZHITU_DATASET"] = "real"   # 必须在 import 业务模块之前

from src.common.config import data_path  # noqa: E402
from src.web.app import create_app  # noqa: E402

PASS, FAIL = "PASS", "FAIL"
results: list[tuple[str, str, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    results.append((PASS if cond else FAIL, name, detail))


def main() -> int:
    app = create_app()
    app.config["TESTING"] = True
    c = app.test_client()

    r = c.get("/api/health")
    j = r.get_json() or {}
    check("1 健康检查", r.status_code == 200 and j.get("code") == 0, str(j)[:100])

    docx = data_path("mock", "sample_s1.docx")
    if not docx.exists():
        print("缺 data/mock/sample_s1.docx，先跑 scripts/smoke_test.py")
        return 2
    with docx.open("rb") as f:
        data = {"file": (io.BytesIO(f.read()), docx.name)}
    j = (c.post("/api/upload", data=data, content_type="multipart/form-data").get_json() or {})
    file_id = (j.get("data") or {}).get("file_id")
    check("2 上传成功", j.get("code") == 0 and file_id, str(j)[:120])

    j = (c.post("/api/extract", json={"file_id": file_id}).get_json() or {})
    d = j.get("data") or {}
    check("3 抽取成功", j.get("code") == 0, str(j)[:140])
    fields = d.get("fields") or {}
    j2 = (c.post("/api/complete", json={
        "fields": fields, "answers": {"salary_band": {"min": 150000, "max": 220000}},
        "rounds_left": d.get("rounds_left", 2)}).get_json() or {})
    merged = (j2.get("data") or {}).get("merged") or {}
    check("4 补全后可行", (j2.get("data") or {}).get("can_plan") is True, str(j2)[:120])

    # 福州后端：当期实采已达标，应直出 L1 实测；达标格不许再挂"已降级"的假警示
    j = (c.get("/api/percentile?job_family=后端开发&city=福州").get_json() or {})
    pd = j.get("data") or {}
    check("5 福州后端当期实测达标直出", pd.get("fallback_level") == 1
          and pd.get("basis") == "measured" and (pd.get("sample_size") or 0) >= 30, str(pd)[:140])
    check("5a 达标格不带降级说明", not pd.get("note"), pd.get("note") or "无 note（正确）")
    check("5b P50 在合理区间 10-30 万", 10 <= (pd.get("p50") or 0) <= 30, str(pd.get("p50")))

    # 设计族：n_eff 28.6 低于 30 条门槛，必须保留数字并显式标注，不许静默当标准口径
    j = (c.get("/api/percentile?job_family=设计&city=福州").get_json() or {})
    dd = j.get("data") or {}
    check("6 样本不足必须显式标注", "低于 30 条门槛" in (dd.get("note") or ""), dd.get("note") or "")

    # 深圳有 1 条真实样本，市场接口应能查到
    j = (c.get("/api/market?job_family=后端开发&city=深圳").get_json() or {})
    check("7 真实样本可查", j.get("code") == 0 and (j.get("data") or {}).get("total", 0) >= 1,
          str(j.get("data"))[:120])

    # 南平后端确实无样本，市场接口应 1004，而不是编一条出来
    j = (c.get("/api/market?job_family=后端开发&city=南平").get_json() or {})
    check("8 无样本给 1004", j.get("code") == 1004, str(j)[:120])

    # 推演：工具降级后仍要出八块
    j = (c.post("/api/plan", json={"context": merged}).get_json() or {})
    blocks = (j.get("data") or {}).get("blocks") or {}
    need = ["summary", "hiring_plan", "salary_advice", "retention", "budget",
            "execution", "evidence", "risks"]
    check("9 推演成功", j.get("code") == 0, str(j)[:140])
    check("9a 八块齐全", all(k in blocks for k in need), f"{sorted(blocks.keys())}")
    check("9b 有 trace", len((j.get("data") or {}).get("trace") or []) > 0,
          f"steps={len((j.get('data') or {}).get('trace') or [])}")

    # 导出：样本稀疏也要能出 docx
    j = (c.post("/api/export", json={"blocks": blocks, "render": True}).get_json() or {})
    ex = j.get("data") or {}
    check("10 导出成功", j.get("code") == 0 and ex.get("download_url"), str(j)[:140])
    if ex.get("download_url"):
        rr = c.get(ex["download_url"])
        check("10a 可下载", rr.status_code == 200 and len(rr.data) > 20000,
              f"{rr.status_code} / {len(rr.data)}")

    fails = [x for x in results if x[0] == FAIL]
    for s, n, det in results:
        print(f"[{s}] {n}" + (f"  ← {det}" if s == FAIL else ""))
    print(f"\n{len(results) - len(fails)}/{len(results)} 通过（real 数据模式）")
    return 0 if not fails else 1


if __name__ == "__main__":
    raise SystemExit(main())
