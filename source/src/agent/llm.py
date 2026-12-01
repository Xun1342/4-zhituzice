"""大模型接入层（默认关闭）。

为什么要有这一层：
课程评分表里"大模型"单独占一分，A 级标准是"使用五次以上并留痕"，所以这里必须
真能调；但默认 `llm.enabled: false`，保证没有 key 的机器（评审、队友、回归脚本）
跑出来的结果与原来完全一致——不 enabled 就一步都不走。

约定：
1 key 只从环境变量读，**不进 config.yaml、不进打包、不进任何 md**；
2 供应商都用 OpenAI 兼容协议（DeepSeek 与火山方舟都是），换家只改 base_url 与 model；
3 失败不抛异常，最多重试配置次数，仍失败返回 None——由调用方降级，绝不把错误抛给用户；
4 每次调用都落一行 `data/processed/llm_calls.jsonl`，这就是评分要的"调用次数与用途"证据；
5 token 预算闸门（`llm.budget`）：超预算不发请求，直接返回 None 并在日志里标原因，
  调用方据此在 degraded 里写一行——宁可少一个语义字段，也不让账单失控。
"""
from __future__ import annotations

import json
import os
import re
import threading
import time

from src.common.config import ROOT, cfg, data_path
from src.common.log import get_logger

LOG = get_logger("llm")
CALL_LOG = data_path("processed", "llm_calls.jsonl")


def _load_dotenv() -> None:
    """读工程根 `.env`，把它当成"本机私有配置"用。

    为什么放这里而不是换个配置库：key 只该出现在一个文件里，而这个文件既不进
    git、也不进快照包；评审机器上没有 `.env` 时这一函数什么都不做，行为与纯规则
    版完全一致。规则只有三条：KEY=VALUE、跳过 `#` 与空行、已存在的环境变量优先
    （不覆盖，方便临时用 shell 里的值盖住文件里的值）。
    """
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    try:
        lines = env_file.read_text(encoding="utf-8").splitlines()
    except OSError:
        LOG.warning("读 .env 失败，按没有处理")
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key[7:].strip()
        val = val.strip().strip('"').strip("'")
        if key and val and not os.getenv(key):
            os.environ[key] = val


_load_dotenv()

# 模型有时会把 JSON 包在说明文字里，先截第一个左花括号到最后一个右花括号
JSON_RE = re.compile(r"\{[\s\S]*\}")

# ---- 会话预算计数（进程内、滚动 60 分钟）----
_SESS: dict[str, list[float]] = {}
_LOCK = threading.Lock()
_LOCAL = threading.local()   # 每个线程当前在服务哪个会话键
_LAST = {"reason": None}


def conf() -> dict:
    return cfg("llm", {}) or {}


def budget() -> dict:
    return conf().get("budget", {}) or {}


def provider() -> str:
    return str(conf().get("provider", "deepseek")).lower()


def model() -> str:
    return str(conf().get("model", "deepseek-chat"))


def api_key_env() -> str:
    return str(conf().get("api_key_env")
               or ("ARK_API_KEY" if provider() == "ark" else "DEEPSEEK_API_KEY"))


def api_key() -> str:
    return (os.getenv(api_key_env(), "") or "").strip()


def enabled() -> bool:
    """config 里的开关，允许用环境变量临时打开。

    ZHITU_LLM_ENABLED=1 只为"本机临时试用"存在：这样把 key 存进加密文件后
    不必改 config.yaml 就能验证，交付包的默认值永远是 false。
    """
    if os.getenv("ZHITU_LLM_ENABLED") == "1":
        return True
    return bool(conf().get("enabled"))


def available() -> bool:
    """开关打开 + 有 key + 装了 SDK，三者齐才认为可用。"""
    if not enabled():
        return False
    if not api_key():
        return False
    try:
        import openai  # noqa: F401
    except ImportError:
        LOG.warning("llm.enabled=true 但没装 openai，请 pip install -r requirements-llm.txt")
        return False
    return True


def state() -> dict:
    """如实报"为什么没走模型"：开关、key、SDK 三件事分开说，方便页面写清楚。

    只给状态，不读 key 值；reason 为空字符串表示三件都齐，可以用。
    """
    has_key = bool(api_key())
    try:
        import openai  # noqa: F401
        has_sdk = True
    except ImportError:
        has_sdk = False
    is_on = enabled()
    if not is_on:
        reason = "配置 llm.enabled=false，未开启"
    elif not has_key:
        reason = f"未配置环境变量 {api_key_env()}"
    elif not has_sdk:
        reason = "未安装 openai SDK"
    else:
        reason = ""
    return {"enabled": is_on, "has_key": has_key, "has_sdk": has_sdk,
            "provider": provider(), "model": model(), "reason": reason}


# --------------------------------------------------------------------------
# token 预算
# --------------------------------------------------------------------------
def estimate_tokens(text: str) -> int:
    """保守估算：1 个汉字≈1 token，其他字符≈0.25 token。

    宁可高估，也不要在 budget 上"看起来没超、账单却超了"。
    """
    if not text:
        return 0
    cn = sum(1 for ch in text if ord(ch) > 127)
    other = len(text) - cn
    return int(round(cn + other / 4.0)) + 1


def _cur_key() -> str:
    """当前线程的会话键。用线程局部而不是全局：gunicorn 多线程下，
    两个访客同时推演时不能把调用次数记到同一个人身上。"""
    return getattr(_LOCAL, "key", "default")


def set_session(key: str | None) -> None:
    """一次完整流程开始时调用，把调用计数归到同一个会话键。"""
    _LOCAL.key = str(key or "default")


def reset_budget(key: str | None = None) -> None:
    with _LOCK:
        _SESS.pop(str(key or _cur_key()), None)


def session_calls(key: str | None = None, window_sec: int = 3600) -> int:
    k = str(key or _cur_key())
    now = time.time()
    with _LOCK:
        rec = [t for t in _SESS.get(k, []) if now - t <= window_sec]
        _SESS[k] = rec
        return len(rec)


def _count_call() -> None:
    with _LOCK:
        _SESS.setdefault(_cur_key(), []).append(time.time())


def last_skip_reason() -> str | None:
    """上一次被跳过/降级的原因（budget_exceeded:session / budget_exceeded:call）。"""
    return _LAST.get("reason")


def _limit_for(use: str) -> int | None:
    b = budget()
    if use == "memo_polish":
        return int(b.get("memo_polish_tokens", 1600) or 0) or None
    cap = int(b.get("per_call_tokens", 0) or 0)
    return cap or None


def _gate(use: str, system: str, user: str,
          max_out: int) -> tuple[bool, str, str, int]:
    """返回 (是否放行, 原因, 可能被截短的 user, 本次实际允许的输出长度)。

    `per_call_tokens` 是"这一次调用的账单上限"，不是模型的输出上限。旧写法把
    `max_tokens: 800` 整份算进 600 的预算里，等于每次调用都超、每次都被拦——
    开关打开了也一样用不上模型。现在改成：先给输出留 35% 额度（不超过 max_tokens），
    剩下的按输入分；输入放不下就截中段，系统提示本身就放不下才拒绝。
    """
    _LAST["reason"] = None
    cap_sess = int(budget().get("per_session_calls", 0) or 0)
    if cap_sess and session_calls() >= cap_sess:
        _LAST["reason"] = "budget_exceeded:session"
        return False, _LAST["reason"], user, max_out
    cap_call = _limit_for(use)
    if not cap_call:
        return True, "", user, max_out
    out_reserve = min(max_out, max(200, int(cap_call * 0.35)))
    in_budget = cap_call - out_reserve
    est_sys = estimate_tokens(system)
    if in_budget - est_sys < 120:
        _LAST["reason"] = "budget_exceeded:call"
        return False, _LAST["reason"], user, max_out
    why = ""
    if estimate_tokens(user) > in_budget - est_sys:
        # 保留前 3/5 与后 2/5，中间省略——开头有任务，结尾常有结论
        keep = int((in_budget - est_sys) * 0.95)
        head = int(keep * 0.6)
        tail = max(20, keep - head)
        user = user[:head] + "\n……（按 token 预算截断）……\n" + user[-tail:]
        why = "trimmed"
        LOG.info("输入超 per_call_tokens，已截断：use=%s keep≈%s", use, keep)
    in_est = est_sys + estimate_tokens(user)
    out_cap = max(200, min(max_out, cap_call - in_est))
    return True, why, user, out_cap


def _client():
    from openai import OpenAI
    return OpenAI(
        api_key=api_key(),
        base_url=str(conf().get("base_url", "https://api.deepseek.com")),
        timeout=float(conf().get("timeout_sec", 30)),
    )


def log_call(use: str, seconds: float, ok: bool, tokens=None, attempt: int = 1,
             note: str | None = None, usage: dict | None = None) -> None:
    """每次调用记一行。评分要看的"调用次数与用途"直接从这里统计。"""
    try:
        CALL_LOG.parent.mkdir(parents=True, exist_ok=True)
        rec = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "provider": provider(),
            "model": model(),
            "use": use,
            "ok": bool(ok),
            "attempt": int(attempt),
            "ms": round(seconds * 1000, 1),
            "tokens": tokens,
        }
        if usage:
            rec["prompt_tokens"] = usage.get("prompt")
            rec["completion_tokens"] = usage.get("completion")
        if note:
            rec["note"] = note[:160]
        with CALL_LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        LOG.warning("llm 调用日志写不进去：%s", CALL_LOG)


def chat_json(system: str, user: str, use: str = "field_extract") -> dict | None:
    """要一段 JSON 回来。成功返回 dict，失败返回 None（调用方负责降级）。"""
    if not available():
        return None
    max_out = int(conf().get("max_tokens", 800))
    ok, why, user, max_out = _gate(use, system, user, max_out)
    if not ok:
        log_call(use, 0.0, False, None, 1, note=why)
        LOG.warning("token 预算闸门拦下（%s）：%s", use, why)
        return None
    attempts = int(conf().get("retries", 2)) + 1
    last_note = ""
    for i in range(attempts):
        t0 = time.perf_counter()
        tokens = None
        try:
            r = _client().chat.completions.create(
                model=model(),
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                temperature=float(conf().get("temperature", cfg("llm_temperature", 0))),
                max_tokens=max_out,
                response_format={"type": "json_object"},
            )
            txt = (r.choices[0].message.content or "").strip()
            u = getattr(r, "usage", None)
            tokens = getattr(u, "total_tokens", None)
            usage = {"prompt": getattr(u, "prompt_tokens", None),
                     "completion": getattr(u, "completion_tokens", None)} if u else None
            m = JSON_RE.search(txt)
            data = json.loads(m.group(0)) if m else None
            if isinstance(data, dict):
                _count_call()
                log_call(use, time.perf_counter() - t0, True, tokens, i + 1, usage=usage,
                         note=("trimmed" if why == "trimmed" else None))
                return data
            last_note = f"返回不是 JSON：{txt[:120]}"
        except Exception as exc:  # noqa: BLE001
            last_note = f"{type(exc).__name__}: {exc}"
        log_call(use, time.perf_counter() - t0, False, tokens, i + 1, last_note)
    LOG.warning("llm 调用最终失败（%s）：%s", use, last_note)
    return None


def call_stats() -> dict:
    """统计调用次数与用途，给报告附录与验收留痕用。"""
    out = {"total": 0, "ok": 0, "by_use": {}, "tokens": 0, "last_ts": None}
    if not CALL_LOG.exists():
        return out
    with CALL_LOG.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            out["total"] += 1
            if rec.get("ok"):
                out["ok"] += 1
            use = rec.get("use") or "unknown"
            out["by_use"][use] = out["by_use"].get(use, 0) + 1
            out["tokens"] += int(rec.get("tokens") or 0)
            out["last_ts"] = rec.get("ts")
    return out
