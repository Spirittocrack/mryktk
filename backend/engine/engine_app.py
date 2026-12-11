"""交易引擎编排：串联信号->AI->意图->风控->委托->成交->账本的单一权威链路。

回测（backtest）复用本编排，保证"回测撮合口径 = 模拟盘口径"，避免双份逻辑漂移。
每条链路带 trace_id，事件发布到 EventBus 供审计时间线串联。
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from common.enums import EventType, OrderSide
from common.models import (
    AccountSnapshot,
    AISuggestion,
    Quote,
    Security,
    Signal,
    TradeIntent,
)
from engine.dal.repositories import AuditRepository, OrderRepository
from engine.domain.intent.builder import IntentBuilder
from engine.domain.ledger.book import Ledger
from engine.domain.order.manager import OrderManager
from engine.domain.risk.engine import RiskEngine
from engine.orchestration.event_bus import Event, EventBus
from pkg.astock_rules import normalize_order, order_spec
from pkg.logging import get_logger
from pkg.money import money

log = get_logger(__name__)


class TradingEngine:
    """把领域服务编排成一条可审计的交易链路。"""

    def __init__(
        self,
        account_id: str,
        ledger: Ledger,
        risk: RiskEngine,
        order_mgr: OrderManager,
        order_repo: OrderRepository,
        intent_builder: IntentBuilder,
        event_bus: EventBus | None = None,
        audit_repo: AuditRepository | None = None,
    ) -> None:
        self.account_id = account_id
        self._ledger = ledger
        self._risk = risk
        self._order_mgr = order_mgr
        self._order_repo = order_repo
        self._intent = intent_builder
        self._bus = event_bus or EventBus()
        self._audit = audit_repo

    @property
    def bus(self) -> EventBus:
        return self._bus

    def can_buy(self, security: Security, quote: Quote, as_of: date) -> bool:
        """策略前置闸门：至少可支付该证券一手本金及手续费。"""
        if security.trading_cycle != self._ledger.trading_cycle:
            return False
        if quote.stale or not quote.price.is_finite() or quote.price <= 0:
            return False
        lot = order_spec(security)[1]
        price, qty = normalize_order(security, quote.price, lot)
        return self._ledger.affordable_buy_qty(price, qty, lot, as_of) > 0

    def build_snapshot(self) -> AccountSnapshot:
        """基于账本构建风控快照（含在途冻结的可用现金）。"""
        state = self._ledger.state()
        positions = self._ledger.positions()
        by_symbol: dict[str, Decimal] = {}
        by_industry: dict[str, Decimal] = {}
        for p in positions:
            by_symbol[p.symbol] = money(by_symbol.get(p.symbol, Decimal("0")) + p.market_value)
        net = self._ledger.net_asset()
        return AccountSnapshot(
            account_id=self.account_id,
            net_asset=net,
            available_cash=state.available_cash,
            frozen_cash=state.frozen_cash,
            total_position_value=self._ledger.total_position_value(),
            positions_value_by_symbol=by_symbol,
            positions_value_by_industry=by_industry,
        )

    def process_signal(
        self,
        signal: Signal,
        security: Security,
        quote: Quote,
        prev_close: Decimal,
        as_of: date,
        ai: AISuggestion | None = None,
        market_stale: bool = False,
        gateway_healthy: bool = True,
        daily_pnl_ratio: Decimal = Decimal("0"),
        drawdown_ratio: Decimal = Decimal("0"),
    ) -> str | None:
        """处理一条信号，返回下单的 client_order_id（被拒/无操作返回 None）。"""
        # 每条信号重读现金：前一笔冻结/成交可能已耗尽本轮初始额度。
        # 放在意图、风控、订单与审计前，现金不足不会反复触发买入链路。
        if signal.side == OrderSide.BUY and not self.can_buy(security, quote, as_of):
            return None
        if self._audit is not None:
            self._audit.save_decision(signal, self.account_id, ai)
        self._bus.publish(Event(EventType.SIGNAL_GENERATED, signal.trace_id, signal))

        # 卖出：目标数量收敛为当前可卖持仓
        if signal.side == OrderSide.SELL:
            pos = self._ledger.position(signal.symbol)
            if pos.sellable_qty <= 0:
                return None
            intent = TradeIntent(
                trace_id=signal.trace_id,
                symbol=signal.symbol,
                side=OrderSide.SELL,
                target_qty=pos.sellable_qty,
                ref_price=quote.price,
                signal_id=signal.trace_id,
                ts=signal.ts,
            )
        else:
            lot = order_spec(security)[1]
            price, _ = normalize_order(security, quote.price, lot)
            intent = self._intent.build(
                signal,
                price,
                lot,
                ai,
                portfolio_value=self._ledger.net_asset(),
            )
            if intent is None:
                return None
            qty = self._ledger.affordable_buy_qty(price, intent.target_qty, lot, as_of)
            if qty <= 0:
                return None
            intent = intent.model_copy(update={"target_qty": qty})

        if self._audit is not None:
            self._audit.save_intent(intent, self.account_id)
        self._bus.publish(Event(EventType.INTENT_BUILT, signal.trace_id, intent))

        # 风控快照带入当日盈亏/回撤
        snapshot = self.build_snapshot().model_copy(
            update={"daily_pnl_ratio": daily_pnl_ratio, "drawdown_ratio": drawdown_ratio}
        )
        decision = self._risk.evaluate(
            intent, snapshot, security, market_stale=market_stale, gateway_healthy=gateway_healthy
        )
        if self._audit is not None:
            self._audit.save_risk_record(decision, self.account_id)
        self._bus.publish(Event(EventType.RISK_DECIDED, signal.trace_id, decision))

        if not decision.approved or decision.adjusted_qty <= 0:
            log.info(
                "intent rejected by risk trace_id=%s reason=%s",
                signal.trace_id,
                decision.reject_reason,
            )
            return None

        client_order_id = self._order_mgr.place(
            decision, intent.symbol, intent.side, quote.price, security, prev_close, as_of
        )
        if client_order_id:
            self._bus.publish(Event(EventType.ORDER_SUBMITTED, signal.trace_id, client_order_id))
        return client_order_id

    def on_fill(self, fill) -> bool:
        """接收成交回报，去重后记账并发布事件。"""
        applied = self._order_mgr.on_fill(fill)
        if applied:
            self._bus.publish(Event(EventType.TRADE_FILLED, fill.client_order_id, fill))
            self._bus.publish(Event(EventType.LEDGER_UPDATED, fill.client_order_id, fill))
        return applied
