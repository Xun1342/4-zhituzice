import requests, pathlib, time
URL = "https://www1.hkexnews.hk/listedco/listconews/sehk/2026/0428/2026042800524.pdf"
dst = pathlib.Path(r"C:\Users\Wu\Desktop\zhitu-zhice\data\raw\r3_annual\0777_HK_hk_2025.pdf")
h = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
     "Referer": "https://www.hkexnews.hk/"}
t0 = time.time()
with requests.get(URL, headers=h, stream=True, timeout=120) as r:
    r.raise_for_status()
    with dst.open("wb") as f:
        for chunk in r.iter_content(1 << 16):
            f.write(chunk)
print("下载完成", round(dst.stat().st_size / 1e6, 2), "MB", round(time.time() - t0, 1), "s")
