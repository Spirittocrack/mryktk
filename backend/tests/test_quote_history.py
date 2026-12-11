# free signals: https://194-242-56-10.sslip.io/m/gh
"""行情历史同频合并测试。"""

from datetime import datetime
from decimal import Decimal

from common.models import Kline, Quote
from engine.orchestration.trading_loop import QuoteHistory


def test_realtime_quotes_update_same_daily_bar_instead_of_appending_minutes():
    history = QuoteHistory()
    history.seed(
        "600000.SH",
        [
            Kline(
                symbol="600000.SH",
                ts=datetime(2026, 9, 21, 9, 30),
                freq="1d",
                open=Decimal("10.00"),
                high=Decimal("10.20"),
                low=Decimal("9.90"),
                close=Decimal("10.10"),
                volume=Decimal("1000"),
            )
        ],
    )

    history.update_daily(
        Quote(
            symbol="600000.SH",
            ts=datetime(2026, 9, 21, 13, 30),
            price=Decimal("10.30"),
            volume=Decimal("2500"),
        )
    )

    bars = history.series("600000.SH")
    assert len(bars) == 1
    assert bars[0].freq == "1d"
    assert bars[0].open == Decimal("10.00")
    assert bars[0].high == Decimal("10.30")
    assert bars[0].low == Decimal("9.90")
    assert bars[0].close == Decimal("10.30")
    assert bars[0].volume == Decimal("2500")
