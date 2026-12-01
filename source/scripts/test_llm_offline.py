# -*- coding: utf-8 -*-
"""大模型语义补全的离线契约测试（不需要 key、不需要 openai、不花一分钱）。

用桩替换 llm.chat_json，验证三件事：
  1 合法返回 + 段号真实存在  → 字段被补上，is_semantic_mock 变 false
  2 段号不存在            → 值被丢弃，宁缺不给假依据
  3 模型没返回            → 回落规则结果，抽取照常成功

跑法：python scripts/test_llm_offline.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.agent import llm        # noqa: E402
from src.agent import extract as ex  # noqa: E402

# 语义缓存跨用例生效会把用例 1 的结果塞给用例 2，假段号走不到校验。
# 三个用例必须打在自己的缓存文件上。
import tempfile  # noqa: E402
ex.SEM_CACHE = Path(tempfile.gettempdir()) / "zhitu_sem_test_cache.json"


def reset_cache() -> None:
    """每个用例前清一次：用例 1 写入的合法缓存会被用例 2 直接命中。"""
    try:
        ex.SEM_CACHE.unlink()
    except OSError:
        pass


reset_cache()

SAMPLE = str(ROOT / "src" / "web" / "static" / "sample_s1.docx")
ok_all = True


def check(name: str, cond: bool, detail: str = "") -> None:
    global ok_all
    ok_all = ok_all and cond
    print(("[PASS] " if cond else "[FAIL] ") + name + (f"  ← {detail}" if detail else ""))


ORIG_AVAILABLE, ORIG_CHAT = llm.available, llm.chat_json

# ---- 1 合法返回 ----
llm.available = lambda: True
llm.chat_json = lambda s, u, use="x": {
    "fields": {"business_line": {"value": "面向政企的软件外包与运维服务", "evidence": "文档第 1 段"}}
}
d = ex.extract(SAMPLE)["data"]
f = d["fields"].get("business_line")
check("1 合法返回被采纳", bool(f) and f["value"] == "面向政企的软件外包与运维服务", str(f))
check("1a 带原文定位", bool(f) and f["evidence"] == "文档第 1 段", str(f and f["evidence"]))
check("1b is_semantic_mock 置 false", d["is_semantic_mock"] is False, str(d["is_semantic_mock"]))
check("1c extractor 标 rule+llm", d["extractor"] == "rule+llm", d["extractor"])

# ---- 2 段号不存在 ----
reset_cache()
llm.chat_json = lambda s, u, use="x": {
    "fields": {"business_line": {"value": "编出来的业务", "evidence": "文档第 999 段"}}
}
d = ex.extract(SAMPLE)["data"]
check("2 假段号被丢弃", "business_line" not in d["fields"], str(d["fields"].get("business_line")))
check("2a 仍标语义桩", d["is_semantic_mock"] is True, str(d["is_semantic_mock"]))
check("2b 说明写明已丢弃", "丢弃" in (d["llm"]["note"] or ""), str(d["llm"]["note"]))

# ---- 3 模型没返回 ----
llm.chat_json = lambda s, u, use="x": None
d = ex.extract(SAMPLE)["data"]
check("3 空返回不炸", d["coverage"]["decisive_hit"].endswith("/5"), str(d["coverage"]))
check("3a 回落规则结果", d["extractor"] == "rule_only", d["extractor"])
check("3b 原有字段不受影响", "pain_points" in d["fields"], str(list(d["fields"])))

# ---- 还原 ----
llm.available, llm.chat_json = ORIG_AVAILABLE, ORIG_CHAT

print("\n" + ("全部通过" if ok_all else "有失败项"))
sys.exit(0 if ok_all else 1)
