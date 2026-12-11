# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""交易意图构建（tech-spec §3.6）。

汇聚 Signal + AI 建议 -> 结构化 TradeIntent（关联来源信号 id、AI 建议 id、有效期）。
进入风控前不产生任何委托。

Hard 边界：AI 建议只影响目标数量/权重的"上调建议"，且最终仍由风控裁决；
AI 字段绝不写入风控参数（在此以纯函数计算 target_qty，不触碰 RiskParams）。
"""

from __future__ import annotations

from decimal import Decimal

from common.enums import OrderSide
from common.models import AISuggestion, Signal, TradeIntent
from pkg.money import align_lot


class IntentBuilder:
    """信号 + AI -> 交易意图。"""

    def __init__(self, default_capital_base: Decimal = Decimal("500000")) -> None:
        self._default_capital_base = default_capital_base

    def build(
        self,
        signal: Signal,
        ref_price: Decimal,
        lot_size: int,
        ai: AISuggestion | None = None,
        portfolio_value: Decimal | None = None,
    ) -> TradeIntent | None:
        """根据信号与参考价构建意图。卖出按现有可卖数量在上层处理，这里给方向与目标。"""
        if ref_price <= 0:
            return None

        if signal.side == OrderSide.BUY:
            # 借鉴分级仓位思想：弱信号试探仓、强信号确信仓；最终仍受风控上限约束。
            confidence = max(Decimal("0"), min(signal.strength, Decimal("1")))
            if confidence >= Decimal("0.75"):
                target_ratio = Decimal("0.08")
            elif confidence >= Decimal("0.50"):
                target_ratio = Decimal("0.05")
            else:
                target_ratio = Decimal("0.03")
            capital_base = (
                portfolio_value if portfolio_value is not None else self._default_capital_base
            )
            base_value = max(capital_base * target_ratio, ref_price * Decimal(lot_size))
            # AI 只能降低或确认仓位，不能把技术信号放大到更高风险。
            if ai is not None and ai.symbol == signal.symbol:
                ai_ratio = max(Decimal("0"), min(ai.suggested_weight, Decimal("1")))
                if ai_ratio <= 0:
                    return None
                base_value = min(base_value, capital_base * ai_ratio)
            raw_qty = int((base_value / ref_price).to_integral_value())
            target_qty = align_lot(raw_qty, lot_size)
            if target_qty <= 0:
                return None
        else:
            # 卖出：目标数量占位，上层结合可卖持仓收敛
            target_qty = 0

        return TradeIntent(
            trace_id=signal.trace_id,
            symbol=signal.symbol,
            side=signal.side,
            target_qty=target_qty,
            ref_price=ref_price,
            signal_id=signal.trace_id,
            ai_suggestion_id=ai.trace_id if ai else None,
            valid_until=ai.valid_until if ai else signal.ts,
            ts=signal.ts,
        )
