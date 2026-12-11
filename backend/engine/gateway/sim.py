# free signals: https://194-242-56-10.sslip.io/m/gh
"""模拟撮合适配器 SimBrokerAdapter（MVP）——tech-spec §3.9。

- 遵守 A 股约束（涨跌停/停牌前置校验、申报单位）
- 基于真实行情"可交易价格口径"撮合：涨停买不进、跌停卖不出；
  非同根 K 线收盘价无延迟全额成交（用当前可交易价，可配置成交比例模拟部分成交）
- 支持部分成交：一笔委托对应多笔成交
- broker_order_id / broker_trade_id 确定性生成（便于去重与重放）

注意：Sim 不引入随机数（脚本/回测可重放）；部分成交通过 fill_ratio 显式控制。
"""

from __future__ import annotations

from decimal import Decimal

from common.enums import CashFlowType, OrderSide, OrderStatus
from common.errors import GatewayError
from common.models import (
    AccountState,
    CancelAck,
    Fill,
    OrderAck,
    OrderRequest,
    OrderStatusView,
    Position,
    Quote,
    Security,
    SettlementData,
)
from pkg import astock_rules
from pkg.money import align_lot, money


class SimBrokerAdapter:
    """内存模拟撮合。行情/证券信息由外部注入（引擎按当前 tick 提供）。"""

    def __init__(self, account_id: str, order_repo=None, ledger=None) -> None:
        self.account_id = account_id
        self._orders: dict[str, dict] = {}
        self._order_repo = order_repo
        self._ledger = ledger
        # 当前可用于撮合的行情与证券静态信息
        self._quotes: dict[str, Quote] = {}
        self._securities: dict[str, Security] = {}
        self._prev_close: dict[str, Decimal] = {}

    # ---------- 行情注入 ----------

    def set_market(
        self,
        quotes: dict[str, Quote],
        securities: dict[str, Security],
        prev_close: dict[str, Decimal],
    ) -> None:
        self._quotes = quotes
        self._securities = securities
        self._prev_close = prev_close
        for order in self._orders.values():
            if order["symbol"] in prev_close:
                order["prev_close"] = prev_close[order["symbol"]]

    def _broker_order_id(self, client_order_id: str) -> str:
        """模拟盘订单号直接派生自已持久化的 client_order_id，重启后保持稳定。"""
        return f"BO-{client_order_id}"

    def restore_open_orders(self) -> int:
        """从业务库重建模拟撮合中的未完成委托。"""
        if self._order_repo is None:
            return 0
        restored = 0
        for order in self._order_repo.list_open_orders(self.account_id):
            self.restore_order(order)
            restored += 1
        return restored

    def restore_order(self, order: dict) -> str:
        """幂等恢复单笔订单，并返回可用于查询/撮合的 broker_order_id。"""
        client_order_id = order["client_order_id"]
        existing_broker_id = next(
            (
                broker_order_id
                for broker_order_id, current in self._orders.items()
                if current["client_order_id"] == client_order_id
            ),
            None,
        )
        if existing_broker_id is not None:
            return existing_broker_id
        broker_order_id = order.get("broker_order_id") or f"BO-{client_order_id}"
        self._orders[broker_order_id] = {
            "req": None,
            "client_order_id": client_order_id,
            "symbol": order["symbol"],
            "side": OrderSide(order["side"]),
            "price": Decimal(order["price"]),
            "qty": order["qty"],
            "filled": order.get("filled_qty", 0),
            "status": OrderStatus(order["status"]),
            "prev_close": Decimal(order["price"]),
        }
        if order.get("broker_order_id") is None and self._order_repo is not None:
            self._order_repo.update_order_status(client_order_id, order["status"], broker_order_id)
        return broker_order_id

    # ---------- 下单撮合 ----------

    def place_order(self, req: OrderRequest, fill_ratio: Decimal = Decimal("1")) -> OrderAck:
        """提交并即时按可交易价格口径撮合。

        fill_ratio: 本次成交比例（<1 模拟部分成交，剩余留在委托中，可再次 match）。
        """
        sec = self._securities.get(req.symbol)
        quote = self._quotes.get(req.symbol)
        if sec is None or quote is None:
            raise GatewayError(f"{req.symbol} 无行情/证券信息，无法撮合")

        prev_close = self._prev_close.get(req.symbol, quote.prev_close or quote.price)

        # A 股约束前置校验（单一权威实现）
        astock_rules.check_tradable(sec)
        astock_rules.check_price_within_limit(sec, req.price, prev_close, req.side)

        broker_order_id = self._broker_order_id(req.client_order_id)
        self._orders[broker_order_id] = {
            "req": req,
            "client_order_id": req.client_order_id,
            "symbol": req.symbol,
            "side": req.side,
            "price": req.price,
            "qty": req.qty,
            "filled": 0,
            "status": OrderStatus.ACKED,
            "prev_close": prev_close,
        }
        return OrderAck(
            client_order_id=req.client_order_id,
            broker_order_id=broker_order_id,
            status=OrderStatus.ACKED,
        )

    def match(self, broker_order_id: str, fill_ratio: Decimal = Decimal("1")) -> Fill | None:
        """对已 ACK 委托按可交易价格口径撮合一次，返回本次成交（无成交返回 None）。"""
        o = self._orders.get(broker_order_id)
        if o is None or o["status"] in (
            OrderStatus.FILLED,
            OrderStatus.CANCELLED,
            OrderStatus.REJECTED,
        ):
            return None

        sec = self._securities[o["symbol"]]
        quote = self._quotes[o["symbol"]]
        prev_close = o["prev_close"]

        # 可交易价格口径：涨停买不进、跌停卖不出
        if o["side"] == OrderSide.BUY and astock_rules.is_at_limit_up(sec, quote.price, prev_close):
            return None
        if o["side"] == OrderSide.SELL and astock_rules.is_at_limit_down(
            sec, quote.price, prev_close
        ):
            return None

        remaining = o["qty"] - o["filled"]
        if remaining <= 0:
            return None

        # 本次成交数量（按 fill_ratio 收敛到手，至少 1 手若可成交）
        want = int((Decimal(remaining) * fill_ratio).to_integral_value())
        fill_qty = align_lot(max(want, sec.lot_size), sec.lot_size)
        fill_qty = min(fill_qty, remaining)
        if fill_qty <= 0:
            return None

        # 成交价：用当前可交易价（不使用无延迟收盘价假设）
        exec_price = quote.price
        o["filled"] += fill_qty
        o["status"] = (
            OrderStatus.FILLED if o["filled"] >= o["qty"] else OrderStatus.PARTIALLY_FILLED
        )

        return Fill(
            account_id=self.account_id,
            broker_order_id=broker_order_id,
            client_order_id=o["client_order_id"],
            broker_trade_id=f"BT-{broker_order_id}-{o['filled']}",
            trade_date=quote.ts.date(),
            symbol=o["symbol"],
            side=o["side"],
            price=money(exec_price),
            qty=fill_qty,
            fee=Decimal("0"),  # 费用由 ledger 按 fee_schedule 计算，撮合层不计
            ts=quote.ts,
        )

    def cancel_order(self, broker_order_id: str) -> CancelAck:
        o = self._orders.get(broker_order_id)
        if o is None:
            return CancelAck(broker_order_id=broker_order_id, accepted=False, message="未知委托")
        if o["status"] in (OrderStatus.FILLED, OrderStatus.CANCELLED, OrderStatus.REJECTED):
            return CancelAck(broker_order_id=broker_order_id, accepted=False, message="委托已终态")
        o["status"] = OrderStatus.CANCELLED
        return CancelAck(broker_order_id=broker_order_id, accepted=True)

    def query_order(self, client_order_id: str) -> OrderStatusView:
        for boid, o in self._orders.items():
            if o["client_order_id"] == client_order_id:
                return OrderStatusView(
                    client_order_id=client_order_id,
                    broker_order_id=boid,
                    status=o["status"],
                    filled_qty=o["filled"],
                    avg_price=money(o["price"]),
                )
        if self._order_repo is not None:
            order = self._order_repo.get_order(client_order_id)
            if order is not None:
                broker_order_id = self.restore_order(order)
                restored = self._orders[broker_order_id]
                return OrderStatusView(
                    client_order_id=client_order_id,
                    broker_order_id=broker_order_id,
                    status=restored["status"],
                    filled_qty=restored["filled"],
                    avg_price=money(restored["price"]),
                )
        return OrderStatusView(
            client_order_id=client_order_id, broker_order_id=None, status=OrderStatus.CREATED
        )

    def _persisted_fills(self) -> list[Fill]:
        return self._order_repo.list_trades(self.account_id) if self._order_repo is not None else []

    def query_positions(self) -> list[Position]:
        """按成交记录独立重建模拟券商持仓，不复用账本持仓结果。"""
        quantities: dict[str, int] = {}
        latest_prices: dict[str, Decimal] = {}
        for fill in self._persisted_fills():
            direction = fill.qty if fill.side == OrderSide.BUY else -fill.qty
            quantities[fill.symbol] = quantities.get(fill.symbol, 0) + direction
            latest_prices[fill.symbol] = fill.price
        return [
            Position(
                symbol=symbol,
                total_qty=qty,
                sellable_qty=max(0, qty),
                market_price=latest_prices.get(symbol, Decimal("0")),
            )
            for symbol, qty in sorted(quantities.items())
            if qty != 0
        ]

    def query_account(self) -> AccountState:
        """按初始本金与成交记录独立重建模拟券商资金。"""
        if self._ledger is None:
            raise GatewayError("模拟网关未绑定账本，无法查询账户")
        local = self._ledger.state()
        cash = local.initial_cash
        for flow in self._ledger.cash_flows():
            if flow.type in (CashFlowType.SELL, CashFlowType.DIV, CashFlowType.DEPOSIT):
                cash += flow.amount
            elif flow.type in (CashFlowType.BUY, CashFlowType.FEE, CashFlowType.WITHDRAW):
                cash -= flow.amount
            else:
                cash += flow.amount
        return local.model_copy(
            update={"available_cash": money(cash), "frozen_cash": Decimal("0.0000")}
        )

    def stream_trades(self, callback) -> None:
        """即时模拟撮合无需额外订阅；保留协议兼容入口。"""

    def query_settlement(self, trade_date) -> SettlementData:
        """返回按成交记录重建的模拟交割快照，独立校验本地账本。"""
        account = self.query_account()
        fills = [fill for fill in self._persisted_fills() if fill.trade_date == trade_date]
        return SettlementData(
            account_id=self.account_id,
            trade_date=trade_date,
            cash_balance=account.available_cash + account.frozen_cash,
            positions=self.query_positions(),
            fills=fills,
        )
