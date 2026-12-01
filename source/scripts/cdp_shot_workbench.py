"""用 CDP 驱动 headless Edge：载入 S1 示例 -> 推演 -> 截全页，验收依据抽屉里的法条与原文链接。"""
import base64
import json
import time
from pathlib import Path

import requests
import websocket

PORT = 9333
OUT = Path("data/images/ui/workbench_evidence.png")


def connect():
    for _ in range(30):
        try:
            tabs = requests.get(f"http://127.0.0.1:{PORT}/json", timeout=2).json()
            pages = [t for t in tabs if t.get("type") == "page" and "workbench" in t.get("url", "")]
            if pages:
                return websocket.create_connection(pages[0]["webSocketDebuggerUrl"],
                                                   timeout=40, maxsize=32 * 1024 * 1024)
        except Exception:
            pass
        time.sleep(1)
    raise SystemExit("CDP 未就绪")


ws = connect()
_id = [0]


def cmd(method, params=None):
    _id[0] += 1
    ws.send(json.dumps({"id": _id[0], "method": method, "params": params or {}}))
    while True:
        msg = json.loads(ws.recv())
        if msg.get("id") == _id[0]:
            return msg


def js(expr):
    r = cmd("Runtime.evaluate", {"expression": expr, "returnByValue": True, "awaitPromise": True})
    return r.get("result", {}).get("result", {}).get("value")


cmd("Runtime.enable")
cmd("Page.enable")
time.sleep(2)

print("before:", js("document.querySelector('#status') ? document.querySelector('#status').textContent : '?'"))
print("click sample:", js("document.querySelector('#sample').click(); 'clicked'"))
for i in range(20):
    time.sleep(1)
    st = js("document.querySelector('#status') ? document.querySelector('#status').textContent : '?'")
    if st and "推演" not in str(st):
        print(f"status after {i + 1}s:", st)
        break
else:
    print("status still:", js("document.querySelector('#status').textContent"))

print("evidence items:", js("document.querySelectorAll('#evidence li').length"))
print("has 原文 link:", js("[...document.querySelectorAll('#evidence a')].map(a=>a.textContent+' '+a.href).join(' | ')"))
print("first 2 ev text:", js("[...document.querySelectorAll('#evidence li')].slice(0,4).map(li=>li.innerText.replace(/\\n/g,' / ')).join(' || ')"))

time.sleep(1)
r = cmd("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": True})
data = r["result"]["data"]
OUT.write_bytes(base64.b64decode(data))
print("saved", OUT.resolve(), OUT.stat().st_size)
ws.close()
