"""验证无头 Edge 能否渲染北森 zhiye 页面（这决定福州四家能不能采）。
"""
from __future__ import annotations

import time

from selenium import webdriver
from selenium.webdriver.edge.options import Options

o = Options()
o.add_argument("--headless=new")
o.add_argument("--disable-gpu")
o.add_argument("--no-sandbox")
o.add_argument("--window-size=1440,900")
o.add_argument("--lang=zh-CN")
o.add_argument("user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
               "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 Edg/124.0")

try:
    t0 = time.time()
    d = webdriver.Edge(options=o)
    print(f"驱动启动 {time.time()-t0:.1f}s")
    d.get("https://nd.zhiye.com/social")
    time.sleep(5)
    src = d.page_source
    print(f"页面 {len(src)}B")
    body = d.find_element("tag name", "body").text
    print("可见文本前 500：", body[:500].replace("\n", " | "))
    for kw in ("jobAdName", "岗位", "招聘", "社会招聘"):
        print(f"  {kw}: {src.count(kw)}")
    d.quit()
except Exception as exc:
    print("失败：", type(exc).__name__, str(exc)[:400])
