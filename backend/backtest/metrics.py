# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""回测指标（tech-spec §3.13）：最大回撤及恢复时间、扣费后收益、换手率、滑点敏感性等。"""

from __future__ import annotations

from decimal import Decimal


def max_drawdown(equity_curve: list[Decimal]) -> Decimal:
    """最大回撤（比例，正值表示回撤幅度）。"""
    if not equity_curve:
        return Decimal("0")
    peak = equity_curve[0]
    max_dd = Decimal("0")
    for v in equity_curve:
        if v > peak:
            peak = v
        if peak > 0:
            dd = (peak - v) / peak
            if dd > max_dd:
                max_dd = dd
    return max_dd.quantize(Decimal("0.0001"))


def recovery_time(equity_curve: list[Decimal]) -> int:
    """从最大回撤谷底恢复到前高所需的期数；未恢复返回 -1。"""
    if not equity_curve:
        return 0
    peak = equity_curve[0]
    peak_idx = 0
    trough_idx = 0
    max_dd = Decimal("0")
    dd_peak_idx = 0
    for i, v in enumerate(equity_curve):
        if v > peak:
            peak = v
            peak_idx = i
        if peak > 0:
            dd = (peak - v) / peak
            if dd > max_dd:
                max_dd = dd
                trough_idx = i
                dd_peak_idx = peak_idx
    if max_dd == 0:
        return 0
    # 从谷底向后找恢复到 dd 起点前高的期数
    for j in range(trough_idx, len(equity_curve)):
        if equity_curve[j] >= equity_curve[dd_peak_idx]:
            return j - trough_idx
    return -1


def total_return(initial: Decimal, final: Decimal) -> Decimal:
    """总收益率。"""
    if initial <= 0:
        return Decimal("0")
    return ((final - initial) / initial).quantize(Decimal("0.0001"))


def turnover_rate(traded_value: Decimal, avg_equity: Decimal) -> Decimal:
    """换手率 = 成交金额 / 平均权益。"""
    if avg_equity <= 0:
        return Decimal("0")
    return (traded_value / avg_equity).quantize(Decimal("0.0001"))
