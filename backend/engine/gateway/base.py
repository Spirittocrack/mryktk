"""券商适配器抽象接口（tech-spec §5.3）——实盘预留的核心抽象。

BrokerAdapter 为 Protocol；SimBrokerAdapter 全实现，QmtBrokerAdapter 仅签名占位。
模拟/实盘账户与订单通道物理隔离；同一账户仅一个有效下单实例。
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Protocol, runtime_checkable

from common.models import (
    AccountState,
    CancelAck,
    Fill,
    OrderAck,
    OrderRequest,
    OrderStatusView,
    Position,
    SettlementData,
)


@runtime_checkable
class BrokerAdapter(Protocol):
    """统一交易执行接口。req.client_order_id 已先持久化。"""

    def place_order(self, req: OrderRequest) -> OrderAck: ...

    def cancel_order(self, broker_order_id: str) -> CancelAck: ...

    def query_order(self, client_order_id: str) -> OrderStatusView:
        """下单超时后先查询状态再决策（禁止盲目重试）。"""
        ...

    def query_positions(self) -> list[Position]: ...

    def query_account(self) -> AccountState: ...

    def stream_trades(self, callback: Callable[[Fill], None]) -> None:
        """注册成交回报回调（去重键 broker_trade_id）。"""
        ...

    def query_settlement(self, trade_date: date) -> SettlementData:
        """日终交割数据（对账用）。"""
        ...
