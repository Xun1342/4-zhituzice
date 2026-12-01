"""冒烟测试：七接口全链路 + 降级路径 + 冲突检测。

跑法：python scripts/smoke_test.py
判定：全部 PASS 才算 R4-1 交付完成；任何一条 FAIL，不许进入下一项任务。

同时生成示例文档 data/mock/sample_s1.docx（S1 场景：118 人、福州、招 3 后端、
预算 90 万、故意不给薪酬带宽），这份文档后续直接给崔佳静做企业信息模板的对齐样本。
"""
from __future__ import annotations

import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.common.config import data_path  # noqa: E402
from src.web.app import create_app  # noqa: E402

PASS, FAIL = "PASS", "FAIL"
results: list[tuple[str, str, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    results.append((PASS if cond else FAIL, name, detail))


def build_sample_docx() -> Path:
    from docx import Document

    p = data_path("mock", "sample_s1.docx")
    p.parent.mkdir(parents=True, exist_ok=True)
    d = Document()
    d.add_heading("福州某软件公司人力需求说明", level=1)
    d.add_paragraph("一、公司现状")
    d.add_paragraph("公司现有员工 118 人，其中研发部 62 人，销售部 21 人，行政部 12 人，产品部 15 人。")
    d.add_paragraph("二、招聘计划")
    d.add_paragraph("本季度计划招聘后端开发 3 人，工作地点在福州。")
    d.add_paragraph("三、预算")
    d.add_paragraph("本季度可用人力预算 90 万元。")
    d.add_paragraph("四、当前问题")
    d.add_paragraph("现有团队稳定性一般，近 12 个月后端离职人数 9 人，离职率 8.5%。")
    d.save(p)
    return p


def main() -> int:
    app = create_app()
    app.config["TESTING"] = True
    c = app.test_client()

    # 1 健康检查
    r = c.get("/api/health")
    check("1 健康检查", r.status_code == 200 and r.get_json().get("code") == 0, str(r.get_json())[:120])

    # 2 上传
    docx_path = build_sample_docx()
    with docx_path.open("rb") as f:
        data = {"file": (io.BytesIO(f.read()), docx_path.name)}
    r = c.post("/api/upload", data=data, content_type="multipart/form-data")
    j = r.get_json() or {}
    file_id = (j.get("data") or {}).get("file_id")
    check("2 上传 docx", j.get("code") == 0 and file_id, str(j)[:140])

    # 2b 上传错误格式应 1002
    r = c.post("/api/upload", data={"file": (io.BytesIO(b"x"), "a.txt")}, content_type="multipart/form-data")
    check("2b 错误格式拒绝", (r.get_json() or {}).get("code") == 1002, str(r.get_json())[:120])

    # 3 抽取
    r = c.post("/api/extract", json={"file_id": file_id})
    j = r.get_json() or {}
    d = j.get("data") or {}
    fields = d.get("fields") or {}
    check("3 抽取成功", j.get("code") == 0, str(j)[:160])
    check("3a 员工数 118", (fields.get("employees") or {}).get("value") == 118,
          str(fields.get("employees")))
    check("3b 城市福州", (fields.get("city") or {}).get("value") == "福州", str(fields.get("city")))
    check("3c 预算 90 万（元）", (fields.get("budget") or {}).get("value") == 900000,
          str(fields.get("budget")))
    check("3d 招聘岗位 3 人", any(p.get("headcount") == 3 for p in
                               ((fields.get("positions") or {}).get("value") or []) if isinstance(p, dict)),
          str(fields.get("positions"))[:120])
    check("3e 缺薪酬带宽进追问", "salary_band" in (d.get("missing") or []),
          f"missing={d.get('missing')}")
    check("3f 分部门合计与总数冲突被标记",
          any(x.get("type") == "分部门相加与总数不符" for x in (d.get("conflicts") or [])),
          json.dumps(d.get("conflicts") or [], ensure_ascii=False)[:140])
    check("3g 追问不超过 3 个", len(d.get("questions") or []) <= 3,
          f"questions={len(d.get('questions') or [])}")

    # 4 补全
    answers = {"salary_band": {"min": 150000, "max": 220000}}
    r = c.post("/api/complete", json={"fields": fields, "answers": answers,
                                     "rounds_left": d.get("rounds_left", 2)})
    j = r.get_json() or {}
    m = (j.get("data") or {}).get("merged") or {}
    check("4 补全成功", j.get("code") == 0 and m.get("salary_band"), str(j)[:140])
    check("4a 可进入推演", (j.get("data") or {}).get("can_plan") is True, str(j.get("data"))[:120])
    check("4b 缺 city 必须阻断",
          (c.post("/api/complete", json={"fields": {"positions": [{"job_family": "后端开发", "headcount": 1}]},
                                        "answers": {}}).get_json() or {}).get("data", {}).get("can_plan") is False,
          "")

    # 5 市场查询
    r = c.get("/api/market?job_family=后端开发&city=福州")
    j = r.get_json() or {}
    check("5 市场查询", j.get("code") == 0 and (j.get("data") or {}).get("total", 0) > 0,
          f"total={(j.get('data') or {}).get('total')}")
    # 5b 用"已登记族 + 确实没有样本的城"来测 1004：
    # 之前写"不存在岗"，测的其实是"未登记族"，跟 5d 的规则冲突，两个语义必须分开
    r = c.get("/api/market?job_family=后端开发&city=香港")
    check("5b 该城该族无样本给 1004", (r.get_json() or {}).get("code") == 1004, str(r.get_json())[:100])
    r = c.get("/api/market?job_family=后端开发")
    check("5c 缺城市给 1001", (r.get_json() or {}).get("code") == 1001, str(r.get_json())[:100])
    # 5d 未登记族必须 1001，不许当成"样本不足"让前端去补采
    r = c.get("/api/market?job_family=不存在岗&city=福州")
    check("5d 未登记岗位族给 1001", (r.get_json() or {}).get("code") == 1001, str(r.get_json())[:100])

    # 6 分位查询与四级降级
    r = c.get("/api/percentile?job_family=后端开发&city=杭州")
    j = r.get_json() or {}
    check("6 分位标准口径 L1", (j.get("data") or {}).get("fallback_level") == 1, str(j.get("data"))[:120])
    # 6a 用广州测试运维（本城该族样本不足、同城全族够）：福州测试在 mock 里已够 30 条，测不到降级
    r = c.get("/api/percentile?job_family=测试运维&city=广州")
    j = r.get_json() or {}
    check("6a 该城样本不足降级到 L2", (j.get("data") or {}).get("fallback_level") == 2,
          str(j.get("data"))[:140])
    check("6b 降级有中文标注", (j.get("data") or {}).get("fallback_label"), str(j.get("data"))[:80])

    # 7 推演
    context = {
        "employees": 118, "city": "福州", "budget": 900000,
        "positions": [{"job_family": "后端开发", "headcount": 3, "level": "L2"}],
        "salary_band": {"min": 150000, "max": 220000},
        "turnover_rate": 0.18,
    }
    r = c.post("/api/plan", json={"context": context})
    j = r.get_json() or {}
    blocks = (j.get("data") or {}).get("blocks") or {}
    need = ["summary", "hiring_plan", "salary_advice", "retention",
            "budget", "execution", "evidence", "risks"]
    check("7 推演成功", j.get("code") == 0, str(j)[:160])
    check("7a 八块齐全", all(k in blocks for k in need), f"缺 {[k for k in need if k not in blocks]}")
    check("7b 步数不超上限", (j.get("data") or {}).get("steps_used", 99) <= 6,
          f"steps={(j.get('data') or {}).get('steps_used')}")
    check("7c 有依据链", len(blocks.get("evidence") or []) > 0, f"{len(blocks.get('evidence') or [])} 条")
    check("7d trace 有工具记录", len((j.get("data") or {}).get("trace") or []) > 0,
          f"{len((j.get('data') or {}).get('trace') or [])} 步")
    check("7e 带宽倒挂检查有结论",
          any((x.get("band_check") or "") for x in (blocks.get("salary_advice") or [])),
          str(blocks.get("salary_advice"))[:140])

    # 7f 缺 city 必须报错，不许默认
    r = c.post("/api/plan", json={"context": {"positions": [{"job_family": "后端开发", "headcount": 3}]}})
    check("7f 缺城市报 1001", (r.get_json() or {}).get("code") == 1001, str(r.get_json())[:120])

    # 7g 消融：关市场数据不许崩，且必须如实降级
    r = c.post("/api/plan", json={"context": context, "switches": {"market": False}})
    j = r.get_json() or {}
    check("7g 关市场数据仍出方案且标记降级",
          j.get("code") == 0 and any("市场数据开关关闭" in x for x in
                                     ((j.get("data") or {}).get("degraded") or [])),
          str((j.get("data") or {}).get("degraded"))[:140])

    # 7h 关工具调用应退化
    r = c.post("/api/plan", json={"context": context, "switches": {"toolcall": False}})
    j = r.get_json() or {}
    check("7h 关工具调用退化不报错", j.get("code") == 0 and
          ((j.get("data") or {}).get("steps_used") == 0), str(j)[:140])

    # 7i 预算不足必须给取舍顺序
    tight = dict(context, budget=400000)
    r = c.post("/api/plan", json={"context": tight})
    j = r.get_json() or {}
    order = (((j.get("data") or {}).get("blocks") or {}).get("execution") or {}).get("tradeoff_order") or []
    check("7i 预算不足给三步取舍", len(order) == 3, f"{len(order)} 条")
    check("7j 合规判定为 False", ((((j.get("data") or {}).get("blocks") or {}).get("budget") or {})
                              .get("compliant")) is False, "")

    # 8 导出
    r = c.post("/api/export", json={"blocks": blocks})
    j = r.get_json() or {}
    secs = (j.get("data") or {}).get("document", {}).get("sections", [])
    # R13 起导出固定 12 节：再加合规清单与同行对标，原预算/执行顺延为 11/12
    want = 12
    names_ok = [s.get("name") for s in secs] == [
        "决策备忘录", "结论摘要", "招聘组合", "薪资建议", "留人安排",
        "留人策略计算", "留人名单（脱敏名额）", "JD 与谈薪话术",
        "合规检查清单", "同行对标", "预算分配", "执行路径"]
    check("8 导出组装", j.get("code") == 0 and len(secs) == want and names_ok, str(j)[:140])
    r = c.post("/api/export", json={"blocks": {"summary": {}}})
    check("8a 八块不齐拒绝导出", (r.get_json() or {}).get("code") == 1001, str(r.get_json())[:120])

    # 9 工具直接调用：签名与返回结构、降级边界
    from src.agent import tools
    res = tools.salary_percentile("不存在的族", "福州")
    check("9 未知岗位族不许降级到全市口径",
          res.get("ok") is False and (res.get("error") or {}).get("code") == 1001, str(res)[:120])
    res = tools.salary_percentile("后端开发", "拉萨")
    check("9b 无城市数据退到全国且标 L4",
          res.get("ok") is True and (res.get("data") or {}).get("fallback_level") == 4
          and (res.get("data") or {}).get("note"), str(res)[:140])
    res = tools.budget_calc([{"type": "recruit", "job_family": "后端开发", "city": "福州",
                              "headcount": 2, "band_max": 200000}], 900000)
    check("9a budget_calc 含 band_check", res["ok"] and "band_check" in res["data"], "")

    # 汇总
    fails = [x for x in results if x[0] == FAIL]
    for status, name, detail in results:
        print(f"[{status}] {name}" + (f"  ← {detail}" if status == FAIL else ""))
    print(f"\n{len(results) - len(fails)}/{len(results)} 通过")
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
