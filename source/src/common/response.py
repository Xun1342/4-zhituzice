"""两层返回外壳，严格分开，这是全项目最容易踩的一个坑。

工具层（src/agent/tools.py）：{"ok": bool, "data": ..., "error": {"code","message"} | None}
接口层（src/web/api/）：      {"code": int, "data": ..., "msg": str}

为什么必须分开：工具层要给 Agent 判断降级还是追问，所以用 ok 布尔；
接口层要给前端与评测脚本判断业务结果，所以用数字 code，0 表示成功。
两套壳不许混用，混了就会出现"前端拿到 ok 字段为空"这类难查的问题。

约定：接口层 HTTP 状态码一律 200，业务结果只看 code 字段。
例外只有文件过大等传输层问题才用 413，且仍带 code。
"""
from __future__ import annotations

from typing import Any

from .errors import message_of


# ---------- 工具层 ----------
def tool_ok(data: Any) -> dict:
    return {"ok": True, "data": data, "error": None}


def tool_err(code: int, message: str | None = None) -> dict:
    return {"ok": False, "data": None, "error": {"code": code, "message": message or message_of(code)}}


# ---------- 接口层 ----------
def api_ok(data: Any, msg: str = "ok") -> dict:
    return {"code": 0, "data": data, "msg": msg}


def api_err(code: int, msg: str | None = None) -> dict:
    return {"code": code, "data": None, "msg": msg or message_of(code)}


def unwrap_tool(result: dict) -> tuple[bool, Any, int | None]:
    """把工具返回值拆成 (是否成功, 数据, 错误码)。接口层统一走这个函数，
    这样任何工具内部失败都不会变成 500，而是变成可读的业务错误码。"""
    if not isinstance(result, dict):
        return False, None, 1003
    if result.get("ok"):
        return True, result.get("data"), None
    err = result.get("error") or {}
    return False, None, int(err.get("code", 1003) or 1003)
