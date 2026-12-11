# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Decimal 金额工具：全链路定点数，禁用 float 参与金额运算。

采纳需求「金额采用定点数 / Decimal」；统一量化到 4 位小数（对应 DB NUMERIC(20,4)）。
"""

from __future__ import annotations

from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

# 金额入参可接受 str/int/Decimal（禁止 float，见 to_decimal）
Number = str | int | Decimal

# DB NUMERIC(20,4) 对应的金额量化精度
MONEY_QUANT = Decimal("0.0001")
# 价格量化到分（可按板块 price_tick 再对齐）
PRICE_QUANT = Decimal("0.01")


def to_decimal(value: Number) -> Decimal:
    """将 str/int/Decimal 安全转为 Decimal；禁止传入 float 以免引入精度误差。"""
    if isinstance(value, float):
        raise TypeError("禁止用 float 构造金额，请传 str/int/Decimal")
    return Decimal(value) if not isinstance(value, Decimal) else value


def money(value: Number) -> Decimal:
    """量化为金额（4 位小数，四舍五入）。"""
    return to_decimal(value).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)


def quantize_price(value: Number, tick: Number = PRICE_QUANT) -> Decimal:
    """按价格最小变动单位对齐（向下取整到 tick 的整数倍）。"""
    d = to_decimal(value)
    t = to_decimal(tick)
    if t <= 0:
        return d
    return (d / t).quantize(Decimal("1"), rounding=ROUND_DOWN) * t


def align_lot(qty: int, lot_size: int) -> int:
    """按最小申报单位（手）向下取整数量。"""
    if lot_size <= 0:
        return qty
    return (qty // lot_size) * lot_size
