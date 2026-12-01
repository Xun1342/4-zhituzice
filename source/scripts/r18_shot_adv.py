# -*- coding: utf-8 -*-
"""R18 截图：模型接通后的方案建议卡与首屏。

等 advice 真返回（页面上出现模型名或"已核对"）再截，避免拍到"正在生成建议…"。
"""
import time
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.edge.options import Options

OUT = Path(r"C:\Users\Wu\Desktop\职途智策_交付物\R17_截图")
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
    adv_txt = ""
    for _ in range(80):
        adv_txt = d.find_element(By.ID, "advWrap").get_attribute("innerText") or ""
        if any(k in adv_txt for k in ("deepseek", "已核对", "未接入", "调用失败")):
            break
        time.sleep(0.5)
    print("adv head:", (adv_txt.split("\n") or [""])[:3])
    d.execute_script("window.scrollTo(0,0)")
    time.sleep(0.6)
    d.save_screenshot(str(OUT / "04_工作台_推演完成.png"))
    for name, sel in [("10_三方案对比.png", "#cmpWrap"),
                      ("11_方案建议.png", "#advWrap")]:
        el = d.find_element(By.CSS_SELECTOR, sel)
        d.execute_script("arguments[0].scrollIntoView({block:'center'})", el)
        time.sleep(0.8)
        el.screenshot(str(OUT / name))
        print("shot", name)
finally:
    d.quit()
