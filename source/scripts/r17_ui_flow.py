# -*- coding: utf-8 -*-
"""R17 全流程浏览器验收：四页 + 示例推演 + 三方案 + offer 校验 + 存档 + 折叠展开 + 截图。"""
from __future__ import annotations

import sys
import time
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.edge.options import Options

OUT = Path(r"C:\Users\Wu\Desktop\职途智策_交付物\R17_截图")
OUT.mkdir(parents=True, exist_ok=True)
BASE = "http://127.0.0.1:5000"
DOCS = Path(r"C:\Users\Wu\Desktop\zhitu-zhice\docs")

o = Options()
o.add_argument("--headless=new")
o.add_argument("--disable-gpu")
o.add_argument("--no-sandbox")
o.add_argument("--window-size=1410,1100")
o.add_argument("--lang=zh-CN")

d = webdriver.Edge(options=o)
d.set_page_load_timeout(45)
fails = []
txt_all = []


def txt():
    return d.find_element(By.TAG_NAME, "body").get_attribute("innerText")


def shot(name):
    d.execute_script("window.scrollTo(0,0)")
    time.sleep(0.6)
    f = OUT / name
    d.save_screenshot(str(f))
    print("  shot", f.name)


def page(path, name):
    d.get(BASE + path)
    time.sleep(2.2)
    t = txt()
    txt_all.append(f"\n===== {path} =====\n{t}")
    print(f"[{path}] {len(t)} chars")
    shot(name)
    return t


def wait_until(fn, sec=45, step=0.5):
    t0 = time.time()
    while time.time() - t0 < sec:
        try:
            if fn():
                return True
        except Exception:
            pass
        time.sleep(step)
    return False


try:
    t = page("/", "01_首页.png")
    for kw in ("上传需求", "推演工作台", "薪资分位", "求职参考"):
        if kw not in t:
            fails.append(f"首页缺导航「{kw}」")

    t = page("/market", "02_薪资分位.png")
    for kw in ("3,167", "薪资分位查询"):
        if kw not in t:
            fails.append(f"市场缺「{kw}」")

    t = page("/mirror", "03_求职参考.png")
    if "求职参考" not in t:
        fails.append("求职页标题异常")

    # ---- 工作台：走完整流程 ----
    d.get(BASE + "/workbench")
    time.sleep(2.0)
    d.find_element(By.ID, "sample").click()
    ok = wait_until(lambda: "已完成" in d.find_element(By.ID, "statePill").get_attribute("innerText"))
    print("推演完成:", ok)
    if not ok:
        fails.append("示例推演未完成")
    time.sleep(3.0)  # 等 advice / log

    # 三方案卡数值
    cards = d.find_elements(By.CSS_SELECTOR, ".cmpc")
    print("方案卡数量:", len(cards))
    vals = []
    for c in cards:
        vals.append(c.get_attribute("innerText").replace("\n", " | ")[:120])
    for v in vals:
        print("  ", v)
    if len(cards) not in (2, 3):
        fails.append(f"方案卡数量异常 {len(cards)}")

    print("advMeta:", d.find_element(By.ID, "advMeta").get_attribute("innerText"))
    print("verdict:", d.find_element(By.ID, "verdict").get_attribute("innerText"))

    # 展开全部折叠
    for s in d.find_elements(By.CSS_SELECTOR, "details"):
        try:
            if not s.is_displayed():
                d.execute_script("arguments[0].scrollIntoView({block:'center'})", s)
            d.execute_script("arguments[0].open = true", s)
        except Exception:
            pass
    time.sleep(1.0)

    # offer 校验
    y = d.find_element(By.ID, "ofYear")
    y.clear()
    y.send_keys("18")
    d.find_element(By.ID, "btnOffer").click()
    ok = wait_until(lambda: "已判定" in d.find_element(By.ID, "ofTip").get_attribute("innerText"), 20)
    print("offer 校验:", ok, "|", d.find_element(By.ID, "ofTip").get_attribute("innerText"))
    if not ok:
        fails.append("offer 校验未返回")
    print("offer 输出:", d.find_element(By.ID, "offerOut").get_attribute("innerText")[:200].replace("\n", " | "))

    # 保存决策
    d.find_element(By.ID, "btnSaveDecision").click()
    ok = wait_until(lambda: "读取中" not in d.find_element(By.ID, "logList").get_attribute("innerText"), 25)
    print("决策存档:", ok, "|", d.find_element(By.ID, "saveTip").get_attribute("innerText"))
    if not ok:
        fails.append("决策存档未完成")
    print("日志:", d.find_element(By.ID, "logList").get_attribute("innerText")[:220].replace("\n", " | "))

    t = txt()
    txt_all.append(f"\n===== /workbench (示例推演完成后) =====\n{t}")
    shot("04_工作台_推演完成.png")

    # 整页长图
    h = d.execute_script("return document.body.scrollHeight")
    d.set_window_size(1410, min(4000, int(h) + 40))
    time.sleep(1.2)
    d.save_screenshot(str(OUT / "05_工作台_全页.png"))
    print("  shot 05_工作台_全页.png", h, "px")

    # 空态：不带上下文直接打开工作台
    d.get(BASE + "/workbench")
    time.sleep(1.5)
    d.execute_script("sessionStorage.clear()")
    d.get(BASE + "/workbench")
    time.sleep(1.5)
    t = txt()
    print("空态:", t[:140].replace("\n", " | "))
    shot("06_工作台_空态.png")

finally:
    (DOCS / "ui_dom_text.txt").write_text("\n".join(txt_all), encoding="utf-8")
    print("\nFAILS:", fails or "none")
    d.quit()
    sys.exit(1 if fails else 0)
