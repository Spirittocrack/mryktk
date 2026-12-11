"""行情/公告数据源抽象与多源冗余管理（tech-spec §3.2）。

采纳 AgentKnow doc_7467：多数据源用 ABC 抽象基类 + 策略模式，禁止 if/elif 分派。
FeedManager 按优先级 + 健康度熔断降级。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date

from common.enums import SecurityStatus
from common.models import Announcement, Kline, Quote
from pkg.logging import get_logger

log = get_logger(__name__)


class MarketSource(ABC):
    """统一数据源接口。各源（tushare/akshare/baostock/cache）实现同一抽象方法。"""

    name: str = "base"
    priority: int = 100

    @abstractmethod
    def get_realtime(self, symbol: str) -> Quote | None: ...

    @abstractmethod
    def get_kline(self, symbol: str, freq: str, start: date, end: date) -> list[Kline]: ...

    def get_announcements(self, symbol: str) -> list[Announcement]:
        return []

    def get_security_status(self, symbol: str) -> SecurityStatus:
        return SecurityStatus.NORMAL


class _HealthState:
    """单源健康度：连续失败达阈值则熔断。"""

    def __init__(self, failure_threshold: int = 3) -> None:
        self.failures = 0
        self.threshold = failure_threshold

    @property
    def broken(self) -> bool:
        return self.failures >= self.threshold

    def record_success(self) -> None:
        self.failures = 0

    def record_failure(self) -> None:
        self.failures += 1


class FeedManager:
    """多源冗余 + 自动降级。按 priority 升序尝试，跳过熔断源。"""

    def __init__(self, sources: list[MarketSource], failure_threshold: int = 3) -> None:
        # 按优先级升序（数值小=优先级高）
        self._sources = sorted(sources, key=lambda s: s.priority)
        self._health = {s.name: _HealthState(failure_threshold) for s in self._sources}

    def _healthy_sources(self) -> list[MarketSource]:
        return [s for s in self._sources if not self._health[s.name].broken]

    def get_realtime(self, symbol: str) -> Quote | None:
        """按优先级链路取实时行情，失败自动降级到下一源。"""
        for src in self._healthy_sources():
            try:
                q = src.get_realtime(symbol)
                if q is not None:
                    self._health[src.name].record_success()
                    return q
            except Exception as exc:
                self._health[src.name].record_failure()
                log.warning("source %s get_realtime failed symbol=%s err=%s", src.name, symbol, exc)
        return None

    def get_kline(self, symbol: str, freq: str, start: date, end: date) -> list[Kline]:
        for src in self._healthy_sources():
            try:
                data = src.get_kline(symbol, freq, start, end)
                if data:
                    self._health[src.name].record_success()
                    return data
            except Exception as exc:
                self._health[src.name].record_failure()
                log.warning("source %s get_kline failed symbol=%s err=%s", src.name, symbol, exc)
        return []


class StaticSource(MarketSource):
    """静态/内存数据源，用于本地跑通与测试（预置行情/K 线）。"""

    def __init__(
        self,
        name: str = "static",
        priority: int = 0,
        quotes: dict[str, Quote] | None = None,
        klines: dict[str, list[Kline]] | None = None,
    ) -> None:
        self.name = name
        self.priority = priority
        self._quotes = quotes or {}
        self._klines = klines or {}

    def set_quote(self, quote: Quote) -> None:
        self._quotes[quote.symbol] = quote

    def get_realtime(self, symbol: str) -> Quote | None:
        return self._quotes.get(symbol)

    def get_kline(self, symbol: str, freq: str, start: date, end: date) -> list[Kline]:
        return [
            k
            for k in self._klines.get(symbol, [])
            if start <= k.ts.date() <= end and k.freq == freq
        ]
