# -*- coding: utf-8 -*-
"""大模型通路自检 + 使用留痕统计。

用法：
    python scripts/smoke_llm.py              # 检查配置；未启用时只打印怎么开，不报错
    $env:DEEPSEEK_API_KEY="sk-..."; python scripts/smoke_llm.py

没 key 的机器（评审、队友、CI）跑出来是"未启用"，退出码 0——这一层不许把主链路带崩。
"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.agent import llm            # noqa: E402
from src.agent.extract import extract  # noqa: E402

print("配置：", json.dumps(llm.conf(), ensure_ascii=False))
print("开关：", "开" if llm.enabled() else "关",
      "（config: %s / 环境变量 ZHITU_LLM_ENABLED: %s）"
      % (llm.conf().get("enabled"), os.getenv("ZHITU_LLM_ENABLED") or "未设"))
print("key 变量：", llm.api_key_env(), "（有值）" if llm.api_key() else "（未设置）")
try:
    import openai  # noqa: F401
    sdk = "已安装 " + getattr(openai, "__version__", "")
except ImportError:
    sdk = "未安装"
print("SDK：", sdk)
print("可用：", llm.available())

if not llm.available():
    missing = []
    if not llm.enabled():
        missing.append("开关（config.yaml llm.enabled 或环境变量 ZHITU_LLM_ENABLED=1）")
    if not llm.api_key():
        missing.append("key（pwsh -File scripts\\llm_key.ps1 set）")
    if sdk == "未安装":
        missing.append("SDK（pip install -r requirements-llm.txt）")
    print("\n未启用，缺：" + " + ".join(missing))
    print("历史调用统计：", json.dumps(llm.call_stats(), ensure_ascii=False))
    sys.exit(0)

sample = ROOT / "src" / "web" / "static" / "sample_s1.docx"
r = extract(str(sample))
if not r.get("ok"):
    print("抽取失败：", r.get("error"))
    sys.exit(1)

d = r["data"]
print("\n抽取结果：", d["coverage"])
print("extractor =", d["extractor"], "| is_semantic_mock =", d["is_semantic_mock"])
print("llm =", json.dumps(d["llm"], ensure_ascii=False))
for k in ("business_line", "pain_points"):
    if k in d["fields"]:
        f = d["fields"][k]
        print(f"  {k}: {f['value'][:50]}　@ {f['evidence']}")
print("\n调用统计：", json.dumps(llm.call_stats(), ensure_ascii=False))
print("调用明细：data/processed/llm_calls.jsonl")
