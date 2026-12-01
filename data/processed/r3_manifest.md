# R3 交付清单校验

总判定：**全部通过**

| 项 | 文件 | 行数 | 字段数 | 结论 |
|---|---|---|---|---|
| profiles 真实画像 | `data\real\profiles.json` | 251 | 14 | ✅ |
| kb 知识库 | `data\real\kb.jsonl` | 218 | 9 | ✅ |
| 公司对标表 | `data\processed\companies.csv` | 12 | 13 | ✅ |
| 公司全量(含溯源) | `data\real\companies_full.json` | 12 | 14 | ✅ |
| 行业工资 | `data\processed\r3_industry_wage.csv` | 329 | 12 | ✅ |
| 24 格定档 | `data\processed\r3_24cells.csv` | 24 | 12 | ✅ |
| 异常清单 | `data\processed\r3_anomalies.csv` | 3 | 7 | ✅ |
| OCR 比对 | `data\processed\r3_stats_ocr_compare.json` | 80 | 9 | ✅ |
| 研发占比 | `data\processed\r3_rd_ratio.json` | 9 | 6 | ✅ |
| 港股 supplement | `data\processed\r3_companies_hk_supplement.csv` | 3 | 18 | ✅ |
| 上下文包 v2 | `data\processed\context_package_v2.json` | 4 | 4 | ✅ |
| 质量报告 | `data\processed\quality_report.json` | 3 | 3 | ✅ |
