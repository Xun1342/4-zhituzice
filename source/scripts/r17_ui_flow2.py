# -*- coding: utf-8 -*-
"""R17 全功能验收（第二轮）：文档上传 → 字段核对 → 推演 → 导出下载 → 市场查询 → 问卷提交。"""
from __future__ import annotations

import sys
import time
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.edge.options import Options

BASE = "http://127.0.0.1:5000"
DOCX = r"C:\Users\Wu\Desktop\zhitu-zhice\data\mock\sample_s1.docx"
OUT = Path(r"C:\Users\Wu\Desktop\职途智策_交付物\R17_截图")
o = Options()
o.add_argument("--headless=new")
o.add_argument("--disable-gpu")
o.add_argument("--window-size=1410,1100")
o.add_argument("--lang=zh-CN")
d = webdriver.Edge(options=o)
fails = []


def wait(fn, sec=60, step=0.5):
    t0 = time.time()
    while time.time() - t0 < sec:
        try:
            v = fn()
            if v:
                return v
        except Exception:
            pass
        time.sleep(step)
    return None


try:
    # ---- 1 上传 ----
    d.get(BASE + "/")
    time.sleep(2)
    files = d.find_elements(By.CSS_SELECTOR, "input[type=file]")
    if not files:
        fails.append("首页没有上传控件")
    else:
        files[0].send_keys(DOCX)
        time.sleep(1)
        btns = [b for b in d.find_elements(By.CSS_SELECTOR, "button") if "上传并解析" in b.get_attribute("innerText")]
        if not btns:
            fails.append("未找到「上传并解析」按钮")
        else:
            btns[0].click()
            ok = wait(lambda: any(k in d.find_element(By.TAG_NAME, "body").get_attribute("innerText")
                                  for k in ("已解析", "字段", "组织", "预算")), 60)
            print("上传解析:", bool(ok))
            t = d.find_element(By.TAG_NAME, "body").get_attribute("innerText")
            print("  解析后片段:", t[t.find("第") if "第" in t else 0:][:160].replace("\n", " | "))
            d.save_screenshot(str(OUT / "07_首页_上传解析.png"))

    # ---- 2 进入工作台并推演 ----
    if "已解析" in t or "字段" in t:
        go = [b for b in d.find_elements(By.CSS_SELECTOR, "button,a") if "推演" in b.get_attribute("innerText")]
        if go:
            go[-1].click()
            time.sleep(2)
    d.get(BASE + "/workbench")
    time.sleep(2)
    d.find_element(By.ID, "sample").click()
    ok = wait(lambda: "已完成" in d.find_element(By.ID, "statePill").get_attribute("innerText"), 60)
    print("推演:", ok)
    time.sleep(3)

    # ---- 3 导出建议书 ----
    exp = [b for b in d.find_elements(By.CSS_SELECTOR, "button,a") if "导出建议书" in b.get_attribute("innerText")]
    if exp:
        exp[0].click()
        ok = wait(lambda: "已生成" in d.find_element(By.ID, "status").get_attribute("innerText"), 60)
        print("导出:", ok, "|", d.find_element(By.ID, "status").get_attribute("innerText"))
        if not ok:
            fails.append("导出未完成")
    else:
        fails.append("未找到导出按钮")

    # ---- 4 问卷提交 ----
    card = d.find_element(By.ID, "cardSurvey")
    nums = card.find_elements(By.CSS_SELECTOR, "input")
    if nums:
        for inp, v in zip(nums[:3], ("9", "120", "118")):
            inp.clear()
            inp.send_keys(v)
        d.execute_script("arguments[0].scrollIntoView({block:'center'})", card)
        btn = card.find_element(By.CSS_SELECTOR, "button")
        btn.click()
        time.sleep(4)
        print("问卷:", card.get_attribute("innerText")[:120].replace("\n", " | "))
        d.save_screenshot(str(OUT / "08_工作台_问卷.png"))
    else:
        fails.append("问卷卡没有输入框")

    # ---- 5 市场页查询 ----
    d.get(BASE + "/market")
    time.sleep(2)
    btns = [b for b in d.find_elements(By.CSS_SELECTOR, "button") if any(k in b.get_attribute("innerText") for k in ("对比", "查询", "查"))]
    if btns:
        btns[0].click()
        time.sleep(5)
        t = d.find_element(By.TAG_NAME, "body").get_attribute("innerText")
        print("市场交互后长度:", len(t))
        d.save_screenshot(str(OUT / "09_薪资分位_查询后.png"))
    else:
        fails.append("市场页没有查询按钮")

finally:
    print("FAILS:", fails or "none")
    d.quit()
    sys.exit(1 if fails else 0)
