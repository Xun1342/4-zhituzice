# -*- coding: utf-8 -*-
"""R17 截图：三方案卡、方案建议卡、决策卡、备忘录局部。"""
import time
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.edge.options import Options

OUT = Path(r"C:\Users\Wu\Desktop\职途智策_交付物\R17_截图")
OUT.mkdir(parents=True, exist_ok=True)
o = Options()
o.add_argument("--headless=new")
o.add_argument("--disable-gpu")
o.add_argument("--window-size=1410,1400")
o.add_argument("--lang=zh-CN")
d = webdriver.Edge(options=o)
try:
    d.get("http://127.0.0.1:5000/workbench")
    time.sleep(2)
    d.find_element(By.ID, "sample").click()
    for _ in range(80):
        if "已完成" in d.find_element(By.ID, "statePill").get_attribute("innerText"):
            break
        time.sleep(0.5)
    time.sleep(4)
    for name, sel in [("10_三方案对比.png", "#cmpWrap"),
                      ("11_方案建议.png", "#advWrap"),
                      ("12_决策卡.png", "#hero"),
                      ("13_决策记录.png", "#logWrap")]:
        el = d.find_element(By.CSS_SELECTOR, sel)
        d.execute_script("arguments[0].scrollIntoView({block:'center'})", el)
        time.sleep(0.8)
        el.screenshot(str(OUT / name))
        print("shot", name)
finally:
    d.quit()
