# -*- coding: utf-8 -*-
"""补 04 工作台首屏 / 06 空态。"""
import time
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.edge.options import Options

OUT = Path(r"C:\Users\Wu\Desktop\职途智策_交付物\R17_截图")
o = Options()
o.add_argument("--headless=new")
o.add_argument("--disable-gpu")
o.add_argument("--window-size=1410,1100")
o.add_argument("--lang=zh-CN")
d = webdriver.Edge(options=o)
try:
    d.get("http://127.0.0.1:5000/workbench")
    time.sleep(1.5)
    d.execute_script("sessionStorage.clear()")
    d.get("http://127.0.0.1:5000/workbench")
    time.sleep(1.8)
    d.save_screenshot(str(OUT / "06_工作台_空态.png"))
    print("04a empty ok", (OUT / "06_工作台_空态.png").stat().st_size)

    d.find_element(By.ID, "sample").click()
    for _ in range(80):
        try:
            if "已完成" in d.find_element(By.ID, "statePill").get_attribute("innerText"):
                break
        except Exception:
            pass
        time.sleep(0.5)
    time.sleep(4)
    d.execute_script("window.scrollTo(0,0)")
    time.sleep(0.6)
    d.save_screenshot(str(OUT / "04_工作台_推演完成.png"))
    print("04 ok", (OUT / "04_工作台_推演完成.png").stat().st_size)

    h = d.execute_script("return document.body.scrollHeight")
    print("page height", h)
    d.set_window_size(1410, min(3800, int(h) + 60))
    time.sleep(1.5)
    d.save_screenshot(str(OUT / "05_工作台_全页.png"))
    print("05 ok", (OUT / "05_工作台_全页.png").stat().st_size)
finally:
    d.quit()
