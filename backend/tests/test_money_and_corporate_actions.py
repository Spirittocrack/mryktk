# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""金额工具与除权除息/分红测试。"""

from __future__ import annotations

from decimal import Decimal

import pytest

from pkg.money import align_lot, money, quantize_price, to_decimal
from tests.conftest import BASE_TS


def test_money_rejects_float():
    with pytest.raises(TypeError):
        to_decimal(1.23)  # 禁用 float 构造金额


def test_money_quantize():
    assert money("10.12345") == Decimal("10.1235")  # 4 位四舍五入


def test_quantize_price_to_tick():
    assert quantize_price(Decimal("10.017"), Decimal("0.01")) == Decimal("10.01")


def test_align_lot():
    assert align_lot(150, 100) == 100
    assert align_lot(250, 100) == 200


def test_dividend_increases_cash_and_realized(ledger):
    """现金分红进可用现金并计入已实现收益（真实账户权益变化）。"""
    before = ledger.state()
    ledger.dividend("600000.SH", Decimal("500"), BASE_TS)
    after = ledger.state()
    assert after.available_cash == before.available_cash + Decimal("500.0000")
    assert after.realized_pnl == before.realized_pnl + Decimal("500.0000")
