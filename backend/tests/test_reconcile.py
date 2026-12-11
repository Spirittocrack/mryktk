# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""对账测试：unexplained_diff 必须=0（验收硬指标）。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from common.enums import OrderSide
from common.models import Fill, Position, SettlementData
from engine.domain.recon.reconciler import Reconciler
from tests.conftest import BASE_TS


def _buy(ledger):
    ledger.freeze_for_buy("600000.SH", Decimal("10.00"), 1000, date(2026, 1, 5))
    ledger.apply_buy_fill(
        Fill(account_id="test-acc", broker_order_id="BO-1", client_order_id="CO-1",
             broker_trade_id="BT-1", trade_date=date(2026, 1, 5), symbol="600000.SH",
             side=OrderSide.BUY, price=Decimal("10.00"), qty=1000, fee=Decimal("0"), ts=BASE_TS)
    )


def test_reconcile_clean_when_matching(ledger):
    _buy(ledger)
    st = ledger.state()
    settlement = SettlementData(
        account_id="test-acc", trade_date=date(2026, 1, 5),
        cash_balance=st.available_cash + st.frozen_cash,
        positions=[Position(symbol="600000.SH", total_qty=1000, sellable_qty=0,
                            avg_cost=Decimal("10.00"), market_price=Decimal("10.00"))],
    )
    result = Reconciler(ledger).reconcile(settlement)
    assert result.unexplained_diff_count == 0
    assert result.is_clean


def test_reconcile_detects_cash_diff(ledger):
    _buy(ledger)
    st = ledger.state()
    settlement = SettlementData(
        account_id="test-acc", trade_date=date(2026, 1, 5),
        cash_balance=st.available_cash + st.frozen_cash + Decimal("100"),  # 人为差 100
        positions=[Position(symbol="600000.SH", total_qty=1000, sellable_qty=0,
                            avg_cost=Decimal("10.00"), market_price=Decimal("10.00"))],
    )
    result = Reconciler(ledger).reconcile(settlement)
    assert result.unexplained_diff_count == 1
    assert not result.is_clean


def test_reconcile_detects_position_diff(ledger):
    _buy(ledger)
    st = ledger.state()
    settlement = SettlementData(
        account_id="test-acc", trade_date=date(2026, 1, 5),
        cash_balance=st.available_cash + st.frozen_cash,
        positions=[Position(symbol="600000.SH", total_qty=900)],  # 差 100 股
    )
    result = Reconciler(ledger).reconcile(settlement)
    assert result.unexplained_diff_count == 1
