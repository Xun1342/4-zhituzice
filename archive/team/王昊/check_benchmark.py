"""校验本地基准表完整性：行数、分位单调性、两位小数、关键值抽查。

不联网，不修改数据。原文站点对脚本请求返回反爬脚本，数据由人工按原文核录。
"""

import csv
import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BENCH = PROJECT_ROOT / "data" / "benchmark_mohrss_2025.csv"
URL = "https://www.mohrss.gov.cn/SYrlzyhshbzb/laodongguanxi_/fwyd/202607/t20260708_579822.html"
EXPECTED_TOTAL = 71
EXPECTED_1_1 = 61
EXPECTED_1_3 = 10
DEC2 = re.compile(r"\d+\.\d{2}")
SPOT = {
    "404": ("4.56", "6.43", "9.60", "15.35", "23.67"),
    "2021003": ("5.85", "9.00", "14.33", "22.01", "33.13"),
    "4040502": ("4.68", "7.39", "9.88", "15.05", "20.80"),
}


def main():
    if not BENCH.exists():
        print(f"[失败] 找不到 {BENCH}")
        print(f"[提示] 当前工作目录 {Path.cwd()}，脚本按自身位置定位工程根 {PROJECT_ROOT}")
        return 1
    with BENCH.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))

    problems = []
    if len(rows) != EXPECTED_TOTAL:
        problems.append(f"行数 {len(rows)}，期望 {EXPECTED_TOTAL}")

    t11 = sum(1 for r in rows if r["表号"] == "1-1")
    t13 = sum(1 for r in rows if r["表号"] == "1-3")
    if (t11, t13) != (EXPECTED_1_1, EXPECTED_1_3):
        problems.append(f"表1-1 {t11} 行、表1-3 {t13} 行，期望 {EXPECTED_1_1}/{EXPECTED_1_3}")

    for row in rows:
        values = [row["p10"], row["p25"], row["p50"], row["p75"], row["p90"]]
        if not all(DEC2.fullmatch(v) for v in values):
            problems.append(f"{row['职业代码']} 分位值格式异常：{values}")
            continue
        nums = [float(v) for v in values]
        if not all(nums[i] <= nums[i + 1] for i in range(4)):
            problems.append(f"{row['职业代码']} {row['职业名称']} 分位非单调：{nums}")
        if row["单位"] != "万元/年":
            problems.append(f"{row['职业代码']} 单位异常：{row['单位']}")

    for code, expect in SPOT.items():
        hit = next((r for r in rows if r["职业代码"] == code), None)
        if not hit:
            problems.append(f"抽查值缺失：{code}")
            continue
        got = tuple(hit[k] for k in ("p10", "p25", "p50", "p75", "p90"))
        if got != expect:
            problems.append(f"{code} 抽查不符：期望 {expect} 实际 {got}")

    print(f"读取 {len(rows)} 行（表1-1 {t11} 行，表1-3 {t13} 行）")
    if problems:
        print("校验未通过：")
        for item in problems:
            print("  -", item)
        return 2
    print("校验通过：分位单调、两位小数、单位统一、抽查值一致")
    print(f"来源：{URL}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
