"""订单展示状态归一化。

订单状态以成交数量和券商受理信息为事实来源，兼容历史版本遗留的状态未更新记录。
"""

from __future__ import annotations

from common.enums import TERMINAL_ORDER_STATUS, OrderStatus

_ACTIVE_STATUSES = {
    OrderStatus.CREATED,
    OrderStatus.SUBMITTED,
    OrderStatus.ACKED,
    OrderStatus.PARTIALLY_FILLED,
}


def reconcile_order_status(
    status: str,
    qty: int,
    filled_qty: int,
    broker_order_id: str | None = None,
) -> str:
    """根据成交事实修正非终态订单状态，终态业务结果保持不变。"""
    try:
        current = OrderStatus(status)
    except ValueError:
        return status

    if current in TERMINAL_ORDER_STATUS:
        return current.value
    if qty > 0 and filled_qty >= qty:
        return OrderStatus.FILLED.value
    if filled_qty > 0 and current in _ACTIVE_STATUSES:
        return OrderStatus.PARTIALLY_FILLED.value
    if current == OrderStatus.CREATED and broker_order_id:
        return OrderStatus.ACKED.value
    return current.value
