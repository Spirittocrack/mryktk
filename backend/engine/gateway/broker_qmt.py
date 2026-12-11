# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""券商适配器占位（实盘预留）：QMT/MiniQMT/PTrade。

MVP 阶段全部抛 NotImplementedError；实盘阶段实现，
若券商接口需 Windows，则 gateway 独立部署 Windows 节点，与后端经加密受限连接通信。
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date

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


class QmtBrokerAdapter:
    """券商 QMT 适配器占位。所有方法在 MVP 抛 NotImplementedError。"""

    def __init__(self, account_id: str, **kwargs) -> None:
        self.account_id = account_id

    def _not_impl(self, method: str):
        raise NotImplementedError(
            f"QmtBrokerAdapter.{method} 实盘阶段实现；MVP 仅模拟盘"
        )

    def place_order(self, req: OrderRequest) -> OrderAck:
        self._not_impl("place_order")

    def cancel_order(self, broker_order_id: str) -> CancelAck:
        self._not_impl("cancel_order")

    def query_order(self, client_order_id: str) -> OrderStatusView:
        self._not_impl("query_order")

    def query_positions(self) -> list[Position]:
        self._not_impl("query_positions")

    def query_account(self) -> AccountState:
        self._not_impl("query_account")

    def stream_trades(self, callback: Callable[[Fill], None]) -> None:
        self._not_impl("stream_trades")

    def query_settlement(self, trade_date: date) -> SettlementData:
        self._not_impl("query_settlement")
