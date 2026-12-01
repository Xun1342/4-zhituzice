import json

import requests

B = "http://127.0.0.1:5000"


def show(name, path, params=None):
    try:
        r = requests.get(B + path, params=params or {}, timeout=20)
        j = r.json()
        body = json.dumps(j, ensure_ascii=False)
        print(f"\n## {name} http={r.status_code} code={j.get('code')} len={len(body)}")
        print(body[:700])
        return j
    except Exception as exc:  # noqa: BLE001
        print(f"\n## {name} FAIL {exc}")
        return None


cells = show("cells 福州", "/api/cells", {"city": "福州"})
if cells and cells.get("code") == 0:
    d = cells["data"]
    print("cells keys:", list(d)[:8])
    print("cells count:", d.get("cells"), "rows:", len(d.get("rows") or []),
          "cities:", d.get("cities"), "families:", d.get("families"))

cells_all = show("cells 全部", "/api/cells", {})
if cells_all and cells_all.get("code") == 0:
    d = cells_all["data"]
    print("全部 cells:", d.get("cells"), "rows:", len(d.get("rows") or []))

for lv in ("L1", "L2", "L3", "L4"):
    j = show(f"percentile 后端开发 {lv}", "/api/percentile",
             {"city": "福州", "job_family": "后端开发", "level": lv})
    if j and j.get("code") == 0:
        d = j["data"]
        print("  p50:", d.get("p50"), "basis:", d.get("basis"), "n:", d.get("sample_size"),
              "req:", d.get("requested_level"), "match:", d.get("matched_level"))

show("benchmark 福州120人", "/api/benchmark", {"city": "福州", "employees": 120})
show("industry-wage 福州", "/api/industry-wage", {"city": "福州"})
