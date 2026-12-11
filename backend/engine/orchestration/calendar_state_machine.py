# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""交易时段状态机（tech-spec §3.1 / §7）。

北京时间时段 -> SystemState 的纯函数判定；非交易日恒为 MAINTENANCE。
由单一 tick 循环每秒判定当前应处状态，转移写 system_state_log。
"""

from __future__ import annotations

from datetime import date, datetime, time

from common.enums import SystemState
from pkg.trading_calendar import TradingCalendar

# 时段边界（北京时间）
_PRE_OPEN = (time(8, 45), time(9, 15))
_AUCTION_OPEN = (time(9, 15), time(9, 25))
_PRE_CONT = (time(9, 25), time(9, 30))
_CONT_AM = (time(9, 30), time(11, 30))
_LUNCH = (time(11, 30), time(13, 0))
_CONT_PM = (time(13, 0), time(14, 57))
_AUCTION_CLOSE = (time(14, 57), time(15, 0))


def _in_range(t: time, rng: tuple[time, time]) -> bool:
    return rng[0] <= t < rng[1]


def resolve_state(now: datetime, calendar: TradingCalendar) -> SystemState:
    """根据当前北京时间与交易日历判定系统状态。

    非交易日 -> MAINTENANCE；交易日按时段返回对应状态；
    15:00 之后交易日为 POST_CLOSE（最终对账由 lifecycle 在券商数据可用后切 FINAL_RECON）。
    """
    today: date = now.date()
    if not calendar.is_open(today):
        return SystemState.MAINTENANCE

    t = now.time()
    if t < _PRE_OPEN[0]:
        return SystemState.MAINTENANCE   # 盘前 08:45 之前视为维护
    if _in_range(t, _PRE_OPEN):
        return SystemState.PRE_OPEN
    if _in_range(t, _AUCTION_OPEN):
        return SystemState.AUCTION_OPEN
    if _in_range(t, _PRE_CONT):
        return SystemState.PRE_CONT
    if _in_range(t, _CONT_AM):
        return SystemState.CONTINUOUS_AM
    if _in_range(t, _LUNCH):
        return SystemState.LUNCH
    if _in_range(t, _CONT_PM):
        return SystemState.CONTINUOUS_PM
    if _in_range(t, _AUCTION_CLOSE):
        return SystemState.AUCTION_CLOSE
    # 15:00 之后
    return SystemState.POST_CLOSE


def is_trading_window(state: SystemState) -> bool:
    """当前状态是否允许连续竞价撮合交易（第一版不参与集合竞价交易）。"""
    return state in (SystemState.CONTINUOUS_AM, SystemState.CONTINUOUS_PM)


class CalendarStateMachine:
    """状态机封装：记录当前状态，转移时回调（写 state_log）。"""

    def __init__(self, calendar: TradingCalendar, on_change=None) -> None:
        self._calendar = calendar
        self._state = SystemState.MAINTENANCE
        self._on_change = on_change

    @property
    def state(self) -> SystemState:
        return self._state

    def tick(self, now: datetime) -> SystemState:
        """按当前时间推进状态；状态变化时触发回调。"""
        new_state = resolve_state(now, self._calendar)
        if new_state != self._state:
            prev = self._state
            self._state = new_state
            if self._on_change is not None:
                self._on_change(prev, new_state)
        return self._state
