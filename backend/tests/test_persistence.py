# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""服务重启持久化测试：重新创建仓储与领域对象后数据保持一致。"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from common.enums import OrderSide, OrderStatus
from common.models import Fill, OrderRequest, Position
from engine.dal.sql import (
    SqlBacktestRepository,
    SqlLedgerRepository,
    SqlOrderRepository,
    SqlRuntimeStateRepository,
    SqlTransactionManager,
)
from engine.dao.models import Base
from engine.domain.ledger.book import Ledger
from engine.domain.order.manager import OrderManager


def _factory(tmp_path):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'persistent.db'}")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False), engine


def test_account_positions_orders_and_runtime_survive_restart(tmp_path):
    sf, engine = _factory(tmp_path)
    account_id = "restart-acc"
    ledger_repo = SqlLedgerRepository(sf)
    order_repo = SqlOrderRepository(sf)
    runtime_repo = SqlRuntimeStateRepository(sf)
    ledger = Ledger(account_id, ledger_repo)
    ledger.init_account(Decimal("100000"))
    account = ledger_repo.load_account(account_id)
    account["available_cash"] = Decimal("12345.6700")
    ledger_repo.save_account(account_id, account)
    ledger_repo.save_position(
        account_id,
        Position(
            symbol="600000.SH",
            total_qty=800,
            sellable_qty=600,
            avg_cost=Decimal("9.1200"),
            market_price=Decimal("9.3400"),
        ),
    )
    client_order_id = order_repo.reserve_client_order_id(account_id, "trace-before-restart")
    order_repo.save_order(
        OrderRequest(
            account_id=account_id,
            client_order_id=client_order_id,
            trace_id="trace-before-restart",
            symbol="600000.SH",
            side=OrderSide.BUY,
            price=Decimal("9.3000"),
            qty=100,
        ),
        OrderStatus.ACKED.value,
    )
    runtime_repo.set_new_orders_allowed(account_id, False)
    runtime_repo.set_last_settled_date(account_id, date(2026, 9, 21))
    runtime_repo.set_last_decision_at(account_id, datetime(2026, 9, 21, 13, 30))
    command_id = runtime_repo.enqueue_control(account_id, "EMERGENCY_STOP", "user")
    SqlBacktestRepository(sf).save_run(
        {
            "strategy_version": "1.1.0",
            "ai_mode": "NO_AI",
            "initial_equity": "100000.0000",
            "final_equity": "101000.0000",
            "metrics": {"return": "0.0100"},
            "equity_curve": ["100000.0000", "101000.0000"],
        }
    )
    engine.dispose()

    restarted_sf, restarted_engine = _factory(tmp_path)
    restarted_ledger = Ledger(account_id, SqlLedgerRepository(restarted_sf))
    restarted_orders = SqlOrderRepository(restarted_sf)
    restarted_runtime = SqlRuntimeStateRepository(restarted_sf)
    restarted_backtests = SqlBacktestRepository(restarted_sf)

    assert restarted_ledger.state().available_cash == Decimal("12345.6700")
    assert restarted_ledger.position("600000.SH").sellable_qty == 600
    assert restarted_orders.get_order(client_order_id)["status"] == OrderStatus.ACKED.value
    assert restarted_runtime.load(account_id) == {
        "new_orders_allowed": False,
        "last_settled_date": date(2026, 9, 21),
        "last_decision_at": datetime(2026, 9, 21, 13, 30),
    }
    assert (
        restarted_orders.reserve_client_order_id(account_id, "trace-after-restart")
        != client_order_id
    )
    assert restarted_runtime.list_pending_controls(account_id) == [
        {"id": command_id, "command": "EMERGENCY_STOP"}
    ]
    assert restarted_backtests.latest_run()["final_equity"] == "101000.0000"
    restarted_engine.dispose()


class _FailOnceReservedCashOrderRepository(SqlOrderRepository):
    def __init__(self, session_factory, transaction_manager):
        super().__init__(session_factory, transaction_manager)
        self.fail_next_reserved_cash_save = True

    def set_reserved_cash(self, client_order_id: str, amount) -> None:
        if self.fail_next_reserved_cash_save:
            self.fail_next_reserved_cash_save = False
            raise RuntimeError("模拟冻结额写入中断")
        super().set_reserved_cash(client_order_id, amount)


def test_buy_freeze_and_reserved_cash_commit_atomically(tmp_path):
    """冻结额保存失败时资金冻结整体回滚，不会在重启后遗留孤立冻结。"""
    sf, db_engine = _factory(tmp_path)
    account_id = "freeze-atomic-acc"
    transaction = SqlTransactionManager(sf)
    order_repo = _FailOnceReservedCashOrderRepository(sf, transaction)
    ledger = Ledger(account_id, SqlLedgerRepository(sf, transaction), fee_rules=[])
    ledger.init_account(Decimal("100000"))
    existing = ledger._repo.load_account(account_id)
    existing["available_cash"] = Decimal("98000.0000")
    existing["frozen_cash"] = Decimal("2000.0000")
    ledger._repo.save_account(account_id, existing)
    manager = OrderManager(
        account_id, order_repo, ledger, object(), transaction_manager=transaction
    )

    from common.models import RiskDecision, Security

    try:
        manager.place(
            RiskDecision(trace_id="freeze-atomic", approved=True, adjusted_qty=100),
            "600000.SH",
            OrderSide.BUY,
            Decimal("10.0000"),
            Security(symbol="600000.SH"),
            Decimal("10.0000"),
            date(2026, 9, 21),
        )
    except Exception as exc:
        assert str(exc.__cause__) == "模拟冻结额写入中断"
    else:
        raise AssertionError("预期冻结额写入中断")

    assert ledger.state().available_cash == Decimal("98000.0000")
    assert ledger.state().frozen_cash == Decimal("2000.0000")
    orders = order_repo.list_all_orders(account_id)
    assert len(orders) == 1
    assert orders[0]["status"] == OrderStatus.REJECTED.value
    assert orders[0]["reserved_cash"] == Decimal("0.0000")
    db_engine.dispose()


class _FailOnceLedgerRepository(SqlLedgerRepository):
    def __init__(self, session_factory, transaction_manager):
        super().__init__(session_factory, transaction_manager)
        self.fail_next_position_save = True

    def save_position(self, account_id: str, pos: Position) -> None:
        if self.fail_next_position_save:
            self.fail_next_position_save = False
            raise RuntimeError("模拟账本写入中断")
        super().save_position(account_id, pos)


def test_fill_and_ledger_commit_atomically_and_can_be_replayed(tmp_path):
    """成交处理中断时不留下半笔数据；同一回报可在重启后安全重放。"""
    sf, db_engine = _factory(tmp_path)
    account_id = "atomic-acc"
    transaction = SqlTransactionManager(sf)
    order_repo = SqlOrderRepository(sf, transaction)
    ledger_repo = _FailOnceLedgerRepository(sf, transaction)
    ledger = Ledger(account_id, ledger_repo, fee_rules=[])
    ledger.init_account(Decimal("100000"))

    client_order_id = order_repo.reserve_client_order_id(account_id, "atomic-fill")
    order_repo.save_order(
        OrderRequest(
            account_id=account_id,
            client_order_id=client_order_id,
            trace_id="atomic-fill",
            symbol="600000.SH",
            side=OrderSide.BUY,
            price=Decimal("10.0000"),
            qty=100,
        ),
        OrderStatus.ACKED.value,
    )
    account = ledger_repo.load_account(account_id)
    account["available_cash"] = Decimal("98995.0000")
    account["frozen_cash"] = Decimal("1005.0000")
    ledger_repo.save_account(account_id, account)
    order_repo.set_reserved_cash(client_order_id, Decimal("1005.0000"))

    fill = Fill(
        account_id=account_id,
        broker_order_id=f"BO-{client_order_id}",
        client_order_id=client_order_id,
        broker_trade_id="BT-atomic",
        trade_date=date(2026, 9, 21),
        symbol="600000.SH",
        side=OrderSide.BUY,
        price=Decimal("10.0000"),
        qty=100,
        fee=Decimal("0"),
        ts=datetime(2026, 9, 21, 10, 30),
    )
    manager = OrderManager(
        account_id, order_repo, ledger, object(), transaction_manager=transaction
    )

    try:
        manager.on_fill(fill)
    except RuntimeError as exc:
        assert str(exc) == "模拟账本写入中断"
    else:
        raise AssertionError("预期账本写入中断")

    # 成交、委托累计和账户变化应随事务整体回滚。
    assert order_repo.list_trades(account_id) == []
    assert order_repo.get_order(client_order_id)["filled_qty"] == 0
    assert order_repo.get_order(client_order_id)["reserved_cash"] == Decimal("1005.0000")
    assert ledger.state().frozen_cash == Decimal("1005.0000")
    assert ledger.position("600000.SH").total_qty == 0
    assert ledger_repo.list_cash_flows(account_id) == []

    # 重启后重放同一回报只入账一次。
    restarted_tx = SqlTransactionManager(sf)
    restarted_order_repo = SqlOrderRepository(sf, restarted_tx)
    restarted_ledger = Ledger(account_id, SqlLedgerRepository(sf, restarted_tx), fee_rules=[])
    restarted_manager = OrderManager(
        account_id,
        restarted_order_repo,
        restarted_ledger,
        object(),
        transaction_manager=restarted_tx,
    )
    assert restarted_manager.on_fill(fill) is True
    assert restarted_manager.on_fill(fill) is False
    assert restarted_ledger.position("600000.SH").total_qty == 100
    assert restarted_ledger.state().frozen_cash == Decimal("0.0000")
    assert restarted_ledger.state().available_cash == Decimal("99000.0000")
    assert restarted_order_repo.get_order(client_order_id)["filled_qty"] == 100
    assert len(restarted_ledger._repo.list_cash_flows(account_id)) == 1
    db_engine.dispose()


def test_backtest_results_are_isolated_by_account():
    """同一仓储中的 T+0/T+1 回测结果互不可见。"""
    from engine.dal.memory import InMemoryBacktestRepository

    repository = InMemoryBacktestRepository()
    base = {
        "strategy_version": "1.1.0",
        "ai_mode": "NO_AI",
        "initial_equity": "100000.0000",
        "final_equity": "100000.0000",
        "metrics": {},
        "equity_curve": [],
    }
    repository.save_run({**base, "final_equity": "101000.0000"}, "sim-default")
    repository.save_run({**base, "final_equity": "99000.0000"}, "sim-t0")

    assert repository.latest_run("sim-default")["final_equity"] == "101000.0000"
    assert repository.latest_run("sim-t0")["final_equity"] == "99000.0000"
