import json
from collections import Counter
from pathlib import Path

p = Path("data/real/kb.jsonl")
rows = [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
print("total", len(rows))
print("keys", sorted({k for r in rows for k in r}))
print("kind", Counter(r.get("kind") for r in rows))
print("is_mock", Counter(str(r.get("is_mock")) for r in rows))
pol = [r for r in rows if r.get("kind") == "policy"]
print("policy", len(pol))
print("policy source", Counter(r.get("source") for r in pol))
print("policy origin sample", Counter(r.get("origin") for r in pol))
print("id range", rows[0].get("kb_id"), rows[-1].get("kb_id"))
for r in rows[:2] + pol[:3]:
    print(json.dumps(r, ensure_ascii=False)[:1200])
print("len text avg", sum(len(r.get("text", "")) for r in rows) / len(rows))
