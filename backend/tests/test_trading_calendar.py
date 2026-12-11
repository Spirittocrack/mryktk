# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""交易日历测试：节假日/调休不误判（验收）。"""

from __future__ import annotations

from datetime import date

from pkg.trading_calendar import TradingCalendar


def test_weekend_makeup_workday_not_open():
    """调休：某个周日被调为工作日，但股市不开市 —— 不得因是工作日就判开市。"""
    # 2026-02-15 是周日（调休上班日），但不是交易日
    makeup_sunday = date(2026, 2, 15)
    cal = TradingCalendar(open_days={date(2026, 2, 13), date(2026, 2, 16)})
    assert cal.is_open(makeup_sunday) is False
    assert makeup_sunday.weekday() == 6  # 确认是周日


def test_holiday_not_open():
    """法定节假日不开市。"""
    cal = TradingCalendar(open_days={date(2026, 1, 2)})
    assert cal.is_open(date(2026, 1, 1)) is False  # 元旦
    assert cal.is_open(date(2026, 1, 2)) is True


def test_next_and_prev_open_day():
    cal = TradingCalendar(open_days={date(2026, 1, 2), date(2026, 1, 5), date(2026, 1, 6)})
    assert cal.next_open_day(date(2026, 1, 2)) == date(2026, 1, 5)  # 跳过周末
    assert cal.prev_open_day(date(2026, 1, 5)) == date(2026, 1, 2)


def test_open_days_between():
    days = {date(2026, 1, 2), date(2026, 1, 5), date(2026, 1, 6)}
    cal = TradingCalendar(open_days=days)
    got = cal.open_days_between(date(2026, 1, 1), date(2026, 1, 6))
    assert got == [date(2026, 1, 2), date(2026, 1, 5), date(2026, 1, 6)]
