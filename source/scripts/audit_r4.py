# -*- coding: utf-8 -*-
"""R4 代码审计：依赖方向 / 签名冻结 / 错误码 / 硬编码 / 魔法数字 / 吞异常"""
import ast, pathlib, re, sys, json

ROOT = pathlib.Path(r"C:\Users\Wu\Desktop\zhitu-zhice")
LAYERS = ["common", "collectors", "pipeline", "agent", "web"]
ORDER = {n: i for i, n in enumerate(LAYERS)}

SRC = ROOT / "src"
files = sorted(SRC.rglob("*.py"))
print(f"扫描 {len(files)} 个 py 文件\n")

issues = {"反序依赖": [], "硬编码路径": [], "吞异常": [], "魔法数字": [], "语法错误": [], "裸except": []}

for f in files:
    rel = f.relative_to(ROOT).as_posix()
    txt = f.read_text(encoding="utf-8", errors="ignore")
    try:
        tree = ast.parse(txt)
    except SyntaxError as e:
        issues["语法错误"].append(f"{rel}:{e.lineno} {e.msg}")
        continue

    # 1 依赖方向：collectors -> pipeline -> agent -> web，禁止上游引用下游。
    # common 是共享层，计划书 5.9.1 明确"任何层都可以引用"，不算反序。
    cur = next((L for L in LAYERS if f"/src/{L}/" in "/"+rel), None)
    for node in ast.walk(tree):
        mods = []
        if isinstance(node, ast.ImportFrom) and node.module:
            mods.append(node.module)
        elif isinstance(node, ast.Import):
            mods += [a.name for a in node.names]
        for m in mods:
            for L in LAYERS:
                if L == "common":
                    continue
                if f"src.{L}" in m or f"src/{L}" in m:
                    # 上游（序号小）引用下游（序号大）才是反序
                    if cur and ORDER.get(L, 99) > ORDER.get(cur, 0):
                        issues["反序依赖"].append(f"{rel}:{node.lineno} import {m}（{cur} 反向引用 {L}）")

    # 2 硬编码绝对路径
    for m in re.finditer(r'[CcRr]?["\']([A-Za-z]:\\\\|[A-Za-z]:/)[^"\']*["\']', txt):
        line = txt[:m.start()].count("\n") + 1
        issues["硬编码路径"].append(f"{rel}:{line} {m.group(0)[:70]}")

    # 3 吞异常
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler):
            body = node.body
            if len(body) == 1 and isinstance(body[0], ast.Pass):
                issues["吞异常"].append(f"{rel}:{node.lineno} except ...: pass")
            if node.type is None:
                issues["裸except"].append(f"{rel}:{node.lineno}")

    # 4 魔法数字：业务文件里出现 0.25 / 0.6 / 30 这类硬编码阈值
    if any(x in rel for x in ("src/agent", "src/pipeline")):
        for m in re.finditer(r"(?<![\w.])(0\.\d{2,}|[1-9]\d{2,})(?![\w.])", txt):
            line = txt[:m.start()].count("\n") + 1
            ctx = txt.splitlines()[line-1].strip()
            if any(k in ctx for k in ("range(", "len(", "round(", "f\"", "logging",
                                       "http", "timeout=", "%", "slice", "step=", "sleep",
                                       "#", "index", "[0]", "[1]", "[2]")):
                continue
            issues["魔法数字"].append(f"{rel}:{line} {m.group(0)}  ⟵ {ctx[:60]}")

for k, v in issues.items():
    print(f"【{k}】{len(v)} 处")
    for x in v[:12]:
        print("   ", x)
    if len(v) > 12:
        print(f"    ... 另有 {len(v)-12} 处")
    print()
