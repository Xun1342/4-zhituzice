# -*- coding: utf-8 -*-
"""单独抓工作台推演后的可见文本，供文案判读。"""
import time
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.edge.options import Options

o = Options()
o.add_argument("--headless=new")
o.add_argument("--disable-gpu")
o.add_argument("--window-size=1410,1200")
d = webdriver.Edge(options=o)
out = Path(r"C:\Users\Wu\Desktop\zhitu-zhice\docs\ui_workbench.txt")
try:
    d.get("http://127.0.0.1:5000/workbench")
    time.sleep(2)
    d.find_element(By.ID, "sample").click()
    for _ in range(60):
        if "已完成" in d.find_element(By.ID, "statePill").get_attribute("innerText"):
            break
        time.sleep(0.5)
    time.sleep(3)
    for s in d.find_elements(By.CSS_SELECTOR, "details"):
        d.execute_script("arguments[0].open = true", s)
    time.sleep(1)
    t = d.find_element(By.TAG_NAME, "body").get_attribute("innerText")
    out.write_text(t, encoding="utf-8")
    print("chars", len(t), "lines", t.count("\n"))
finally:
    d.quit()
