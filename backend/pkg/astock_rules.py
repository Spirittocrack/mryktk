# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""A 股交易约束的单一权威实现（tech-spec §3.11）。

被 gateway/sim.py、domain/ledger、backtest 共用，杜绝口径分叉：
- T+0/T+1：证券元数据决定当日回转或跨交易日结转
- 涨跌停 / 停牌前置校验
- 申报数量/价格单位按板块配置（不全市场写死）
- 买入资金冻结、部分成交
- 手续费/税费参数化带生效日期
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from common.enums import Board, OrderSide, SecurityStatus, SecurityType, TradingCycle
from common.errors import ValidationError
from common.models import Security
from pkg.money import align_lot, money, quantize_price

# 板块 -> (price_tick, lot_size)。主板普通股默认 0.01 / 100。
_BOARD_SPEC: dict[Board, tuple[Decimal, int]] = {
    Board.MAIN_SH: (Decimal("0.01"), 100),
    Board.MAIN_SZ: (Decimal("0.01"), 100),
    Board.STAR: (Decimal("0.01"), 200),  # 科创板首笔 200 股起（简化）
    Board.CHINEXT: (Decimal("0.01"), 100),
}

# 涨跌停比例：主板 10%，ST 5%（科创/创业 20%，本版聚焦主板）
_LIMIT_RATIO: dict[Board, Decimal] = {
    Board.MAIN_SH: Decimal("0.10"),
    Board.MAIN_SZ: Decimal("0.10"),
    Board.STAR: Decimal("0.20"),
    Board.CHINEXT: Decimal("0.20"),
}
_ST_LIMIT_RATIO = Decimal("0.05")


@dataclass(frozen=True)
class FeeRule:
    """费用规则（带生效日期）。"""

    fee_type: str
    rate: Decimal
    min_charge: Decimal
    effective_date: date
    side: str = "BOTH"  # BOTH / BUY / SELL


def board_spec(board: Board) -> tuple[Decimal, int]:
    """返回板块的 (price_tick, lot_size)，保留旧调用兼容。"""
    return _BOARD_SPEC.get(board, (Decimal("0.01"), 100))


def order_spec(sec: Security) -> tuple[Decimal, int]:
    """返回证券自身的最小价格变动与申报数量。"""
    return sec.price_tick, sec.lot_size


def is_t0(sec: Security) -> bool:
    """是否允许当日买入后卖出。"""
    return sec.trading_cycle == TradingCycle.T0


def price_limits(sec: Security, prev_close: Decimal) -> tuple[Decimal, Decimal] | None:
    """计算静态涨跌停价；非股票未配置专属比例时不套用股票规则。"""
    if sec.daily_limit_ratio is None and sec.security_type != SecurityType.STOCK:
        return None
    ratio = (
        sec.daily_limit_ratio
        if sec.daily_limit_ratio is not None
        else _ST_LIMIT_RATIO
        if sec.status == SecurityStatus.ST
        else _LIMIT_RATIO.get(sec.board, Decimal("0.10"))
    )
    tick = order_spec(sec)[0]
    up = quantize_price(prev_close * (Decimal("1") + ratio), tick)
    down = quantize_price(prev_close * (Decimal("1") - ratio), tick)
    return up, down


def check_trading_cycle(sec: Security, account_cycle: TradingCycle) -> None:
    """账户只能交易同制度证券，防止 T+0/T+1 资金与规则串用。"""
    if sec.trading_cycle != account_cycle:
        raise ValidationError(
            f"{sec.symbol} 属于 {sec.trading_cycle.value}，不能由 {account_cycle.value} 账户交易",
            code="trading_cycle_mismatch",
        )


def check_tradable(sec: Security) -> None:
    """停牌/退市证券禁止下单（前置拦截）。"""
    if sec.status in (SecurityStatus.HALT, SecurityStatus.DELISTED):
        raise ValidationError(f"{sec.symbol} 状态 {sec.status.value} 不可交易", code="not_tradable")


def check_price_within_limit(
    sec: Security, price: Decimal, prev_close: Decimal, side: OrderSide
) -> None:
    """买入不得高于涨停价、卖出不得低于跌停价（不能假设触发信号即可成交）。"""
    limits = price_limits(sec, prev_close)
    if limits is None:
        return
    up, down = limits
    if price > up:
        raise ValidationError(f"{sec.symbol} 委托价高于涨停价 {up}", code="price_over_limit")
    if price < down:
        raise ValidationError(f"{sec.symbol} 委托价低于跌停价 {down}", code="price_under_limit")


def normalize_order(sec: Security, price: Decimal, qty: int) -> tuple[Decimal, int]:
    """按板块对齐价格最小变动单位与申报数量（手）。"""
    tick, lot = order_spec(sec)
    aligned_price = quantize_price(price, tick)
    aligned_qty = align_lot(qty, lot)
    if aligned_qty <= 0:
        raise ValidationError(f"{sec.symbol} 数量 {qty} 不足 1 手（{lot}）", code="qty_below_lot")
    return aligned_price, aligned_qty


def is_at_limit_up(sec: Security, price: Decimal, prev_close: Decimal) -> bool:
    """价格是否已达涨停（涨停时买单通常难以成交，撮合需据此判断）。"""
    limits = price_limits(sec, prev_close)
    return limits is not None and price >= limits[0]


def is_at_limit_down(sec: Security, price: Decimal, prev_close: Decimal) -> bool:
    limits = price_limits(sec, prev_close)
    return limits is not None and price <= limits[1]


def pick_fee_rules(rules: list[FeeRule], as_of: date) -> dict[str, FeeRule]:
    """按生效日期取每个 fee_type 在 as_of 当日或之前最新一条。"""
    picked: dict[str, FeeRule] = {}
    for r in sorted(rules, key=lambda x: x.effective_date):
        if r.effective_date <= as_of:
            picked[r.fee_type] = r
    return picked


def calc_fees(rules: list[FeeRule], side: OrderSide, amount: Decimal, as_of: date) -> Decimal:
    """计算一笔成交的总费用（佣金+印花税+过户费等），按生效日期参数化。

    amount 为成交金额（price*qty）。印花税仅卖出。
    """
    active = pick_fee_rules(rules, as_of)
    total = Decimal("0")
    for rule in active.values():
        applies = (
            rule.side == "BOTH"
            or (rule.side == "BUY" and side == OrderSide.BUY)
            or (rule.side == "SELL" and side == OrderSide.SELL)
        )
        if not applies:
            continue
        charge = amount * rule.rate
        if charge < rule.min_charge:
            charge = rule.min_charge
        total += charge
    return money(total)
