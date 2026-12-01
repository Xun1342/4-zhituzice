import json

import requests

B = "http://127.0.0.1:5000"
ctx = {"employees": 120, "city": "福州", "budget": 900000,
       "positions": [{"job_family": "后端开发", "headcount": 3, "level": "L2"}],
       "salary_band": {"min": 150000, "max": 220000},
       "turnover_rate": 0.18,
       "headcount_by_family": {"后端开发": 30}}
plan = requests.post(B + "/api/plan", json={"context": ctx}, timeout=60).json()
print("plan:", plan.get("code"), plan.get("msg"), "steps=", (plan.get("data") or {}).get("steps_used"))
blocks = (plan.get("data") or {}).get("blocks") or {}
exp = requests.post(B + "/api/export", json={"blocks": blocks}, timeout=90).json()
print("export:", exp.get("code"), exp.get("msg"))
print("download_url:", (exp.get("data") or {}).get("download_url"))
if (exp.get("data") or {}).get("download_url"):
    r = requests.get(B + (exp["data"]["download_url"]), timeout=60)
    print("docx bytes:", len(r.content), "ctype:", r.headers.get("Content-Type"))
