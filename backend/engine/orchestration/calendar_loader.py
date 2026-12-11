# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""交易日历加载（tech-spec §3.1）。

绝不用"周一到周五"近似。两条真实依据：
1. `conf/trading_calendar.yaml` 显式维护的休市日（法定节假日、调休、临时休市）——权威来源，
   由人工/脚本按交易所公告维护；
2. 实时行情探测：若某日在交易时段内能取到"该日"的实时行情快照，则该日确为交易日。
   用于兜底校正配置遗漏（配置说开市但实际休市时，探测不到当日行情即判非交易日）。

engine 启动加载配置 + 每日缓存；探测结果写回内存缓存，不污染配置文件。
"""

from __future__ import annotations

from datetime import date, timedelta

from pkg.config import trading_calendar_config
from pkg.logging import get_logger
from pkg.trading_calendar import TradingCalendar

log = get_logger(__name__)


def _load_closed_days() -> set[date]:
    """加载显式休市日（节假日 + 调休不开市日 + 临时休市）。"""
    cfg = trading_calendar_config()
    if not cfg:
        log.warning("trading_calendar 配置为空，休市日集合为空（请按交易所公告维护）")
        return set()
    return {date.fromisoformat(str(d)) for d in (cfg.get("closed_days", []) or [])}


def build_calendar(start: date, end: date) -> TradingCalendar:
    """构建 [start, end] 区间的交易日历。

    规则：区间内的工作日（周一至周五）扣除显式休市日 = 开市日；
    交易所特殊安排的开市日由 open_days_extra 显式补充。
    所有节假日/调休休市均以 closed_days 显式列出为准，不靠"周一到周五"推断节假日。
    """
    closed = _load_closed_days()
    cfg = trading_calendar_config()
    extra_open = {
        date.fromisoformat(str(d)) for d in (cfg.get("open_days_extra", []) or [])
    }

    open_days: set[date] = set()
    cursor = start
    while cursor <= end:
        is_weekday = cursor.weekday() < 5
        if (is_weekday and cursor not in closed) or cursor in extra_open:
            open_days.add(cursor)
        cursor += timedelta(days=1)
    return TradingCalendar(open_days=open_days)


def build_calendar_for_year(year: int) -> TradingCalendar:
    """构建整年交易日历（engine 启动时调用）。"""
    return build_calendar(date(year, 1, 1), date(year, 12, 31))


def confirm_trading_day_by_quote(target: date, feed, probe_symbol: str) -> bool | None:
    """用实时行情探测 target 是否为交易日。

    返回 True/False；无法判定（取不到行情）返回 None，由调用方保留日历判定。
    """
    quote = feed.get_realtime(probe_symbol)
    if quote is None:
        return None
    return quote.ts.date() == target
