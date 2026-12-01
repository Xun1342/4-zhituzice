# -*- coding: utf-8 -*-
"""C1 构建：20 份"真实企业文档 + 决策输入 + 公开结果代理"回测集。

原则（不能破）：
  · 文档层只用已有真实素材：上市公司年报字段（companies_full.json，带 source_url）
    与真实招聘卡片（market_samples.json，带 url）；不生成任何编造企业、编造岗位、编造薪资。
  · 决策层由文档字段结构化而来；未公开字段（招聘 HC、预算）不编造：
    卡片 1 条按 1 个 HC 代理并标注；预算不给，系统按"未提供预算"降级。
  · 结果层只用公开可核代理：①该企业招聘卡片最新发布时间（是否仍在招）
    ②年报人均薪酬与我方报价的差（仅年报有 avg_pay 的企业）。
    明确标 result_type=public_proxy，并写清"这不是录用结果"。
"""
from __future__ import annotations

import json
import os
from datetime import date

ROOT = r"C:\Users\Wu\Desktop\zhitu-zhice"
TODAY = date(2026, 11, 27)
FAMILY_MAP = {"后端": "后端开发", "前端": "前端开发", "数据": "数据开发",
              "算法": "算法工程师", "测试运维": "测试运维",
              "产品运营": "产品运营", "设计": "设计"}

# 20 家：8 家有年报真数（且样本里有真实卡片）+ 12 家只有真实卡片
ANNUAL = [
    ("星网锐捷", ["星网锐捷", "锐捷网络"]),
    ("新大陆", ["新大陆"]),
    ("顶点软件", ["顶点软件", "顶点"]),
    ("网龙", ["网龙"]),
    ("软通动力", ["软通动力", "软通"]),
    ("东软集团", ["东软"]),
    ("科大讯飞", ["科大讯飞", "讯飞"]),
    ("用友网络", ["用友"]),
]
CARD_ONLY = [
    ("华为", ["华为HUAWEI", "上海华为技术", "杭州华为企业通信", "北京华为数字",
              "华为软件技术", "华为云"]),
    ("朴朴", ["朴朴"]),
    ("新华三", ["新华三"]),
    ("途游游戏", ["途游游戏"]),
    ("拼多多", ["拼多多集团-PDD"]),
    ("北森", ["北森"]),
    ("兴业数金", ["兴业数金"]),
    ("瞭风网络", ["瞭风网络"]),
    ("商米集团", ["商米集团"]),
    ("百川智能", ["百川智能"]),
    ("水滴", ["水滴"]),
    ("卓望公司", ["卓望公司"]),
]


def load(name):
    p = os.path.join(ROOT, "data", "real", name)
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def hits_of(rows, keys):
    return [r for r in rows if any(k in (r.get("company") or "") for k in keys)]


def pick_cards(rows, keys, n=6):
    hits = hits_of(rows, keys)
    hits.sort(key=lambda r: (r.get("publish_time") or ""), reverse=True)
    out, seen_fam = [], set()
    for r in hits:                      # 先各岗位族取一条，再补足条数
        fam = FAMILY_MAP.get(r.get("job_family"), r.get("job_family"))
        if fam not in seen_fam:
            out.append(r); seen_fam.add(fam)
    for r in hits:
        if len(out) >= n:
            break
        if r not in out:
            out.append(r)
    return out[:n]


def positions_of(cards):
    fams = {}
    for r in cards:
        fam = FAMILY_MAP.get(r.get("job_family"), r.get("job_family"))
        if not fam:
            continue
        d = fams.setdefault(fam, {"n": 0, "levels": []})
        d["n"] += 1
        if r.get("level"):
            d["levels"].append(r["level"])
    out = []
    for fam, d in sorted(fams.items(), key=lambda kv: -kv[1]["n"])[:2]:
        lv = max(set(d["levels"]), key=d["levels"].count) if d["levels"] else "L2"
        out.append({"job_family": fam, "headcount": min(d["n"], 3), "level": lv,
                    "_cards": d["n"], "_level_default": not d["levels"]})
    return out


def city_of(cards):
    cs = {}
    for r in cards:
        c = r.get("city") or ""
        if c:
            cs[c] = cs.get(c, 0) + 1
    return max(cs, key=cs.get) if cs else ""


def main():
    rows = load("market_samples.json")
    cf = load("companies_full.json")
    cf = cf if isinstance(cf, list) else (cf.get("companies") or [])
    annual = {c["name"]: c for c in cf}

    items = []
    for name, keys in ANNUAL + CARD_ONLY:
        cards = pick_cards(rows, keys)
        hits = hits_of(rows, keys)
        if not cards:
            raise SystemExit(f"{name} 没有真实卡片，不能进 C1")
        a = annual.get(name) or {}
        city = city_of(cards) or (a.get("city_hq") or "")
        emp = a.get("employees") or None
        avg_pay = a.get("avg_pay") or None
        pos = positions_of(hits)
        if not pos:
            raise SystemExit(f"{name} 卡片缺岗位族，不能进 C1")

        latest = max((c.get("publish_time") or "") for c in cards)
        days = (TODAY - date.fromisoformat(latest)).days if latest else None
        state = ("在招（30 天内更新）" if days is not None and days <= 30 else
                 "近期在招（1 年内更新）" if days is not None and days <= 365 else
                 "停更超 1 年" if days is not None else "样本内可见（发布时间未标）")

        doc_a = ""
        if a:
            doc_a = (f"【文档 A｜{a.get('year')} 年报摘要】{a.get('name')}（{a.get('stock_code')}），"
                     f"在职员工 {a.get('employees')} 人；人均薪酬 "
                     f"{a.get('avg_pay') or '未披露'} 万元/年；研发投入占比 "
                     f"{a.get('rd_ratio') or '未披露'}；营收/人 {a.get('rev_per_head') or '未披露'} 万元。"
                     f"来源：{a.get('source_url')}")
        else:
            doc_a = (f"【文档 A｜企业规模】{name}：未上市或无年报，员工数与人均薪酬未公开；"
                     f"下列岗位全部来自真实招聘卡片，规模信息缺失即按缺失处理，不做估算。")

        doc_b_lines = [f"【文档 B｜在招岗位卡片（真实样本 {len(cards)} 条，共匹配 "
                       f"{sum(1 for r in rows if any(k in (r.get('company') or '') for k in keys))} 条）】"]
        for i, r in enumerate(cards, 1):
            doc_b_lines.append(
                f"{i}) {r.get('job_family')} · {r.get('city')} · {r.get('work_year') or '年限未标'}"
                f" · {r.get('level') or '级别未标'} · {r.get('publish_time') or '时间未标'}"
                f" · {r.get('source')} · {r.get('url')}")
        doc_b = "\n".join(doc_b_lines)

        ctx = {"company_name": name, "city": city,
               "positions": [{k: v for k, v in p.items() if not k.startswith("_")} for p in pos]}
        if emp:
            ctx["employees"] = emp

        result = {
            "type": "public_proxy",
            "signals": {
                "still_hiring": {"latest_card": latest, "days_since": days, "state": state},
                "annual_avg_pay_wan": avg_pay,
                "annual_revenue_per_head_wan": a.get("rev_per_head") or None,
                "rd_ratio": a.get("rd_ratio") or None,
                "cards_matched": sum(1 for r in rows if any(k in (r.get("company") or "") for k in keys)),
            },
            "available": ["still_hiring"] + (["avg_pay_gap"] if avg_pay else []),
            "unavailable": ([] if avg_pay else ["avg_pay_gap"]) + ["hire_outcome", "emp_yoy"],
            "caveat": ("不是录用结果：只有招聘仍在进行、年报人均薪酬两条公开代理；"
                       "年报人均含销售/职能等全员，与我方岗位均价不同口径，只看量级。"),
        }

        items.append({
            "id": f"C{len(items) + 1:02d}",
            "name": name,
            "stock_code": a.get("stock_code") or "",
            "year": a.get("year") or None,
            "city": city,
            "employees": emp,
            "annual_avg_pay_wan": avg_pay,
            "annual_source": a.get("source_url") or "",
            "provenance": a.get("provenance") or "",
            "cards": [{"job_title": c.get("job_title"), "job_family": c.get("job_family"),
                       "city": c.get("city"), "work_year": c.get("work_year"),
                       "level": c.get("level"), "publish_time": c.get("publish_time"),
                       "source": c.get("source"), "url": c.get("url")} for c in cards],
            "doc_text": doc_a + "\n\n" + doc_b,
            "context": ctx,
            "context_notes": [f"{p['job_family']} HC 未公开，按该族在样本中的 {p['_cards']} 条在招卡片"
                              f"取 {p['headcount']} 人代理" for p in pos] +
                             (["级别未标，按 L2 代理"] if any(p["_level_default"] for p in pos) else []),
            "result": result,
        })

    out = {
        "dataset": "c1_real_companies_20",
        "generated": TODAY.isoformat(),
        "rows": len(items),
        "annual_rows": sum(1 for i in items if i["annual_avg_pay_wan"]),
        "caveats": [
            "文档层：年报字段与招聘卡片均为真实数据，带可核来源链接",
            "决策层：招聘 HC 与预算未公开，HC 用在招卡片条数代理并标注，预算按未提供处理",
            "结果层：只有公开代理（是否仍在招、年报人均薪酬差），没有录用结果，不得称为命中率",
        ],
        "items": items,
    }
    p = os.path.join(ROOT, "data", "real", "c1_companies_20.json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("written", p, "rows", len(items), "annual", out["annual_rows"])
    for i in items:
        print(f"  {i['id']} {i['name']:>8} {i['city']:>4} emp={i['employees']} "
              f"cards={len(i['cards'])} pos={[p['job_family'] + str(p['headcount']) for p in i['context']['positions']]} "
              f"state={i['result']['signals']['still_hiring']['state']}")


if __name__ == "__main__":
    main()
