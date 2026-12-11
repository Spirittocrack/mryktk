# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""重启恢复测试：下单闸门 RECOVERING -> 恢复未完成订单+对账 -> TRADING_ENABLED（防重复下单）。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from common.enums import OrderSide, OrderStatus, TradingGate
from common.models import OrderRequest, OrderStatusView
from engine.dal.memory import InMemoryLedgerRepository, InMemoryOrderRepository
from engine.domain.ledger.book import Ledger
from engine.gateway.sim import SimBrokerAdapter
from engine.orchestration.lifecycle import Lifecycle


class _FakeBroker:
    """查询返回已 FILLED 的假网关（模拟重启前订单其实已成交）。"""

    def query_order(self, client_order_id: str) -> OrderStatusView:
        return OrderStatusView(
            client_order_id=client_order_id,
            broker_order_id="BO-1",
            status=OrderStatus.FILLED,
            filled_qty=1000,
        )


def test_gate_starts_recovering():
    repo = InMemoryOrderRepository()
    lc = Lifecycle("acc", repo, _FakeBroker())
    assert lc.gate == TradingGate.RECOVERING
    assert lc.can_trade() is False  # 未恢复不放行


def test_recover_syncs_open_orders_then_enable():
    repo = InMemoryOrderRepository()
    # 重启前留下一个 SUBMITTED 未完成订单
    req = OrderRequest(
        account_id="acc",
        client_order_id="CO-1",
        trace_id="t1",
        symbol="600000.SH",
        side=OrderSide.BUY,
        price=Decimal("10.00"),
        qty=1000,
    )
    repo.save_order(req, OrderStatus.SUBMITTED.value)
    assert len(repo.list_open_orders("acc")) == 1

    lc = Lifecycle("acc", repo, _FakeBroker())
    recovered = lc.recover()
    assert len(recovered) == 1
    # 对账后该订单被查明为 FILLED（终态），不再是 open —— 避免重启重复下单
    assert len(repo.list_open_orders("acc")) == 0

    lc.enable_trading()
    assert lc.gate == TradingGate.TRADING_ENABLED
    assert lc.can_trade() is True


def test_sim_broker_restores_open_order_from_repository():
    repo = InMemoryOrderRepository()
    req = OrderRequest(
        account_id="acc",
        client_order_id="CO-acc-000000000001",
        trace_id="t1",
        symbol="600000.SH",
        side=OrderSide.BUY,
        price=Decimal("10.00"),
        qty=1000,
    )
    repo.save_order(req, OrderStatus.ACKED.value)
    repo.update_order_status(req.client_order_id, OrderStatus.ACKED.value, "BO-old")

    restarted_broker = SimBrokerAdapter("acc", repo)
    recovered = Lifecycle("acc", repo, restarted_broker).recover()

    assert recovered[0].broker_order_id == "BO-old"
    assert recovered[0].status == OrderStatus.ACKED


def test_submitted_order_without_broker_id_is_recovered_after_restart():
    repo = InMemoryOrderRepository()
    req = OrderRequest(
        account_id="acc",
        client_order_id="CO-acc-000000000002",
        trace_id="t2",
        symbol="600000.SH",
        side=OrderSide.BUY,
        price=Decimal("10.00"),
        qty=1000,
    )
    repo.save_order(req, OrderStatus.SUBMITTED.value)

    restarted_broker = SimBrokerAdapter("acc", repo)
    recovered = Lifecycle("acc", repo, restarted_broker).recover()

    assert len(recovered) == 1
    assert recovered[0].broker_order_id == f"BO-{req.client_order_id}"
    assert recovered[0].status == OrderStatus.SUBMITTED
    assert repo.get_order(req.client_order_id)["broker_order_id"] == recovered[0].broker_order_id


def test_unsent_created_buy_is_rejected_and_unfrozen_after_restart():
    repo = InMemoryOrderRepository()
    ledger = Ledger("acc", InMemoryLedgerRepository())
    ledger.init_account(Decimal("100000"))
    req = OrderRequest(
        account_id="acc",
        client_order_id="CO-acc-000000000001",
        trace_id="t1",
        symbol="600000.SH",
        side=OrderSide.BUY,
        price=Decimal("10.00"),
        qty=1000,
    )
    repo.save_order(req, OrderStatus.CREATED.value)
    reserved = ledger.freeze_for_buy(req.symbol, req.price, req.qty, date(2026, 1, 5))
    repo.set_reserved_cash(req.client_order_id, reserved)

    Lifecycle("acc", repo, SimBrokerAdapter("acc", repo), ledger).recover()

    assert repo.get_order(req.client_order_id)["status"] == OrderStatus.REJECTED.value
    assert repo.get_order(req.client_order_id)["reserved_cash"] == Decimal("0")
    assert ledger.state().available_cash == Decimal("100000.0000")
    assert ledger.state().frozen_cash == Decimal("0.0000")
