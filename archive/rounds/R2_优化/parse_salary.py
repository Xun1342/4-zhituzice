"""薪资解析器：把招聘列表里的薪资原文统一折算为「万元/年」。"""

import re
import unicodedata

UNPARSED = "unparsed"
OK = "ok"

DAYS_PER_MONTH = 21.75
MONTHS_PER_YEAR = 12
DEFAULT_MONTHS = 12

_CN_DIGIT = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3,
    "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}

_NUM_RE = re.compile(r"\d+(?:\.\d+)?")
_ARABIC_MONTHS_RE = re.compile(r"(\d+(?:\.\d+)?)\s*薪")
_CN_MONTHS_RE = re.compile(r"([零〇一二两三四五六七八九十]{1,3})\s*薪")

_UNPARSED_WORDS = ("面议", "面谈", "待定", "议价", "详谈", "薪资面议", "工资面议")


def _cn_to_int(text):
    if "十" in text:
        left, _, right = text.partition("十")
        tens = _CN_DIGIT.get(left, 1) if left else 1
        ones = _CN_DIGIT.get(right, 0) if right else 0
        return tens * 10 + ones
    total = 0
    for ch in text:
        if ch not in _CN_DIGIT:
            return None
        total = total * 10 + _CN_DIGIT[ch]
    return total


def _normalize(raw):
    if raw is None:
        return ""
    text = unicodedata.normalize("NFKC", str(raw))
    for ch in ("～", "~", "—", "–", "至", "到", "﹣", "－", "‐", "‑"):
        text = text.replace(ch, "-")
    text = re.sub(r"[\s\u00a0\u3000]", "", text)
    return text


def _pick_months(text):
    match = _ARABIC_MONTHS_RE.search(text)
    if match:
        value = int(float(match.group(1)))
        return value, text[:match.start()] + "|" + text[match.end():]
    match = _CN_MONTHS_RE.search(text)
    if match:
        value = _cn_to_int(match.group(1))
        if value:
            return value, text[:match.start()] + "|" + text[match.end():]
    return None, text


def parse_salary(raw):
    """返回 (min_year, max_year, months, status)，单位万元/年。解析失败返回 (None, None, None, 'unparsed')。"""
    text = _normalize(raw)
    if not text:
        return (None, None, None, UNPARSED)
    if any(word in text for word in _UNPARSED_WORDS):
        return (None, None, None, UNPARSED)

    months, rest = _pick_months(text)
    if months is None:
        months = DEFAULT_MONTHS
    elif not 1 <= months <= 24:
        months = DEFAULT_MONTHS

    numbers = [float(item) for item in _NUM_RE.findall(rest)]
    if not numbers:
        return (None, None, None, UNPARSED)
    low = min(numbers)
    high = max(numbers)
    if low <= 0:
        return (None, None, None, UNPARSED)

    body = rest
    lowered = body.lower()
    has_wan = "万" in body
    has_k = "k" in lowered or "千" in body
    is_daily = "/天" in body or "/日" in body or "每天" in body
    is_annual = "/年" in body or "年薪" in body or "元/年" in body
    is_month = "/月" in body or "元/月" in body

    if not (has_wan or has_k or is_daily or is_annual or is_month):
        return (None, None, None, UNPARSED)

    if is_daily:
        year_min = low * DAYS_PER_MONTH * MONTHS_PER_YEAR / 10000.0
        year_max = high * DAYS_PER_MONTH * MONTHS_PER_YEAR / 10000.0
    elif is_annual:
        if has_wan:
            year_min, year_max = low, high
        else:
            year_min, year_max = low / 10000.0, high / 10000.0
    elif has_wan and high >= 10:
        year_min, year_max = low, high
    else:
        if has_k:
            monthly_min, monthly_max = low / 10.0, high / 10.0
        elif has_wan:
            monthly_min, monthly_max = low, high
        else:
            monthly_min, monthly_max = low / 10000.0, high / 10000.0
        year_min = monthly_min * months
        year_max = monthly_max * months

    return (round(year_min, 2), round(year_max, 2), int(months), OK)


def in_sane_range(min_year, max_year, lower=3.0, upper=300.0):
    """自检用：判断年化结果是否落在 3 万–300 万。"""
    if min_year is None or max_year is None:
        return False
    return lower <= min_year <= upper and lower <= max_year <= upper


if __name__ == "__main__":
    samples = [
        "30-60K·15薪", "15-25K", "3-5万", "20-35万/年",
        "300-500元/天", "面议", "薪资面谈", "３０-６０Ｋ·１５薪",
    ]
    for item in samples:
        print(f"{item:<18} -> {parse_salary(item)}")
