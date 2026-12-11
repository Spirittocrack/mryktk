# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""行情数据校验与清洗（tech-spec §3.3）。

校验缺失/过期/价格异常 -> 打 stale/invalid 标记；依赖该行情的新订单一律拒绝（联动风控）。
"""

from __future__ import annotations

from datetime import datetime

from common.models import Quote


def is_stale(quote: Quote, now: datetime, threshold_sec: int) -> bool:
    """行情是否过期（超过阈值秒数未更新）。"""
    if quote.stale:
        return True
    age = (now - quote.ts).total_seconds()
    return age > threshold_sec


def is_price_abnormal(quote: Quote) -> bool:
    """价格异常：零值/负值/越涨跌停界（若提供）。"""
    if quote.price <= 0:
        return True
    if quote.limit_up is not None and quote.price > quote.limit_up:
        return True
    if quote.limit_down is not None and quote.price < quote.limit_down:
        return True
    return False


def validate_quote(quote: Quote, now: datetime, threshold_sec: int) -> Quote:
    """返回带 stale 标记的行情副本；异常价格也标 stale（拒绝依赖）。"""
    stale = is_stale(quote, now, threshold_sec) or is_price_abnormal(quote)
    if stale == quote.stale:
        return quote
    return quote.model_copy(update={"stale": stale})
