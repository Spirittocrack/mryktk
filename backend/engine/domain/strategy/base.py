"""策略基类与注册表（tech-spec §3.4）。

Strategy.generate_signals(context) -> list[Signal]；registry 支持多策略与版本冻结。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime

from common.models import Kline, Security, Signal


@dataclass
class StrategyContext:
    """策略决策上下文（引擎在决策周期构造）。"""

    ts: datetime
    trace_id: str
    universe: list[Security]  # 合法股票池
    klines: dict[str, list[Kline]] = field(default_factory=dict)  # 每标的日线序列
    current_positions: dict[str, int] = field(default_factory=dict)
    max_holdings: int = 10  # 同时持有 5~10 只
    buyable_symbols: set[str] | None = None  # None 兼容离线信号研究；空集合仅卖出

    def can_buy(self, symbol: str) -> bool:
        return self.buyable_symbols is None or symbol in self.buyable_symbols


class Strategy(ABC):
    """策略接口。version 用于实盘期间冻结。"""

    name: str = "base"
    display_name: str = "基础策略"
    version: str = "0.0.0"
    summary: str = "策略信息暂未配置。"

    def describe(self) -> dict[str, object]:
        return {
            "name": self.name,
            "display_name": self.display_name,
            "version": self.version,
            "summary": self.summary,
            "rules": [],
        }

    @abstractmethod
    def generate_signals(self, context: StrategyContext) -> list[Signal]: ...


class StrategyRegistry:
    """策略注册表：按 name 注册与查找，支持版本冻结。"""

    def __init__(self) -> None:
        self._strategies: dict[str, Strategy] = {}

    def register(self, strategy: Strategy) -> None:
        self._strategies[strategy.name] = strategy

    def get(self, name: str) -> Strategy | None:
        return self._strategies.get(name)

    def all(self) -> list[Strategy]:
        return list(self._strategies.values())
