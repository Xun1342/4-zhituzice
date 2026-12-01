# -*- coding: utf-8 -*-
"""R4-6 合并前检查：冒烟 / 数据 schema / 代码格式，三项一次跑完。

用法：python scripts/premerge_check.py（不依赖 5000 端口，内部用 test_client）
约定：三项全 PASS 才允许把上游分支合进来；任一项 FAIL 退出码 1，不许"明天再修"。
"""
from __future__ import annotations

import io
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["ZHITU_DATASET"] = "mock"   # 合并检查跑 mock：可控、不依赖实采数据是否齐

from src.web.app import create_app  # noqa: E402

ALLOWED_CODES = {0, 1001, 1002, 1003, 1004, 1005}
results: list[tuple[str, str, str]] = []


def check(group: str, name: str, cond: bool, detail: str = "") -> None:
    results.append((group, "PASS" if cond else "FAIL", name, detail))


def shell_ok(group: str, name: str, j: dict) -> bool:
    """接口壳校验：恰好 code/data/msg 三键，且 code 与 data 的关系自洽。"""
    keys = set(j.keys())
    ok = keys == {"code", "data", "msg"} and j.get("code") in ALLOWED_CODES
    if j.get("code") == 0:
        ok = ok and j.get("data") is not None and bool(j.get("msg"))
    else:
        ok = ok and j.get("data") is None and bool(j.get("msg"))
    leaked = any(k in str(j).lower() for k in ("traceback", "file \"", ".py\", line"))
    check(group, name, ok and not leaked,
          f"code={j.get('code')} keys={sorted(keys)} leaked={leaked} msg={str(j.get('msg'))[:60]}")
    return ok and not leaked


# ---------- 1 冒烟：主链路五步 ----------
def smoke(c) -> None:
    path = os.path.join(ROOT, "data", "mock", "sample_s1.docx")
    with open(path, "rb") as f:
        up = (c.post("/api/upload", data={"file": (io.BytesIO(f.read()), "sample_s1.docx")},
                     content_type="multipart/form-data").get_json() or {})
    shell_ok("冒烟", "1.1 上传返回壳", up)
    fid = (up.get("data") or {}).get("file_id")
    check("冒烟", "1.2 上传拿到 file_id", bool(fid), str(fid))

    ex = (c.post("/api/extract", json={"file_id": fid}).get_json() or {})
    shell_ok("冒烟", "1.3 抽取返回壳", ex)
    fields = (ex.get("data") or {}).get("fields") or {}
    check("冒烟", "1.4 抽取到核心字段", bool(fields.get("city") and fields.get("positions")),
          f"{sorted(fields)}")

    cp = (c.post("/api/complete", json={"fields": fields,
                                        "answers": {"salary_band": {"min": 150000, "max": 220000}},
                                        "rounds_left": 2}).get_json() or {})
    shell_ok("冒烟", "1.5 补全返回壳", cp)
    merged = (cp.get("data") or {}).get("merged") or {}
    check("冒烟", "1.6 补全后 can_plan", (cp.get("data") or {}).get("can_plan") is True,
          str((cp.get("data") or {}).get("can_plan")))

    pl = (c.post("/api/plan", json={"context": merged}).get_json() or {})
    shell_ok("冒烟", "1.7 推演返回壳", pl)
    d = pl.get("data") or {}
    need = ["summary", "hiring_plan", "salary_advice", "retention", "budget",
            "execution", "evidence", "risks"]
    check("冒烟", "1.8 八块齐全", all(k in (d.get("blocks") or {}) for k in need),
          f"{sorted((d.get('blocks') or {}).keys())}")
    check("冒烟", "1.9 步数不超上限", (d.get("steps_used") or 0) <= (d.get("quality") or {}).get("max_steps", 6),
          f"steps={d.get('steps_used')}")
    check("冒烟", "1.10 有轨迹", len(d.get("trace") or []) >= 1, f"trace={len(d.get('trace') or [])}")

    ex2 = (c.post("/api/export", json={"blocks": d.get("blocks") or {}}).get_json() or {})
    shell_ok("冒烟", "1.11 导出返回壳", ex2)
    url = (ex2.get("data") or {}).get("download_url")
    check("冒烟", "1.12 导出可下载", bool(url) and c.get(url).status_code == 200, str(url))


# ---------- 2 schema：五类错误码与参数契约 ----------
def schema(c) -> None:
    p = (c.get("/api/percentile").get_json() or {})
    shell_ok("schema", "2.1 缺参 → 1001", p)
    check("schema", "2.2 缺参码为 1001", p.get("code") == 1001, str(p.get("code")))

    bad = (c.post("/api/upload", data={"file": (io.BytesIO(b"plain text"), "bad.txt")},
                  content_type="multipart/form-data").get_json() or {})
    shell_ok("schema", "2.3 非 docx → 1002", bad)
    check("schema", "2.4 格式码为 1002", bad.get("code") == 1002, str(bad.get("code")))

    fake = (c.post("/api/upload", data={"file": (io.BytesIO(b"PK-not-a-real-docx"), "fake.docx")},
                   content_type="multipart/form-data").get_json() or {})
    fid = (fake.get("data") or {}).get("file_id")
    if fid:
        ex = (c.post("/api/extract", json={"file_id": fid}).get_json() or {})
        shell_ok("schema", "2.5 坏 docx → 1003", ex)
        check("schema", "2.6 抽取失败码为 1003", ex.get("code") == 1003, str(ex.get("code")))

    m = (c.get("/api/market?job_family=后端开发&city=南平").get_json() or {})
    check("schema", "2.7 无样本 → 1004", m.get("code") == 1004, str(m.get("code")))

    unk = (c.get("/api/market?job_family=销售&city=福州").get_json() or {})
    check("schema", "2.8 未知族 → 1001（不是 1004）", unk.get("code") == 1001, str(unk.get("code")))

    over = (c.post("/api/plan", json={"context": {
        "city": "福州", "budget": 900000,
        "positions": [{"job_family": f, "headcount": 1} for f in
                      ["后端开发", "前端开发", "算法工程师", "测试运维"]],
    }}).get_json() or {})
    shell_ok("schema", "2.9 族数超步数上限 → 1005", over)
    check("schema", "2.10 超步码为 1005", over.get("code") == 1005, str(over.get("code")))

    for name, url in (("/api/cells", "/api/cells"), ("/api/benchmark?city=福州&employees=120", "/api/benchmark"),
                      ("/api/industry-wage?industry=信息传输、软件和信息技术服务业&region=福建省", "/api/industry-wage"),
                      ("/api/image-channel", "/api/image-channel")):
        j = (c.get(url).get_json() or {})
        shell_ok("schema", f"2.11 扩展接口返回壳 {name}", j)

    body = {"context": {"city": "福州",
                        "positions": [{"job_family": "后端开发", "headcount": 1}]},
            "switches": "off"}
    bad_sw = (c.post("/api/plan", json=body).get_json() or {})
    check("schema", "2.12 switches 非对象 → 1001", bad_sw.get("code") == 1001, str(bad_sw.get("code")))


# ---------- 3 格式 ----------
def style() -> None:
    files = [p for p in _walk(os.path.join(ROOT, "src"))]
    files += [os.path.join(ROOT, "scripts", n) for n in ("eval.py", "algo_review.py", "premerge_check.py")]
    bad_compile, bad_style = [], []
    for f in files:
        txt = open(f, encoding="utf-8", errors="ignore").read()
        try:
            compile(txt, f, "exec")
        except SyntaxError as e:
            bad_compile.append(f"{os.path.relpath(f, ROOT)}:{e.lineno} {e.msg}")
            continue
        rel = os.path.relpath(f, ROOT)
        for i, line in enumerate(txt.splitlines(), 1):
            if "\t" in line:
                bad_style.append(f"{rel}:{i} 含 tab")
            if line.rstrip() != line:
                bad_style.append(f"{rel}:{i} 行尾空格")
            if len(line) > 120:
                bad_style.append(f"{rel}:{i} 行宽 {len(line)}>120")
        if txt.strip() and not txt.endswith("\n"):
            bad_style.append(f"{rel} 缺文件末尾换行")
    check("格式", "3.1 全部可编译", not bad_compile, "；".join(bad_compile[:3]))
    check("格式", "3.2 无 tab/行尾空格/超宽行", not bad_style, "；".join(bad_style[:4]))
    check("格式", "3.3 无裸 except", not re.search(r"except\s*:", "".join(
        open(f, encoding="utf-8", errors="ignore").read() for f in files)), "见 audit_r4.py")


def _walk(d: str) -> list[str]:
    out = []
    for root, _, names in os.walk(d):
        out += [os.path.join(root, n) for n in names if n.endswith(".py")]
    return sorted(out)


def main() -> int:
    app = create_app()
    app.config["TESTING"] = True
    c = app.test_client()
    smoke(c)
    schema(c)
    style()

    groups = ["冒烟", "schema", "格式"]
    fails = 0
    for g in groups:
        rows = [x for x in results if x[0] == g]
        bad = [x for x in rows if x[1] == "FAIL"]
        fails += len(bad)
        print(f"\n[{g}] {len(rows) - len(bad)}/{len(rows)} PASS")
        for _, s, n, det in rows:
            if s == "FAIL":
                print(f"  FAIL {n}  ← {det}")
    print(f"\n合并检查：{'通过，可合并' if not fails else f'{fails} 项未过，禁止合并'}")
    return 0 if not fails else 1


if __name__ == "__main__":
    raise SystemExit(main())
