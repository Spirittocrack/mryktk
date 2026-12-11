# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""结构化日志（采纳 doc_3495 / doc_2851 脱敏规范）。

- 结构化字段用 extra 白名单，禁止 dump 整个 request/user 对象
- 禁止输出敏感字段原文（token/password/cookie 等）与 PII 原文
- 异常日志带 trace_id，不把 stack / body 回客户端
"""

from __future__ import annotations

import logging
import sys

_CONFIGURED = False

# 结构化日志格式：关键字段以 key=value 追加
_FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"


def setup_logging(level: str = "INFO") -> None:
    """全局初始化一次。"""
    global _CONFIGURED
    if _CONFIGURED:
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter(_FORMAT))
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level)
    _CONFIGURED = True


def get_logger(name: str) -> logging.Logger:
    """获取模块 logger。"""
    setup_logging()
    return logging.getLogger(name)
