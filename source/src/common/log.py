"""统一日志入口。

以前每个模块各自 print，服务跑起来看不出谁慢、谁降级。这里只做一件事：
把日志级别与格式集中到一处，默认 INFO，设 ZT_LOG=DEBUG 可看到每次工具调用耗时。
"""
import logging
import os

_CONFIGURED = False


def get_logger(name: str = "zhitu") -> logging.Logger:
    global _CONFIGURED
    if not _CONFIGURED:
        level = os.environ.get("ZT_LOG", "INFO").upper()
        logging.basicConfig(
            level=getattr(logging, level, logging.INFO),
            format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
            datefmt="%H:%M:%S",
        )
        _CONFIGURED = True
    return logging.getLogger(name)
