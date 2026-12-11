# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""账本测试：Decimal 记账、T+1 可卖、部分成交增量、已实现收益口径、入金不计收益。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from common.enums import OrderSide
from common.errors import ValidationError
from common.models import Fill
from tests.conftest import BASE_TS


def _buy_fill(qty=1000, price="10.00", tid="BT-1", fee="0") -> Fill:
    return Fill(
        account_id="test-acc",
        broker_order_id="BO-1",
        client_order_id="CO-1",
        broker_trade_id=tid,
        trade_date=date(2026, 1, 5),
        symbol="600000.SH",
        side=OrderSide.BUY,
        price=Decimal(price),
        qty=qty,
        fee=Decimal(fee),
        ts=BASE_TS,
    )


def test_init_account_raises_capital_floor_without_resetting_history(ledger):
    repo = ledger._repo
    state = repo.load_account(ledger.account_id)
    state["available_cash"] = Decimal("70000.0000")
    state["frozen_cash"] = Decimal("10000.0000")
    state["realized_pnl"] = Decimal("1234.5000")
    state["deposit_total"] = Decimal("5000.0000")
    repo.save_account(ledger.account_id, state)

    ledger.init_account(Decimal("500000"))
    upgraded = ledger.state()

    assert upgraded.initial_cash == Decimal("500000.0000")
    assert upgraded.available_cash == Decimal("470000.0000")
    assert upgraded.frozen_cash == Decimal("10000.0000")
    assert upgraded.realized_pnl == Decimal("1234.5000")
    assert upgraded.deposit_total == Decimal("5000.0000")
    assert upgraded.available_cash + upgraded.frozen_cash - upgraded.initial_cash == Decimal(
        "-20000.0000"
    )

    ledger.init_account(Decimal("500000"))
    assert ledger.state() == upgraded


def test_affordable_buy_qty_includes_fees_and_lot_size(ledger):
    """现金只够本金、不够手续费时不得触发买入；足额后恢复整手数量。"""
    repo = ledger._repo
    state = repo.load_account(ledger.account_id)
    state["available_cash"] = Decimal("1000.0000")
    repo.save_account(ledger.account_id, state)

    assert ledger.affordable_buy_qty(Decimal("10.00"), 100, 100, date(2026, 1, 5)) == 0

    state["available_cash"] = Decimal("1005.0100")
    repo.save_account(ledger.account_id, state)
    assert ledger.affordable_buy_qty(Decimal("10.00"), 100, 100, date(2026, 1, 5)) == 100


def test_cash_policy_reports_sell_only_when_minimum_fee_not_covered(ledger):
    repo = ledger._repo
    state = repo.load_account(ledger.account_id)
    state["available_cash"] = Decimal("0.0005")
    repo.save_account(ledger.account_id, state)

    assert ledger.cash_policy(date(2026, 1, 5))["state"] == "SELL_ONLY"


def test_unfreeze_never_credits_more_than_frozen(ledger):
    ledger.freeze_for_buy("600000.SH", Decimal("10"), 100, date(2026, 1, 5))
    ledger.unfreeze(Decimal("999999"))

    assert ledger.state().frozen_cash == Decimal("0.0000")
    assert ledger.state().available_cash == Decimal("100000.0000")


def test_buy_freeze_and_fill(ledger):
    # 冻结：本金 10000 + 费用
    frozen = ledger.freeze_for_buy("600000.SH", Decimal("10.00"), 1000, date(2026, 1, 5))
    assert frozen > Decimal("10000")
    st = ledger.state()
    assert st.frozen_cash == frozen
    assert st.available_cash == Decimal("100000.0000") - frozen

    # 成交记账（费用 7.5 元）
    ledger.apply_buy_fill(_buy_fill(fee="7.5"))
    pos = ledger.position("600000.SH")
    assert pos.total_qty == 1000
    assert pos.sellable_qty == 0  # T+1：当日买入不可卖


def test_t1_settlement_makes_sellable(ledger):
    ledger.freeze_for_buy("600000.SH", Decimal("10.00"), 1000, date(2026, 1, 5))
    ledger.apply_buy_fill(_buy_fill(fee="7.5"))
    assert ledger.position("600000.SH").sellable_qty == 0
    ledger.settle_t1()
    assert ledger.position("600000.SH").sellable_qty == 1000


def test_t1_settlement_preserves_same_day_buy_quantity(ledger):
    ledger.freeze_for_buy("600000.SH", Decimal("10.00"), 1000, date(2026, 1, 5))
    ledger.apply_buy_fill(_buy_fill(qty=1000, fee="7.5"))

    ledger.settle_t1({"600000.SH": 1000})

    assert ledger.position("600000.SH").sellable_qty == 0


def test_sell_before_t1_rejected(ledger):
    ledger.freeze_for_buy("600000.SH", Decimal("10.00"), 1000, date(2026, 1, 5))
    ledger.apply_buy_fill(_buy_fill(fee="7.5"))
    sell = Fill(
        account_id="test-acc",
        broker_order_id="BO-2",
        client_order_id="CO-2",
        broker_trade_id="BT-2",
        trade_date=date(2026, 1, 5),
        symbol="600000.SH",
        side=OrderSide.SELL,
        price=Decimal("11.00"),
        qty=1000,
        fee=Decimal("0"),
        ts=BASE_TS,
    )
    with pytest.raises(ValidationError):
        ledger.apply_sell_fill(sell)  # 当日不可卖


def test_realized_pnl_on_sell(ledger):
    ledger.freeze_for_buy("600000.SH", Decimal("10.00"), 1000, date(2026, 1, 5))
    ledger.apply_buy_fill(_buy_fill(fee="0"))
    ledger.settle_t1()
    sell = Fill(
        account_id="test-acc",
        broker_order_id="BO-2",
        client_order_id="CO-2",
        broker_trade_id="BT-2",
        trade_date=date(2026, 1, 6),
        symbol="600000.SH",
        side=OrderSide.SELL,
        price=Decimal("11.00"),
        qty=1000,
        fee=Decimal("0"),
        ts=BASE_TS,
    )
    ledger.apply_sell_fill(sell)
    # 已实现收益 =（11-10）*1000 = 1000
    assert ledger.state().realized_pnl == Decimal("1000.0000")


def test_partial_fill_incremental(ledger):
    """部分成交：先 400 再 600，账本按增量更新，不预记全部。"""
    ledger.freeze_for_buy("600000.SH", Decimal("10.00"), 1000, date(2026, 1, 5))
    ledger.apply_buy_fill(_buy_fill(qty=400, tid="BT-a", fee="0"))
    assert ledger.position("600000.SH").total_qty == 400  # 不预记 1000
    ledger.apply_buy_fill(_buy_fill(qty=600, tid="BT-b", fee="0"))
    assert ledger.position("600000.SH").total_qty == 1000


def test_deposit_not_counted_as_return(ledger):
    """追加本金进可用现金但不计入已实现收益。"""
    ledger.deposit(Decimal("50000"), BASE_TS)
    st = ledger.state()
    assert st.available_cash == Decimal("150000.0000")
    assert st.deposit_total == Decimal("50000.0000")
    assert st.realized_pnl == Decimal("0.0000")  # 不计入收益


def test_net_asset_composition(ledger):
    ledger.freeze_for_buy("600000.SH", Decimal("10.00"), 1000, date(2026, 1, 5))
    ledger.apply_buy_fill(_buy_fill(fee="0"))
    ledger.mark_prices({"600000.SH": Decimal("12.00")})
    # 净资产 = 现金 + 冻结 + 持仓市值；浮盈体现在市值，不进已实现
    assert ledger.state().realized_pnl == Decimal("0.0000")
    assert ledger.position("600000.SH").float_pnl == Decimal("2000.0000")


def test_t0_buy_is_sellable_immediately():
    """T+0 账户买入成交后可在同一交易日卖出。"""
    from common.enums import TradingCycle
    from engine.dal.memory import InMemoryLedgerRepository
    from engine.domain.ledger.book import Ledger
    from tests.conftest import fee_rules

    t0 = Ledger(
        "t0-acc",
        InMemoryLedgerRepository(),
        fee_rules=fee_rules(),
        trading_cycle=TradingCycle.T0,
        display_name="T+0 灵活交易账户",
    )
    t0.init_account(Decimal("100000"))
    t0.freeze_for_buy("118060.SH", Decimal("100"), 10, date(2026, 1, 5))
    fill = _buy_fill(qty=10, price="100", fee="0").model_copy(
        update={"account_id": "t0-acc", "symbol": "118060.SH"}
    )
    t0.apply_buy_fill(fill)

    assert t0.position("118060.SH").total_qty == 10
    assert t0.position("118060.SH").sellable_qty == 10


def test_t0_fees_exclude_stock_stamp_and_transfer_fee():
    from common.enums import TradingCycle
    from engine.dal.memory import InMemoryLedgerRepository
    from engine.domain.ledger.book import Ledger
    from tests.conftest import fee_rules

    t0 = Ledger(
        "t0-acc",
        InMemoryLedgerRepository(),
        fee_rules=fee_rules(),
        trading_cycle=TradingCycle.T0,
    )
    t0.init_account(Decimal("100000"))

    assert t0.estimate_fee(OrderSide.SELL, Decimal("100000"), date(2026, 1, 5)) == Decimal(
        "25.0000"
    )
