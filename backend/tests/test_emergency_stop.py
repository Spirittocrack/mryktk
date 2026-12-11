# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""紧急停止测试：停新单 + 撤可撤单 + 继续收报，不杀进程、不清仓。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from common.enums import ControlCommand, OrderSide
from common.models import Fill, RiskDecision
from engine.dal.memory import (
    InMemoryLedgerRepository,
    InMemoryOrderRepository,
    InMemoryRuntimeStateRepository,
)
from engine.domain.ledger.book import Ledger
from engine.domain.order.manager import OrderManager
from engine.gateway.sim import SimBrokerAdapter
from engine.orchestration.control import ControlHandler
from tests.conftest import BASE_TS, fee_rules, make_quote, make_security


def _setup(runtime_repo=None):
    order_repo = InMemoryOrderRepository()
    ledger = Ledger("acc", InMemoryLedgerRepository(), fee_rules=fee_rules())
    ledger.init_account(Decimal("100000"))
    broker = SimBrokerAdapter("acc")
    sec = make_security()
    quote = make_quote(price="10.00", prev_close="10.00")
    broker.set_market({sec.symbol: quote}, {sec.symbol: sec}, {sec.symbol: Decimal("10.00")})
    mgr = OrderManager("acc", order_repo, ledger, broker)
    runtime_repo = runtime_repo or InMemoryRuntimeStateRepository()
    ctrl = ControlHandler("acc", runtime_repo, order_repo, mgr)
    return order_repo, ledger, broker, mgr, ctrl, sec, quote


def test_emergency_stop_halts_new_and_cancels():
    order_repo, ledger, broker, mgr, ctrl, sec, quote = _setup()
    # 挂一个未成交买单
    coid = mgr.place(
        RiskDecision(trace_id="t1", approved=True, adjusted_qty=1000),
        sec.symbol, OrderSide.BUY, quote.price, sec, Decimal("10.00"), date(2026, 1, 5),
    )
    assert len(order_repo.list_open_orders("acc")) == 1

    result = ctrl.emergency_stop()
    assert ctrl.new_orders_allowed is False       # 停新单
    assert coid in result["cancelled_orders"]      # 撤可撤单
    assert len(order_repo.list_open_orders("acc")) == 0


def test_emergency_stop_still_accepts_fills():
    """紧急停止后仍能接收成交回报（继续收报）。"""
    order_repo, ledger, broker, mgr, ctrl, sec, quote = _setup()
    coid = mgr.place(
        RiskDecision(trace_id="t1", approved=True, adjusted_qty=1000),
        sec.symbol, OrderSide.BUY, quote.price, sec, Decimal("10.00"), date(2026, 1, 5),
    )
    o = order_repo.get_order(coid)
    ctrl.emergency_stop()
    # 即便已停，成交回报仍应被处理（不杀进程、继续收报）
    fill = Fill(
        account_id="acc", broker_order_id=o["broker_order_id"], client_order_id=coid,
        broker_trade_id="BT-late", trade_date=date(2026, 1, 5), symbol=sec.symbol,
        side=OrderSide.BUY, price=Decimal("10.00"), qty=1000, fee=Decimal("0"), ts=BASE_TS,
    )
    assert mgr.on_fill(fill) is True


def test_pause_resume():
    _, _, _, _, ctrl, _, _ = _setup()
    ctrl.pause()
    assert ctrl.new_orders_allowed is False
    ctrl.resume()
    assert ctrl.new_orders_allowed is True


def test_control_state_survives_handler_restart():
    order_repo = InMemoryOrderRepository()
    runtime_repo = InMemoryRuntimeStateRepository()
    ledger = Ledger("acc", InMemoryLedgerRepository(), fee_rules=fee_rules())
    ledger.init_account(Decimal("100000"))
    manager = OrderManager("acc", order_repo, ledger, SimBrokerAdapter("acc"))

    ControlHandler("acc", runtime_repo, order_repo, manager).pause()

    restarted = ControlHandler("acc", runtime_repo, order_repo, manager)
    assert restarted.new_orders_allowed is False


def test_api_submitted_emergency_stop_is_consumed_after_restart():
    runtime_repo = InMemoryRuntimeStateRepository()
    order_repo, _ledger, _broker, mgr, _ctrl, _sec, _quote = _setup(runtime_repo)
    api_control = ControlHandler("acc", runtime_repo)
    result = api_control.submit(ControlCommand.EMERGENCY_STOP)

    assert result["accepted"] is True
    assert api_control.new_orders_allowed is False

    restarted_engine_control = ControlHandler("acc", runtime_repo, order_repo, mgr)
    assert restarted_engine_control.consume_pending() == 1
    assert runtime_repo.list_pending_controls("acc") == []
