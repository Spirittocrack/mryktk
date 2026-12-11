# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""DB-backed 仓储与交易日历加载测试（用 sqlite 内存/临时库，不依赖 PostgreSQL）。"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from common.enums import OrderSide
from common.models import Fill, OrderRequest, Position
from engine.dal.sql import (
    SqlAuditRepository,
    SqlLedgerRepository,
    SqlMarketRepository,
    SqlOrderRepository,
    SqlReconciliationRepository,
)
from engine.dao.models import Base
from engine.orchestration.calendar_loader import build_calendar_for_year
from tests.conftest import make_security


@pytest.fixture
def sf():
    """每个用例独立的 sqlite 内存库（表结构与生产一致，含唯一约束）。"""
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


def _req(coid="CO-1", qty=1000):
    return OrderRequest(
        account_id="acc",
        client_order_id=coid,
        trace_id="t1",
        symbol="600000.SH",
        side=OrderSide.BUY,
        price=Decimal("9.02"),
        qty=qty,
    )


def _fill(tid="BT-1", qty=400):
    return Fill(
        account_id="acc",
        broker_order_id="BO-1",
        client_order_id="CO-1",
        broker_trade_id=tid,
        trade_date=date(2026, 9, 21),
        symbol="600000.SH",
        side=OrderSide.BUY,
        price=Decimal("9.02"),
        qty=qty,
        fee=Decimal("5"),
        ts=datetime(2026, 9, 21, 10, 30),
    )


def test_save_order_is_idempotent(sf):
    repo = SqlOrderRepository(sf)
    repo.save_order(_req(), "CREATED")
    repo.save_order(_req(), "CREATED")  # 重复 client_order_id
    assert len(repo.list_open_orders("acc")) == 1


def test_duplicate_trade_rejected_by_db_constraint(sf):
    """重复回报被 DB 唯一约束拦截，不重复记账（验收硬指标）。"""
    repo = SqlOrderRepository(sf)
    repo.save_order(_req(), "ACKED")
    assert repo.save_trade(_fill()) is True
    assert repo.save_trade(_fill()) is False  # 同 broker_trade_id
    assert len(repo.list_trades("acc")) == 1
    assert repo.get_order("CO-1")["filled_qty"] == 400


def test_partial_fills_accumulate(sf):
    repo = SqlOrderRepository(sf)
    repo.save_order(_req(), "ACKED")
    repo.save_trade(_fill(tid="BT-a", qty=400))
    repo.save_trade(_fill(tid="BT-b", qty=600))
    assert repo.get_order("CO-1")["filled_qty"] == 1000
    assert len(repo.list_trades("acc")) == 2


def test_exists_trade(sf):
    repo = SqlOrderRepository(sf)
    repo.save_order(_req(), "ACKED")
    assert repo.exists_trade("acc", date(2026, 9, 21), "BT-1") is False
    repo.save_trade(_fill())
    assert repo.exists_trade("acc", date(2026, 9, 21), "BT-1") is True


def test_open_orders_excludes_terminal(sf):
    repo = SqlOrderRepository(sf)
    repo.save_order(_req(), "ACKED")
    assert len(repo.list_open_orders("acc")) == 1
    repo.update_order_status("CO-1", "FILLED")
    assert len(repo.list_open_orders("acc")) == 0


def test_legacy_status_is_reconciled_from_fill_progress(sf):
    repo = SqlOrderRepository(sf)
    repo.save_order(_req(coid="CO-FULL", qty=1000), "CREATED")
    repo.save_trade(
        _fill(tid="BT-FULL", qty=1000).model_copy(update={"client_order_id": "CO-FULL"})
    )
    repo.update_order_status("CO-FULL", "CREATED")

    repo.save_order(_req(coid="CO-PART", qty=1000), "CREATED")
    repo.save_trade(_fill(tid="BT-PART", qty=400).model_copy(update={"client_order_id": "CO-PART"}))
    repo.update_order_status("CO-PART", "ACKED")

    repo.save_order(_req(coid="CO-ACK", qty=1000), "CREATED")
    repo.update_order_status("CO-ACK", "CREATED", "BO-ACK")

    assert repo.get_order("CO-FULL")["status"] == "FILLED"
    assert repo.get_order("CO-PART")["status"] == "PARTIALLY_FILLED"
    assert repo.get_order("CO-ACK")["status"] == "ACKED"
    repo.update_order_status("CO-FULL", "CANCELLED")
    assert repo.get_order("CO-FULL")["status"] == "CANCELLED"
    assert {order["client_order_id"] for order in repo.list_open_orders("acc")} == {
        "CO-PART",
        "CO-ACK",
    }


def test_latest_fill_time_uses_most_recent_partial_fill(sf):
    repo = SqlOrderRepository(sf)
    repo.save_order(_req(), "ACKED")
    first = _fill(tid="BT-early", qty=400)
    second = _fill(tid="BT-late", qty=600).model_copy(update={"ts": datetime(2026, 9, 21, 10, 45)})
    repo.save_trade(first)
    repo.save_trade(second)

    assert repo.latest_fill_times("acc") == {"CO-1": datetime(2026, 9, 21, 10, 45)}


def test_raise_initial_cash_floor_is_idempotent(sf):
    repo = SqlLedgerRepository(sf)
    repo.save_account(
        "acc",
        {
            "initial_cash": Decimal("100000"),
            "available_cash": Decimal("70000"),
            "frozen_cash": Decimal("10000"),
            "realized_pnl": Decimal("1234.5"),
            "deposit_total": Decimal("5000"),
            "mode": "SIM",
        },
    )

    assert repo.raise_initial_cash_floor("acc", Decimal("500000")) is True
    assert repo.raise_initial_cash_floor("acc", Decimal("500000")) is False
    account = repo.load_account("acc")
    assert account["initial_cash"] == Decimal("500000.0000")
    assert account["available_cash"] == Decimal("470000.0000")
    assert account["frozen_cash"] == Decimal("10000.0000")
    assert account["realized_pnl"] == Decimal("1234.5000")
    assert account["deposit_total"] == Decimal("5000.0000")


def test_order_sequence_survives_repository_restart(sf):
    first = SqlOrderRepository(sf).reserve_client_order_id("acc", "trace-1")
    second = SqlOrderRepository(sf).reserve_client_order_id("acc", "trace-2")

    assert first == "CO-acc-000000000001"
    assert second == "CO-acc-000000000002"


def test_ledger_repo_roundtrip(sf):
    repo = SqlLedgerRepository(sf)
    repo.save_account(
        "acc",
        {
            "initial_cash": Decimal("100000"),
            "available_cash": Decimal("90000"),
            "frozen_cash": Decimal("10000"),
            "realized_pnl": Decimal("0"),
            "deposit_total": Decimal("0"),
            "mode": "SIM",
        },
    )
    got = repo.load_account("acc")
    assert got["available_cash"] == Decimal("90000.0000")

    repo.save_position(
        "acc",
        Position(
            symbol="600000.SH",
            total_qty=1000,
            sellable_qty=0,
            avg_cost=Decimal("9.02"),
            market_price=Decimal("9.05"),
        ),
    )
    # 再次保存同标的应更新而非重复插入
    repo.save_position(
        "acc",
        Position(
            symbol="600000.SH",
            total_qty=1200,
            sellable_qty=1000,
            avg_cost=Decimal("9.03"),
            market_price=Decimal("9.06"),
        ),
    )
    positions = repo.load_positions("acc")
    assert len(positions) == 1
    assert positions[0].total_qty == 1200
    assert positions[0].sellable_qty == 1000


def test_market_repo_upsert_security(sf):
    repo = SqlMarketRepository(sf)
    sec = make_security()
    repo.upsert_security(sec)
    repo.upsert_security(sec)  # 幂等
    got = repo.get_security(sec.symbol)
    assert got is not None
    assert got.symbol == sec.symbol
    assert got.name == "浦发银行"
    assert got.lot_size == 100

    # 兼容旧调用方：不带名称的更新不能抹掉已存在的名称。
    repo.upsert_security(make_security(name=None))
    assert repo.get_security(sec.symbol).name == "浦发银行"


def test_audit_repo_records(sf):
    repo = SqlAuditRepository(sf)
    repo.log_state_change("MAINTENANCE", "CONTINUOUS_AM")
    repo.audit("user", "pause", {}, {"reason": "test"})
    assert len(repo.list_state_log()) == 1
    assert len(repo.list_audit_logs()) == 1


def test_reconciliation_result_is_idempotent_and_account_scoped(sf):
    repo = SqlReconciliationRepository(sf)
    repo.save_result("acc-t1", date(2026, 9, 21), [], 0)
    repo.save_result(
        "acc-t1",
        date(2026, 9, 21),
        [{"type": "cash", "diff": "1.0000"}],
        1,
    )
    repo.save_result("acc-t0", date(2026, 9, 21), [], 0)

    t1 = repo.latest_result("acc-t1")
    t0 = repo.latest_result("acc-t0")
    assert t1["unexplained_diff_count"] == 1
    assert t1["diffs"] == [{"type": "cash", "diff": "1.0000"}]
    assert t0["unexplained_diff_count"] == 0
    with sf() as session:
        from engine.dao.models import ReconResult

        assert session.query(ReconResult).count() == 2


# ---------- 交易日历 ----------


def test_calendar_excludes_holidays_and_weekends():
    """节假日与周末不开市；工作日开市（休市日以配置显式列出为准）。"""
    cal = build_calendar_for_year(2026)
    assert cal.is_open(date(2026, 9, 21)) is True  # 周一，正常交易日
    assert cal.is_open(date(2026, 9, 20)) is False  # 周日
    assert cal.is_open(date(2026, 9, 19)) is False  # 周六
    assert cal.is_open(date(2026, 10, 1)) is False  # 国庆
    assert cal.is_open(date(2026, 1, 1)) is False  # 元旦
    assert cal.is_open(date(2026, 2, 17)) is False  # 春节
