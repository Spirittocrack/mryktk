# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""交易意图仓位分级测试。"""

from datetime import datetime
from decimal import Decimal

from common.enums import OrderSide
from common.models import AISuggestion, Signal
from engine.domain.intent.builder import IntentBuilder


def _signal(strength: str) -> Signal:
    return Signal(
        trace_id=f"signal-{strength}",
        symbol="600000.SH",
        side=OrderSide.BUY,
        strength=Decimal(strength),
        ts=datetime(2026, 9, 21, 10, 0),
    )


def test_signal_strength_maps_to_three_position_tiers():
    builder = IntentBuilder()

    weak = builder.build(_signal("0.30"), Decimal("10"), 100, portfolio_value=Decimal("100000"))
    medium = builder.build(
        _signal("0.60"), Decimal("10"), 100, portfolio_value=Decimal("100000")
    )
    strong = builder.build(
        _signal("0.80"), Decimal("10"), 100, portfolio_value=Decimal("100000")
    )

    assert weak.target_qty == 300
    assert medium.target_qty == 500
    assert strong.target_qty == 800


def test_ai_can_only_reduce_position_tier():
    builder = IntentBuilder()
    ai = AISuggestion(
        trace_id="ai-1",
        symbol="600000.SH",
        suggested_weight=Decimal("0.02"),
    )

    intent = builder.build(
        _signal("0.80"),
        Decimal("10"),
        100,
        ai=ai,
        portfolio_value=Decimal("100000"),
    )

    assert intent.target_qty == 200


def test_ai_zero_weight_vetoes_buy_intent():
    builder = IntentBuilder()
    ai = AISuggestion(
        trace_id="ai-veto",
        symbol="600000.SH",
        suggested_weight=Decimal("0"),
    )

    assert (
        builder.build(
            _signal("0.80"),
            Decimal("10"),
            100,
            ai=ai,
            portfolio_value=Decimal("100000"),
        )
        is None
    )
