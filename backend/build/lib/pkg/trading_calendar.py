# free signals: https://194-242-56-10.sslip.io/m/gh
"""交易日历：以交易所实际安排为准，禁止用"周一到周五"近似。

识别法定节假日、调休（周末调休工作日不开市）、临时休市。
数据源：DB 表 trading_calendar（生产）；本模块提供纯逻辑判定 + 可注入的开市日集合，
便于单测覆盖"调休周末误判为开市"等边界（tech-spec §3.1 / 验收）。
"""

from __future__ import annotations

from datetime import date, timedelta


class TradingCalendar:
    """基于显式开市日集合的交易日历。

    生产环境从 DB/akshare 加载 open_days；单测可直接构造以精确控制节假日/调休。
    绝不用 weekday() 近似判定是否开市。
    """

    def __init__(self, open_days: set[date] | None = None) -> None:
        self._open_days: set[date] = set(open_days or set())

    def load(self, open_days: set[date]) -> None:
        """全量加载开市日集合（engine 启动加载 + 每日缓存）。"""
        self._open_days = set(open_days)

    def is_open(self, d: date) -> bool:
        """d 是否为交易日。仅以实际开市日集合为准。"""
        return d in self._open_days

    def next_open_day(self, d: date) -> date | None:
        """d 之后（不含 d）的下一个交易日。"""
        cursor = d + timedelta(days=1)
        # 最多向后找 60 天，避免长假/数据缺失时死循环
        for _ in range(60):
            if cursor in self._open_days:
                return cursor
            cursor += timedelta(days=1)
        return None

    def prev_open_day(self, d: date) -> date | None:
        """d 之前（不含 d）的上一个交易日。"""
        cursor = d - timedelta(days=1)
        for _ in range(60):
            if cursor in self._open_days:
                return cursor
            cursor -= timedelta(days=1)
        return None

    def open_days_between(self, start: date, end: date) -> list[date]:
        """[start, end] 闭区间内的交易日，升序。"""
        return sorted(d for d in self._open_days if start <= d <= end)
