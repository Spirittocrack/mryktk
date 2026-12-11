# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""A 股约束测试：T+1、涨跌停/停牌前置拦截、申报单位、费用生效日期。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from common.enums import OrderSide, SecurityStatus
from common.errors import ValidationError
from pkg import astock_rules
from pkg.astock_rules import FeeRule
from tests.conftest import make_security


def test_halt_security_rejected():
    sec = make_security()
    sec = sec.model_copy(update={"status": SecurityStatus.HALT})
    with pytest.raises(ValidationError):
        astock_rules.check_tradable(sec)


def test_price_over_limit_rejected():
    sec = make_security()
    prev_close = Decimal("10.00")
    # 涨停价 11.00，委托 11.50 应被拒
    with pytest.raises(ValidationError):
        astock_rules.check_price_within_limit(sec, Decimal("11.50"), prev_close, OrderSide.BUY)
    # 11.00 恰好涨停可接受
    astock_rules.check_price_within_limit(sec, Decimal("11.00"), prev_close, OrderSide.BUY)


def test_st_limit_is_5pct():
    sec = make_security().model_copy(update={"status": SecurityStatus.ST})
    up, down = astock_rules.price_limits(sec, Decimal("10.00"))
    assert up == Decimal("10.50")
    assert down == Decimal("9.50")


def test_normalize_order_lot_and_tick():
    sec = make_security()
    price, qty = astock_rules.normalize_order(sec, Decimal("10.007"), 150)
    assert price == Decimal("10.00")  # 对齐到 0.01
    assert qty == 100  # 对齐到手（150 -> 100）


def test_qty_below_lot_rejected():
    sec = make_security()
    with pytest.raises(ValidationError):
        astock_rules.normalize_order(sec, Decimal("10.00"), 50)


def test_fee_effective_date():
    """费用按生效日期参数化：新费率生效后取新值。"""
    rules = [
        FeeRule("COMMISSION", Decimal("0.00025"), Decimal("5"), date(2026, 1, 1), "BOTH"),
        FeeRule("COMMISSION", Decimal("0.0003"), Decimal("5"), date(2026, 6, 1), "BOTH"),
    ]
    # 6/1 之前用旧费率
    picked_before = astock_rules.pick_fee_rules(rules, date(2026, 3, 1))
    assert picked_before["COMMISSION"].rate == Decimal("0.00025")
    # 6/1 之后用新费率
    picked_after = astock_rules.pick_fee_rules(rules, date(2026, 7, 1))
    assert picked_after["COMMISSION"].rate == Decimal("0.0003")


def test_stamp_tax_only_on_sell():
    rules = [
        FeeRule("COMMISSION", Decimal("0.00025"), Decimal("5"), date(2026, 1, 1), "BOTH"),
        FeeRule("STAMP_TAX", Decimal("0.0005"), Decimal("0"), date(2026, 1, 1), "SELL"),
    ]
    amount = Decimal("100000")
    buy_fee = astock_rules.calc_fees(rules, OrderSide.BUY, amount, date(2026, 3, 1))
    sell_fee = astock_rules.calc_fees(rules, OrderSide.SELL, amount, date(2026, 3, 1))
    # 卖出多印花税 100000*0.0005=50
    assert sell_fee - buy_fee == Decimal("50.0000")


def test_trading_cycle_mismatch_rejected():
    from common.enums import SecurityType, TradingCycle

    bond = make_security(symbol="118060.SH", name="瑞可转债").model_copy(
        update={
            "security_type": SecurityType.CONVERTIBLE_BOND,
            "trading_cycle": TradingCycle.T0,
            "lot_size": 10,
            "price_tick": Decimal("0.001"),
        }
    )
    astock_rules.check_trading_cycle(bond, TradingCycle.T0)
    with pytest.raises(ValidationError):
        astock_rules.check_trading_cycle(bond, TradingCycle.T1)


def test_security_specific_tick_and_lot_are_used():
    from common.enums import SecurityType, TradingCycle

    bond = make_security(symbol="118060.SH", name="瑞可转债").model_copy(
        update={
            "security_type": SecurityType.CONVERTIBLE_BOND,
            "trading_cycle": TradingCycle.T0,
            "lot_size": 10,
            "price_tick": Decimal("0.001"),
        }
    )
    price, qty = astock_rules.normalize_order(bond, Decimal("123.4567"), 19)
    assert price == Decimal("123.456")
    assert qty == 10


def test_non_stock_without_explicit_limit_does_not_use_equity_band():
    from common.enums import SecurityType, TradingCycle

    bond = make_security(symbol="019827.SH", name="26国债01").model_copy(
        update={
            "security_type": SecurityType.BOND,
            "trading_cycle": TradingCycle.T0,
            "price_tick": Decimal("0.001"),
            "lot_size": 10,
            "daily_limit_ratio": None,
        }
    )
    assert astock_rules.price_limits(bond, Decimal("100")) is None
    astock_rules.check_price_within_limit(bond, Decimal("125"), Decimal("100"), OrderSide.BUY)
