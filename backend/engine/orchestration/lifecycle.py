"""启动生命周期编排（tech-spec §3.8 / §7）。

盘前恢复 -> 对账 -> 放行下单 的启动闸门：
engine 启动进入 RECOVERING，恢复未完成订单并与网关对账后，才切 TRADING_ENABLED。
重启必经此闸门（防重复下单）。
"""

from __future__ import annotations

from decimal import Decimal

from common.enums import OrderStatus, TradingGate
from common.models import OrderStatusView
from engine.dal.repositories import OrderRepository
from pkg.logging import get_logger

log = get_logger(__name__)


class Lifecycle:
    """下单闸门管理。"""

    def __init__(self, account_id: str, order_repo: OrderRepository, broker, ledger=None) -> None:
        self.account_id = account_id
        self._repo = order_repo
        self._broker = broker
        self._ledger = ledger
        self._gate = TradingGate.RECOVERING

    @property
    def gate(self) -> TradingGate:
        return self._gate

    def can_trade(self) -> bool:
        """下单闸门是否已放行。"""
        return self._gate == TradingGate.TRADING_ENABLED

    def recover(self) -> list[OrderStatusView]:
        """盘前恢复未完成订单：逐个 query_order 与网关对账，更新本地状态。"""
        open_orders = self._repo.list_open_orders(self.account_id)
        recovered: list[OrderStatusView] = []
        for o in open_orders:
            # CREATED 且无 broker_order_id 表示进程在发送前崩溃；不能伪造为已报单。
            if o["status"] == OrderStatus.CREATED.value and not o.get("broker_order_id"):
                reserved = Decimal(o.get("reserved_cash", 0))
                if reserved > 0 and self._ledger is not None:
                    self._ledger.unfreeze(reserved)
                    self._repo.set_reserved_cash(o["client_order_id"], Decimal("0"))
                self._repo.update_order_status(o["client_order_id"], OrderStatus.REJECTED.value)
                log.warning(
                    "rejected unsent order after restart client_order_id=%s",
                    o["client_order_id"],
                )
                continue
            if hasattr(self._broker, "restore_order"):
                self._broker.restore_order(o)
            view = self._broker.query_order(o["client_order_id"])
            self._repo.update_order_status(
                o["client_order_id"], view.status.value, view.broker_order_id
            )
            recovered.append(view)
            log.info(
                "recovered order client_order_id=%s status=%s",
                o["client_order_id"],
                view.status.value,
            )
        return recovered

    def enable_trading(self) -> None:
        """恢复+对账完成后放行下单。"""
        self._gate = TradingGate.TRADING_ENABLED
        log.info("trading gate ENABLED account_id=%s", self.account_id)

    def halt_trading(self) -> None:
        """回到恢复态（如检测到异常需重新对账）。"""
        self._gate = TradingGate.RECOVERING
