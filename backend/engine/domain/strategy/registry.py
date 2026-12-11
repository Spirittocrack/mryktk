# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""策略注册表单例入口。"""

from __future__ import annotations

from engine.domain.strategy.base import StrategyRegistry
from engine.domain.strategy.multi_factor import MultiFactorStrategy
from engine.domain.strategy.trend_rs import TrendRelativeStrength

_registry: StrategyRegistry | None = None


def get_registry() -> StrategyRegistry:
    """返回已注册策略的注册表（trend_rs / multi_factor）。"""
    global _registry
    if _registry is None:
        _registry = StrategyRegistry()
        _registry.register(TrendRelativeStrength())
        _registry.register(MultiFactorStrategy())
    return _registry
