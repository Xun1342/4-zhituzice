# -*- coding: utf-8 -*-
"""诊断工作台 runAlt 异常。"""
import time

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.edge.options import Options

o = Options()
o.add_argument("--headless=new")
o.add_argument("--disable-gpu")
o.add_argument("--window-size=1410,1100")
o.set_capability("goog:loggingPrefs", {"browser": "ALL"})

d = webdriver.Edge(options=o)
try:
    d.get("http://127.0.0.1:5000/workbench")
    time.sleep(2)
    d.execute_script("window.__errs=[];window.addEventListener('error',e=>window.__errs.push(String(e.message)+' @'+e.filename+':'+e.lineno));window.addEventListener('unhandledrejection',e=>window.__errs.push('REJ '+String(e.reason&&e.reason.message||e.reason)));")
    d.find_element(By.ID, "sample").click()
    time.sleep(12)
    print("errs:", d.execute_script("return JSON.stringify(window.__errs||[])"))
    print("statePill:", repr(d.find_element(By.ID, "statePill").get_attribute("innerText")))
    print("status:", repr(d.find_element(By.ID, "status").get_attribute("innerText")))
    print("cmpWrap.hidden:", d.execute_script("return document.getElementById('cmpWrap').hidden"))
    print("advWrap.hidden:", d.execute_script("return document.getElementById('advWrap').hidden"))
    print("cards:", d.execute_script("return document.querySelectorAll('.cmpc').length"))
    print("status_all:", d.find_element(By.ID, "status").get_attribute("textContent"))
    print("PLANS:", d.execute_script("return (typeof PLANS==='undefined')?'undef':PLANS.length"))
    for e in d.get_log("browser")[-15:]:
        print("LOG", e["level"], e["message"][:220])
finally:
    d.quit()
