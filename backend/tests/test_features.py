# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""技术指标数学正确性测试。

用可解析验证的序列（等差/单调/定值）断言指标口径，而非"跑通即通过"：
数值全部经手工或教科书样例核对。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

from common.models import Kline
from engine.domain.market.features import (
    atr,
    boll,
    ema,
    ema_series,
    indicator_snapshot,
    kdj,
    macd,
    relative_strength,
    rsi,
    sma,
    volume_ratio,
)


def _ks(
    closes: list[str],
    highs: list[str] | None = None,
    lows: list[str] | None = None,
    volumes: list[str] | None = None,
) -> list[Kline]:
    """构造日线序列；未给 high/low 时取收盘价（一字线）。"""
    out: list[Kline] = []
    for i, c in enumerate(closes):
        close = Decimal(c)
        out.append(
            Kline(
                symbol="T.SH",
                ts=datetime(2026, 1, 1) + timedelta(days=i),
                freq="1d",
                open=close,
                high=Decimal(highs[i]) if highs else close,
                low=Decimal(lows[i]) if lows else close,
                close=close,
                volume=Decimal(volumes[i]) if volumes else Decimal("1000"),
                data_version=f"v{i}",
            )
        )
    return out


# ---------- SMA / EMA ----------

def test_sma_exact_value():
    """1..20 的 5 日均线 = (16+17+18+19+20)/5 = 18。"""
    assert sma(_ks([str(i) for i in range(1, 21)]), 5) == Decimal("18.0000")


def test_sma_insufficient_data_returns_none():
    assert sma(_ks(["1", "2"]), 5) is None
    assert sma(_ks(["1", "2"]), 0) is None


def test_ema_series_seeds_with_sma():
    """EMA 首值必须等于前 window 根的 SMA（与行情软件对齐的关键口径）。"""
    values = [Decimal(str(i)) for i in range(1, 11)]
    series = ema_series(values, 5)
    assert series is not None
    assert series[0] == Decimal("3")          # (1+2+3+4+5)/5
    assert len(series) == len(values) - 5 + 1


def test_ema_of_constant_series_equals_constant():
    """定值序列的 EMA 恒等于该值。"""
    assert ema(_ks(["7"] * 30), 12) == Decimal("7.0000")


def test_ema_insufficient_data():
    assert ema_series([Decimal("1")], 5) is None
    assert ema(_ks(["1", "2"]), 12) is None


# ---------- 相对强弱 ----------

def test_relative_strength_exact():
    """10 -> 12，5 期回看涨幅 = 20%。"""
    ks = _ks(["10", "10", "10", "10", "10", "12"])
    assert relative_strength(ks, 5) == Decimal("0.2000")


def test_relative_strength_insufficient():
    assert relative_strength(_ks(["10", "11"]), 5) is None


# ---------- MACD ----------

def test_macd_of_constant_series_is_zero():
    """定值序列两条 EMA 相等，DIF/DEA/BAR 全为 0。"""
    m = macd(_ks(["10"] * 60))
    assert m is not None
    assert m.dif == Decimal("0.0000")
    assert m.dea == Decimal("0.0000")
    assert m.bar == Decimal("0.0000")


def test_macd_linear_uptrend_lag_is_constant():
    """等差上涨序列中 EMA12 与 EMA26 的稳态差 = (26-12)/2 = 7。"""
    m = macd(_ks([str(i) for i in range(1, 80)]))
    assert m is not None
    assert m.dif == Decimal("7.0000")


def test_macd_bullish_flag_and_downtrend_sign():
    """下跌序列 DIF 必为负（空头）。"""
    m = macd(_ks([str(i) for i in range(80, 1, -1)]))
    assert m is not None
    assert m.dif < 0
    assert m.bullish is False


def test_macd_insufficient_data():
    assert macd(_ks(["10"] * 20)) is None


# ---------- RSI ----------

def test_rsi_all_gains_is_100():
    assert rsi(_ks([str(i) for i in range(1, 30)]), 14) == Decimal("100.0000")


def test_rsi_flat_series_is_50():
    """无涨无跌时约定返回中性 50（而非除零崩溃）。"""
    assert rsi(_ks(["10"] * 30), 14) == Decimal("50.0000")


def test_rsi_all_losses_is_zero():
    assert rsi(_ks([str(i) for i in range(30, 1, -1)]), 14) == Decimal("0.0000")


def test_rsi_bounds_on_mixed_series():
    """混合涨跌时 RSI 必落在 (0,100) 开区间。"""
    value = rsi(_ks(["10", "11", "10.5", "12", "11", "13", "12.5", "14",
                     "13", "15", "14.5", "16", "15", "17", "16.5", "18"]), 14)
    assert value is not None
    assert Decimal("0") < value < Decimal("100")


def test_rsi_insufficient_data():
    assert rsi(_ks(["10"] * 14), 14) is None   # 需要 window+1 根


# ---------- KDJ ----------

def test_kdj_continuous_new_highs_approaches_100():
    """持续新高时 RSV=100，K/D 递推趋近 100。"""
    k = kdj(_ks([str(i) for i in range(1, 40)]))
    assert k is not None
    assert k.k > Decimal("99")
    assert k.d > Decimal("99")


def test_kdj_continuous_new_lows_approaches_zero():
    k = kdj(_ks([str(i) for i in range(40, 1, -1)]))
    assert k is not None
    assert k.k < Decimal("1")


def test_kdj_flat_series_no_division_by_zero():
    """一字板（最高=最低）不得除零，K 沿用上一期值（初值 50）。"""
    k = kdj(_ks(["10"] * 20))
    assert k is not None
    assert k.k == Decimal("50.0000")


def test_kdj_j_formula():
    """J = 3K - 2D。"""
    k = kdj(_ks(["10", "12", "11", "13", "12", "14", "13", "15", "14", "16"]))
    assert k is not None
    assert k.j == (Decimal("3") * k.k - Decimal("2") * k.d).quantize(Decimal("0.0001"))


def test_kdj_insufficient_data():
    assert kdj(_ks(["10"] * 5), 9) is None


# ---------- BOLL ----------

def test_boll_mid_is_sma_and_bands_symmetric():
    """1..20 的中轨=10.5，总体标准差=5.7663，上下轨对称。"""
    b = boll(_ks([str(i) for i in range(1, 21)]), 20, 2)
    assert b is not None
    assert b.mid == Decimal("10.5000")
    assert b.upper - b.mid == b.mid - b.lower
    # 总体标准差 sqrt(sum((i-10.5)^2)/20) = sqrt(33.25) ≈ 5.76628
    assert b.upper == Decimal("22.0326")


def test_boll_constant_series_zero_width():
    """定值序列标准差为 0，三轨重合、带宽为 0、%B 约定为中性 0.5。"""
    b = boll(_ks(["10"] * 25), 20, 2)
    assert b is not None
    assert b.upper == b.mid == b.lower == Decimal("10.0000")
    assert b.width == Decimal("0.0000")
    assert b.percent_b == Decimal("0.5000")


def test_boll_percent_b_range():
    b = boll(_ks([str(i) for i in range(1, 21)]), 20, 2)
    assert b is not None
    assert Decimal("0") <= b.percent_b <= Decimal("1")


def test_boll_insufficient_data():
    assert boll(_ks(["10"] * 5), 20) is None


# ---------- ATR ----------

def test_atr_constant_range_exact():
    """每根 high-low 恒为 2、无跳空，ATR = 2。"""
    ks = _ks(["10"] * 20, highs=["11"] * 20, lows=["9"] * 20)
    assert atr(ks, 14) == Decimal("2.0000")


def test_atr_insufficient_data():
    assert atr(_ks(["10"] * 10), 14) is None


# ---------- 量比 ----------

def test_volume_ratio_exact():
    """最新量 3000，前 5 期均量 1000 -> 量比 3。"""
    volumes = ["1000"] * 10 + ["3000"]
    ks = _ks(["10"] * 11, volumes=volumes)
    assert volume_ratio(ks, 5) == Decimal("3.0000")


def test_volume_ratio_insufficient_data():
    assert volume_ratio(_ks(["10"] * 3), 5) is None


# ---------- 快照 ----------

def test_indicator_snapshot_short_series_returns_none_not_raise():
    """数据不足时各项为 None，不得抛异常（前端按缺省渲染）。"""
    snap = indicator_snapshot(_ks(["10", "11", "12"]))
    assert snap["macd"] is None
    assert snap["ma5"] is None
    assert snap["boll"] is None


def test_indicator_snapshot_full_series_has_all_keys():
    snap = indicator_snapshot(_ks([str(i) for i in range(1, 100)]))
    expected = {
        "ma5", "ma10", "ma20", "ma60", "ema12", "ema26", "macd",
        "rsi6", "rsi14", "kdj", "boll", "atr14", "volume_ratio", "rs20",
    }
    assert expected == set(snap.keys())
    assert snap["macd"] is not None
    assert snap["boll"] is not None
