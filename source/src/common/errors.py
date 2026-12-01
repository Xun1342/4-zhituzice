"""统一错误码。

计划书 V7 指定：接口层错误码固定五类，不得新增含义重叠的码。
1001 参数缺失 / 1002 格式不支持 / 1003 抽取失败 / 1004 样本不足 / 1005 超步数
"""
from __future__ import annotations

E_PARAM_MISSING = 1001
E_FORMAT_UNSUPPORTED = 1002
E_EXTRACT_FAILED = 1003
E_SAMPLE_INSUFFICIENT = 1004
E_MAX_STEPS = 1005

MESSAGES: dict[int, str] = {
    E_PARAM_MISSING: "缺少必填参数",
    E_FORMAT_UNSUPPORTED: "文件格式不支持，只接受 .docx",
    E_EXTRACT_FAILED: "文档抽取失败",
    E_SAMPLE_INSUFFICIENT: "样本不足，已降级或无法给出分位",
    E_MAX_STEPS: "推演超过最大步数",
}


def message_of(code: int) -> str:
    """取错误码对应的可读提示。未登记的码一律回默认文案，绝不暴露堆栈。"""
    return MESSAGES.get(code, "服务暂时不可用，请稍后重试")
