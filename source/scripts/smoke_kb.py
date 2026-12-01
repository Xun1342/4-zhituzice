import os
import sys
from pathlib import Path

os.environ["ZHITU_DATASET"] = "real"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.agent.tools import retrieve_policy  # noqa: E402

QUERIES = [
    "试用期工资最低多少",
    "加班工资怎么算",
    "招聘时能不能收押金",
    "入职后多久办社保",
    "候选人个人信息能不能用",
    "产假多少天",
]
for q in QUERIES:
    r = retrieve_policy(q, top_k=3)
    print("\n###", q, "| ok =", r.get("ok"))
    for s in (r.get("data") or {}).get("snippets", []):
        print(f"  [{s['snippet_id']}] {s['kind']} | {s['source'][:26]} | {s['locator']} | {s['text'][:90]}")
