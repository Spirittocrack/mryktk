"""状态机测试：各时段切换正确 + 非交易日为 MAINTENANCE。"""

from __future__ import annotations

from datetime import date, datetime

from common.enums import SystemState
from engine.orchestration.calendar_state_machine import (
    CalendarStateMachine,
    is_trading_window,
    resolve_state,
)
from pkg.trading_calendar import TradingCalendar

TRADING_DAY = date(2026, 1, 5)  # 假定为交易日
CAL = TradingCalendar(open_days={TRADING_DAY})


def _at(h: int, m: int) -> datetime:
    return datetime(2026, 1, 5, h, m, 0)


def test_non_trading_day_is_maintenance():
    non_trading = datetime(2026, 1, 4, 10, 0, 0)  # 不在 open_days
    assert resolve_state(non_trading, CAL) == SystemState.MAINTENANCE


def test_session_transitions():
    assert resolve_state(_at(8, 50), CAL) == SystemState.PRE_OPEN
    assert resolve_state(_at(9, 20), CAL) == SystemState.AUCTION_OPEN
    assert resolve_state(_at(9, 27), CAL) == SystemState.PRE_CONT
    assert resolve_state(_at(10, 0), CAL) == SystemState.CONTINUOUS_AM
    assert resolve_state(_at(12, 0), CAL) == SystemState.LUNCH
    assert resolve_state(_at(14, 0), CAL) == SystemState.CONTINUOUS_PM
    assert resolve_state(_at(14, 58), CAL) == SystemState.AUCTION_CLOSE
    assert resolve_state(_at(15, 30), CAL) == SystemState.POST_CLOSE


def test_trading_window_only_continuous():
    assert is_trading_window(SystemState.CONTINUOUS_AM) is True
    assert is_trading_window(SystemState.CONTINUOUS_PM) is True
    assert is_trading_window(SystemState.AUCTION_OPEN) is False  # 第一版不参与竞价
    assert is_trading_window(SystemState.LUNCH) is False


def test_state_machine_records_change():
    changes = []
    sm = CalendarStateMachine(CAL, on_change=lambda a, b: changes.append((a, b)))
    sm.tick(_at(10, 0))
    sm.tick(_at(12, 0))
    assert sm.state == SystemState.LUNCH
    assert len(changes) == 2  # MAINTENANCE->CONTINUOUS_AM->LUNCH
