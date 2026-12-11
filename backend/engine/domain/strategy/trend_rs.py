# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""首版策略 trend_rs（趋势 + 相对强弱）——tech-spec §3.4。

非已验证盈利策略。逻辑：短均线上穿长均线且区间相对强弱为正 -> 买入信号；
跌破长均线 -> 卖出信号。日线选股，控换手，同时持有 5~10 只。
"""

from __future__ import annotations

from decimal import Decimal

from common.enums import OrderSide
from common.models import Signal
from engine.domain.market.features import relative_strength, sma
from engine.domain.strategy.base import Strategy, StrategyContext


class TrendRelativeStrength(Strategy):
    """趋势 + 相对强弱策略。"""

    name = "trend_rs"
    display_name = "趋势与相对强弱"
    version = "1.0.0"
    summary = "以均线趋势和区间相对强弱选择标的，趋势转弱时退出。"

    def __init__(self, short_window: int = 5, long_window: int = 20, rs_lookback: int = 20) -> None:
        self.short_window = short_window
        self.long_window = long_window
        self.rs_lookback = rs_lookback

    def describe(self) -> dict[str, object]:
        return {
            **super().describe(),
            "rules": [
                f"{self.short_window} 日均线高于 {self.long_window} 日均线且相对强弱为正时进入买入候选",
                f"已有持仓的 {self.short_window} 日均线跌破 {self.long_window} 日均线时触发卖出",
                "买入仍需通过现金、仓位、行业、行情和账户交易制度检查",
            ],
        }

    def generate_signals(self, context: StrategyContext) -> list[Signal]:
        signals: list[Signal] = []
        held = set(s for s, q in context.current_positions.items() if q > 0)

        for sec in context.universe:
            if sec.symbol not in held and not context.can_buy(sec.symbol):
                continue
            klines = context.klines.get(sec.symbol, [])
            short_ma = sma(klines, self.short_window)
            long_ma = sma(klines, self.long_window)
            rs = relative_strength(klines, self.rs_lookback)
            if short_ma is None or long_ma is None or rs is None:
                continue

            in_position = sec.symbol in held

            # 卖出：已持仓且跌破长均线
            if in_position and short_ma < long_ma:
                signals.append(
                    Signal(
                        trace_id=f"{context.trace_id}-{sec.symbol}",
                        symbol=sec.symbol,
                        side=OrderSide.SELL,
                        strength=Decimal("1"),
                        reason="跌破长均线，趋势转弱",
                        strategy_version=self.version,
                        data_version=klines[-1].data_version,
                        ts=context.ts,
                    )
                )
                continue

            # 买入：未持仓、短均线上穿长均线、相对强弱为正、持仓数未满
            if (
                not in_position
                and short_ma > long_ma
                and rs > 0
                and len(held) + sum(1 for s in signals if s.side == OrderSide.BUY)
                < context.max_holdings
            ):
                signals.append(
                    Signal(
                        trace_id=f"{context.trace_id}-{sec.symbol}",
                        symbol=sec.symbol,
                        side=OrderSide.BUY,
                        strength=rs,  # 相对强弱作为信号强度
                        reason="短均线上穿长均线且相对强弱为正",
                        strategy_version=self.version,
                        data_version=klines[-1].data_version,
                        ts=context.ts,
                    )
                )
        return signals
