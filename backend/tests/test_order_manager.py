# free signals: https://194-242-56-10.sslip.io/m/gh
"""订单管理测试：去重不重复记账、超时先查询、下单先持久化 client_order_id、撤单解冻。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from common.enums import OrderSide, OrderStatus
from common.models import (
    Fill,
    RiskDecision,
)
from engine.dal.memory import InMemoryLedgerRepository, InMemoryOrderRepository
from engine.domain.ledger.book import Ledger
from engine.domain.order.manager import OrderManager
from engine.gateway.sim import SimBrokerAdapter
from tests.conftest import BASE_TS, fee_rules, make_quote, make_security


def _setup():
    order_repo = InMemoryOrderRepository()
    ledger = Ledger("acc", InMemoryLedgerRepository(), fee_rules=fee_rules())
    ledger.init_account(Decimal("100000"))
    broker = SimBrokerAdapter("acc")
    sec = make_security()
    quote = make_quote(price="10.00", prev_close="10.00")
    broker.set_market({sec.symbol: quote}, {sec.symbol: sec}, {sec.symbol: Decimal("10.00")})
    mgr = OrderManager("acc", order_repo, ledger, broker)
    return order_repo, ledger, broker, mgr, sec, quote


def _decision(qty=1000):
    return RiskDecision(trace_id="t1", approved=True, adjusted_qty=qty)


def test_place_persists_client_order_id_first():
    order_repo, ledger, broker, mgr, sec, quote = _setup()
    coid = mgr.place(
        _decision(), sec.symbol, OrderSide.BUY, quote.price, sec, Decimal("10.00"), date(2026, 1, 5)
    )
    assert coid is not None
    o = order_repo.get_order(coid)
    assert o is not None  # 已持久化
    assert o["broker_order_id"] is not None  # 已发送并回填
    # 买入已冻结资金
    assert ledger.state().frozen_cash > Decimal("10000")


def test_open_order_blocks_duplicate_same_symbol_and_side():
    order_repo, _ledger, _broker, mgr, sec, quote = _setup()
    first = mgr.place(
        _decision(),
        sec.symbol,
        OrderSide.BUY,
        quote.price,
        sec,
        Decimal("10.00"),
        date(2026, 1, 5),
    )
    second = mgr.place(
        _decision(),
        sec.symbol,
        OrderSide.BUY,
        quote.price,
        sec,
        Decimal("10.00"),
        date(2026, 1, 5),
    )

    assert first is not None
    assert second is None
    assert len(order_repo.list_open_orders("acc")) == 1


def test_duplicate_fill_not_double_counted():
    order_repo, ledger, broker, mgr, sec, quote = _setup()
    coid = mgr.place(
        _decision(), sec.symbol, OrderSide.BUY, quote.price, sec, Decimal("10.00"), date(2026, 1, 5)
    )
    o = order_repo.get_order(coid)
    fill = Fill(
        account_id="acc",
        broker_order_id=o["broker_order_id"],
        client_order_id=coid,
        broker_trade_id="BT-DUP",
        trade_date=date(2026, 1, 5),
        symbol=sec.symbol,
        side=OrderSide.BUY,
        price=Decimal("10.00"),
        qty=1000,
        fee=Decimal("0"),
        ts=BASE_TS,
    )
    assert mgr.on_fill(fill) is True  # 首次记账
    assert mgr.on_fill(fill) is False  # 重复回报被去重
    assert ledger.position(sec.symbol).total_qty == 1000  # 只记一次


def test_timeout_resolved_by_query_not_retry():
    order_repo, ledger, broker, mgr, sec, quote = _setup()
    coid = mgr.place(
        _decision(), sec.symbol, OrderSide.BUY, quote.price, sec, Decimal("10.00"), date(2026, 1, 5)
    )
    # 超时后先查询状态（Sim 返回 ACKED），不盲目重发
    status = mgr.resolve_timeout(coid)
    assert status in (OrderStatus.ACKED, OrderStatus.PARTIALLY_FILLED, OrderStatus.FILLED)


def test_cancel_unfreezes_buy():
    order_repo, ledger, broker, mgr, sec, quote = _setup()
    coid = mgr.place(
        _decision(), sec.symbol, OrderSide.BUY, quote.price, sec, Decimal("10.00"), date(2026, 1, 5)
    )
    frozen_before = ledger.state().frozen_cash
    assert frozen_before > 0
    assert mgr.cancel(coid) is True
    # 撤单后该委托冻结的本金与预估费用完整释放。
    assert ledger.state().frozen_cash == Decimal("0.0000")
    assert ledger.state().available_cash == Decimal("100000.0000")


def test_insufficient_cash_skips_buy_before_persisting_order():
    """本金够但手续费不够时，正常跳过且不留下 CREATED/REJECTED 委托。"""
    order_repo, ledger, broker, mgr, sec, quote = _setup()
    account = ledger._repo.load_account("acc")
    account["available_cash"] = Decimal("10000.0000")
    ledger._repo.save_account("acc", account)

    coid = mgr.place(
        _decision(),
        sec.symbol,
        OrderSide.BUY,
        quote.price,
        sec,
        Decimal("10.00"),
        date(2026, 1, 5),
    )

    assert coid is None
    assert order_repo.list_open_orders("acc") == []
    assert ledger.state().available_cash == Decimal("10000.0000")
    assert ledger.state().frozen_cash == Decimal("0.0000")
