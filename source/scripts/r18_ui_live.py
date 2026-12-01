# -*- coding: utf-8 -*-
"""R18 线上实拍：无认证直连公网地址，验证模型建议在真实部署上生效。"""
import time
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.edge.options import Options

OUT = Path(r"C:\Users\Wu\Desktop\职途智策_交付物\R18_截图")
OUT.mkdir(parents=True, exist_ok=True)
o = Options()
o.add_argument("--headless=new")
o.add_argument("--disable-gpu")
o.add_argument("--window-size=1410,1400")
o.add_argument("--lang=zh-CN")
d = webdriver.Edge(options=o)
try:
    d.get("http://121.36.74.98/")
    time.sleep(2)
    d.save_screenshot(str(OUT / "01_线上_首页.png"))
    d.get("http://121.36.74.98/workbench")
    time.sleep(2)
    d.find_element(By.ID, "sample").click()
    for _ in range(120):
        if "已完成" in d.find_element(By.ID, "statePill").get_attribute("innerText"):
            break
        time.sleep(0.5)
    txt = ""
    for _ in range(120):
        txt = d.find_element(By.ID, "advWrap").get_attribute("innerText") or ""
        if any(k in txt for k in ("deepseek", "已核对", "调用失败", "未接入")):
            break
        time.sleep(0.5)
    print("adv:", " | ".join(txt.split("\n")[:3]))
    d.execute_script("window.scrollTo(0,0)")
    time.sleep(0.5)
    d.save_screenshot(str(OUT / "02_线上_推演首屏.png"))
    el = d.find_element(By.CSS_SELECTOR, "#advWrap")
    d.execute_script("arguments[0].scrollIntoView({block:'center'})", el)
    time.sleep(0.8)
    el.screenshot(str(OUT / "03_线上_方案建议.png"))
    print("done")
finally:
    d.quit()
