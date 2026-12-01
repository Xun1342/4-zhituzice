"""parse_salary 黄金用例：20 条。运行方式见文件末尾。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.collectors.parse_salary import parse_salary

U = (None, None, None, "unparsed")

CASES = [
    {"id": 1, "raw": "30-60K·15薪", "expect": (45.0, 90.0, 15, "ok"),
     "why": "月薪带发薪月数，用中位月薪乘 15：30K/60K → 3/6 万，×15"},
    {"id": 2, "raw": "15-25K", "expect": (18.0, 30.0, 12, "ok"),
     "why": "月薪无月数，默认乘 12"},
    {"id": 3, "raw": "3-5万", "expect": (36.0, 60.0, 12, "ok"),
     "why": "数值小于 10 且带「万」，判为月薪乘 12"},
    {"id": 4, "raw": "20-35万/年", "expect": (20.0, 35.0, 12, "ok"),
     "why": "明确年薪，直接取数不再折算"},
    {"id": 5, "raw": "300-500元/天", "expect": (7.83, 13.05, 12, "ok"),
     "why": "日薪 × 21.75 × 12：300×261=7.83 万，500×261=13.05 万"},
    {"id": 6, "raw": "面议", "expect": U, "why": "无数字，status=unparsed 且各字段置空"},
    {"id": 7, "raw": "薪资面谈", "expect": U, "why": "同义表述，不得被当作 0 元"},
    {"id": 8, "raw": "３０-６０Ｋ·１５薪", "expect": (45.0, 90.0, 15, "ok"),
     "why": "全角数字、全角 K、全角间隔号，须与用例 1 等价"},
    {"id": 9, "raw": "10-20k", "expect": (12.0, 24.0, 12, "ok"),
     "why": "小写 k 与大写 K 等价"},
    {"id": 10, "raw": "8-12千", "expect": (9.6, 14.4, 12, "ok"),
     "why": "「千」等价于 K：8 千 = 0.8 万/月"},
    {"id": 11, "raw": "6-9千·14薪", "expect": (8.4, 12.6, 14, "ok"),
     "why": "「千」与「薪」组合，先剥月数再判单位"},
    {"id": 12, "raw": "30K", "expect": (36.0, 36.0, 12, "ok"),
     "why": "单值区间，min=max，不能因缺上限而丢弃"},
    {"id": 13, "raw": "20K-35K", "expect": (24.0, 42.0, 12, "ok"),
     "why": "单位写在两个数字后面，只解析一次单位"},
    {"id": 14, "raw": "15~25K", "expect": (18.0, 30.0, 12, "ok"),
     "why": "波浪号作分隔符，归一化为短横"},
    {"id": 15, "raw": "8000-12000元/月", "expect": (9.6, 14.4, 12, "ok"),
     "why": "纯元/月，除以 10000 折万"},
    {"id": 16, "raw": "200元/天", "expect": (5.22, 5.22, 12, "ok"),
     "why": "日薪单值：200×261=5.22 万"},
    {"id": 17, "raw": "25万/年", "expect": (25.0, 25.0, 12, "ok"),
     "why": "年薪单值"},
    {"id": 18, "raw": "5-8万/年", "expect": (5.0, 8.0, 12, "ok"),
     "why": "数值小于 10 但带「/年」，年份标识优先于「小于 10 判月薪」规则"},
    {"id": 19, "raw": "15-25K·十二薪", "expect": (18.0, 30.0, 12, "ok"),
     "why": "中文数字月数，十二薪 = 12"},
    {"id": 20, "raw": "薪资面议", "expect": U, "why": "unparsed 的第三种写法"},
]


class TestParseSalary(unittest.TestCase):
    def test_case_count_is_20(self):
        self.assertEqual(len(CASES), 20)

    def test_golden_cases(self):
        for case in CASES:
            with self.subTest(case_id=case["id"], raw=case["raw"]):
                got = parse_salary(case["raw"])
                self.assertEqual(
                    got, case["expect"],
                    msg=f"用例 {case['id']} 失败：{case['raw']} 期望 {case['expect']} 实际 {got}"
                )

    def test_unparsed_never_zero(self):
        for raw in ("面议", "薪资面谈", "", None, "薪资待定"):
            with self.subTest(raw=raw):
                got = parse_salary(raw)
                self.assertEqual(got[3], "unparsed")
                self.assertIsNone(got[0])
                self.assertIsNone(got[1])

    def test_months_are_int(self):
        for case in CASES:
            if case["expect"][3] == "ok":
                with self.subTest(raw=case["raw"]):
                    self.assertIsInstance(parse_salary(case["raw"])[2], int)


def main():
    total = len(CASES)
    passed = 0
    print(f"{'#':<3}{'输入':<20}{'期望(min,max,months)':<24}{'实际':<24}{'结果'}")
    print("-" * 88)
    for case in CASES:
        got = parse_salary(case["raw"])
        ok = got == case["expect"]
        passed += ok
        shown = case["raw"] if len(case["raw"]) <= 18 else case["raw"][:17] + "…"
        print(f"{case['id']:<3}{shown:<20}{str(case['expect'][:3]):<24}{str(got[:3]):<24}{'PASS' if ok else 'FAIL -> ' + str(case['expect'])}")
        if not ok:
            print(f"    用例目的：{case['why']}")
    print("-" * 88)
    print(f"通过 {passed}/{total}")
    return 0 if passed == total else 1


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--unittest":
        unittest.main(argv=[sys.argv[0]], exit=True)
    else:
        sys.exit(main())
