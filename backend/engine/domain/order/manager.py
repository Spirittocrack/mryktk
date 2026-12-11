# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""订单管理（幂等为核心）——tech-spec §3.8，采纳 AgentKnow 幂等规范。

- 下单：先持久化 client_order_id（禁止内存 UUID 直用，doc_2-1/doc_2672），冻结资金后发送
- 超时不盲目重试：先 query_order 查状态再决策
- 重复回报不重复记账：save_trade 命中去重键返回 False，不再动账本
- 重启不重复下单：lifecycle 恢复未完成订单并对账后才放行（TradingGate）
- 部分成交：按实际成交增量更新账本
"""

from __future__ import annotations

from contextlib import nullcontext
from decimal import Decimal

from common.enums import OrderSide, OrderStatus
from common.errors import GatewayError
from common.models import Fill, OrderRequest, RiskDecision, Security
from engine.dal.repositories import OrderRepository
from engine.domain.ledger.book import Ledger
from pkg import astock_rules
from pkg.logging import get_logger

log = get_logger(__name__)


class OrderManager:
    """订单生命周期编排。依赖注入 repo / ledger / broker（便于 mock 测试）。"""

    def __init__(
        self,
        account_id: str,
        order_repo: OrderRepository,
        ledger: Ledger,
        broker,
        transaction_manager=None,
    ) -> None:
        self.account_id = account_id
        self._repo = order_repo
        self._ledger = ledger
        self._broker = broker
        self._transaction_manager = transaction_manager

    def _new_client_order_id(self, trace_id: str) -> str:
        """基于持久化序列生成 client_order_id（不依赖内存 UUID / 时间戳随机）。"""
        return self._repo.reserve_client_order_id(self.account_id, trace_id)

    def place(
        self,
        decision: RiskDecision,
        symbol: str,
        side: OrderSide,
        price: Decimal,
        security: Security,
        prev_close: Decimal,
        as_of,
    ) -> str | None:
        """按风控放行结果下单。返回 client_order_id；被拒返回 None。

        流程：规范化 -> 生成并持久化 client_order_id -> (买入)冻结资金 -> 发送 -> 记录回执。
        """
        if not decision.approved or decision.adjusted_qty <= 0:
            return None

        # 同一标的同方向已有未完成委托时不再重复报单。该检查也覆盖从数据库
        # 恢复的订单，避免涨跌停或流动性不足时每轮策略持续堆积委托。
        if any(
            order["symbol"] == symbol and OrderSide(order["side"]) == side
            for order in self._repo.list_open_orders(self.account_id)
        ):
            return None

        # 交易制度与市场规则再次前置校验（单一权威）。
        astock_rules.check_trading_cycle(security, self._ledger.trading_cycle)
        astock_rules.check_tradable(security)
        norm_price, norm_qty = astock_rules.normalize_order(security, price, decision.adjusted_qty)
        astock_rules.check_price_within_limit(security, norm_price, prev_close, side)

        # 最后一次防御检查发生在持久化委托前，现金不足属于正常跳过。
        if side == OrderSide.BUY and (
            self._ledger.buy_cost(norm_price, norm_qty, as_of) > self._ledger.available_cash()
        ):
            return None

        client_order_id = self._new_client_order_id(decision.trace_id)
        req = OrderRequest(
            account_id=self.account_id,
            client_order_id=client_order_id,
            trace_id=decision.trace_id,
            symbol=symbol,
            side=side,
            price=norm_price,
            qty=norm_qty,
        )
        # 1) 先持久化 client_order_id（CREATED），再发送
        self._repo.save_order(req, OrderStatus.CREATED.value)

        frozen = Decimal("0")
        frozen_committed = False
        try:
            # 2) 买入冻结资金（含预估费用）；卖出冻结持仓由 ledger 侧在成交时校验可卖
            if side == OrderSide.BUY:
                freeze_transaction = (
                    self._transaction_manager.transaction()
                    if self._transaction_manager is not None
                    else nullcontext()
                )
                with freeze_transaction:
                    frozen = self._ledger.freeze_for_buy(symbol, norm_price, norm_qty, as_of)
                    self._repo.set_reserved_cash(client_order_id, frozen)
                frozen_committed = True
            # 3) 先记录“待发送/发送中”，再调用网关。模拟盘可按持久化意图和
            # 确定性 broker_order_id 在重启后恢复，避免发送边界丢单。
            self._repo.update_order_status(client_order_id, OrderStatus.SUBMITTED.value)
            ack = self._broker.place_order(req)
            self._repo.update_order_status(client_order_id, ack.status.value, ack.broker_order_id)
            log.info(
                "order placed client_order_id=%s broker_order_id=%s symbol=%s side=%s qty=%d",
                client_order_id,
                ack.broker_order_id,
                symbol,
                side.value,
                norm_qty,
            )
            return client_order_id
        except Exception as exc:  # 进程边界兜底：发送失败解冻并置拒
            if side == OrderSide.BUY and frozen > 0 and frozen_committed:
                self._ledger.unfreeze(frozen)
                self._repo.set_reserved_cash(client_order_id, Decimal("0"))
            self._repo.update_order_status(client_order_id, OrderStatus.REJECTED.value)
            log.warning("order place failed client_order_id=%s err=%s", client_order_id, exc)
            raise GatewayError(f"下单失败：{exc}") from exc

    def on_fill(self, fill: Fill) -> bool:
        """处理成交回报。重复回报去重（唯一键），非重复才增量记账。

        返回 True 表示本次为新成交并已记账；False 表示重复回报被去重。
        """
        transaction = (
            self._transaction_manager.transaction()
            if self._transaction_manager is not None
            else nullcontext()
        )
        with transaction:
            # 去重、委托累计、账户、持仓与资金流水必须一起提交。数据库模式下
            # 任一步失败都会整体回滚，重启后可安全重放同一成交回报。
            if not self._repo.save_trade(fill):
                log.info("duplicate fill ignored broker_trade_id=%s", fill.broker_trade_id)
                return False

            if fill.side == OrderSide.BUY:
                self._ledger.apply_buy_fill(fill)
                order = self._repo.get_order(fill.client_order_id)
                if order is not None and order["status"] == OrderStatus.FILLED.value:
                    leftover = Decimal(order.get("reserved_cash", 0))
                    if leftover > 0:
                        self._ledger.unfreeze(leftover)
                        self._repo.set_reserved_cash(fill.client_order_id, Decimal("0"))
            else:
                self._ledger.apply_sell_fill(fill)
        return True

    def resolve_timeout(self, client_order_id: str) -> OrderStatus:
        """下单超时：先查状态再决策，禁止盲目重发。"""
        view = self._broker.query_order(client_order_id)
        self._repo.update_order_status(client_order_id, view.status.value, view.broker_order_id)
        log.info(
            "timeout resolved by query client_order_id=%s status=%s",
            client_order_id,
            view.status.value,
        )
        return view.status

    def cancel(self, client_order_id: str) -> bool:
        """撤单：撤可撤未成交单（紧急停止时使用）。"""
        o = self._repo.get_order(client_order_id)
        if o is None or o.get("broker_order_id") is None:
            return False
        ack = self._broker.cancel_order(o["broker_order_id"])
        if ack.accepted:
            self._repo.update_order_status(client_order_id, OrderStatus.CANCELLED.value)
            # 精确释放该委托尚未消耗的冻结本金与预估费用。
            if o["side"] == OrderSide.BUY:
                reserved = Decimal(o.get("reserved_cash", 0))
                if reserved > 0:
                    self._ledger.unfreeze(reserved)
                    self._repo.set_reserved_cash(client_order_id, Decimal("0"))
        return ack.accepted
