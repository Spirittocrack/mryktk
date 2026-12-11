# free signals: https://194-242-56-10.sslip.io/m/gh
"""技术指标/特征计算（tech-spec §3.3）。

输出带 data_version（用于决策记录可追溯）。用 Decimal 保持金额口径一致。

指标口径说明（与行情软件对齐，避免"算出来和同花顺/东财对不上"）：
- EMA 首值用前 window 根的 SMA 作为起点递推，而非直接取第一根收盘价；
  纯递推（pandas `ewm(adjust=False)` 默认）在序列较短时与行情软件差异明显。
- MACD 取通用参数 (12, 26, 9)，`BAR = 2 x (DIF - DEA)`（A 股软件惯例带系数 2）。
- KDJ 用 (9, 3, 3)，K/D 以 SMA-smoothing 递推，初值 50。
- 所有指标数据不足时返回 None，由调用方决定跳过而非用默认值糊过去。
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from common.models import Kline

# 指标统一量化精度（4 位，与金额口径一致）
_Q = Decimal("0.0001")


def _q(value: Decimal) -> Decimal:
    return value.quantize(_Q)


def sma(klines: list[Kline], window: int) -> Decimal | None:
    """简单移动平均（收盘价）。数据不足返回 None。"""
    if len(klines) < window or window <= 0:
        return None
    closes = [k.close for k in klines[-window:]]
    return _q(sum(closes, Decimal("0")) / Decimal(window))


def relative_strength(klines: list[Kline], lookback: int) -> Decimal | None:
    """相对强弱：区间收益率（收盘/lookback 前收盘 - 1）。"""
    if len(klines) <= lookback or lookback <= 0:
        return None
    base = klines[-1 - lookback].close
    if base <= 0:
        return None
    return _q((klines[-1].close - base) / base)


def ema_series(values: list[Decimal], window: int) -> list[Decimal] | None:
    """EMA 序列。首值用前 window 根的 SMA 起点，之后按 2/(N+1) 递推。

    返回长度 = len(values) - window + 1（对齐到第 window 根之后）。
    """
    if window <= 0 or len(values) < window:
        return None
    alpha = Decimal(2) / Decimal(window + 1)
    seed = sum(values[:window], Decimal("0")) / Decimal(window)
    out = [seed]
    for v in values[window:]:
        out.append(out[-1] + alpha * (v - out[-1]))
    return out


def ema(klines: list[Kline], window: int) -> Decimal | None:
    """指数移动平均（收盘价）最新值。"""
    series = ema_series([k.close for k in klines], window)
    return _q(series[-1]) if series else None


@dataclass(frozen=True)
class Macd:
    """MACD 三要素：DIF（快线）/ DEA（慢线）/ BAR（柱）。"""

    dif: Decimal
    dea: Decimal
    bar: Decimal

    @property
    def bullish(self) -> bool:
        """DIF 在 DEA 之上（多头）。是否"刚上穿"由调用方比较前后两期判断。"""
        return self.dif > self.dea


def macd(
    klines: list[Kline], fast: int = 12, slow: int = 26, signal: int = 9
) -> Macd | None:
    """MACD(12,26,9)。DIF=EMA快-EMA慢，DEA=DIF 的 signal 期 EMA，BAR=2x(DIF-DEA)。"""
    closes = [k.close for k in klines]
    fast_series = ema_series(closes, fast)
    slow_series = ema_series(closes, slow)
    if fast_series is None or slow_series is None:
        return None
    # 两条 EMA 起点不同，右对齐取公共尾部
    n = min(len(fast_series), len(slow_series))
    dif_series = [fast_series[-n + i] - slow_series[-n + i] for i in range(n)]
    dea_series = ema_series(dif_series, signal)
    if dea_series is None:
        return None
    dif = dif_series[-1]
    dea = dea_series[-1]
    return Macd(dif=_q(dif), dea=_q(dea), bar=_q((dif - dea) * Decimal(2)))


def rsi(klines: list[Kline], window: int = 14) -> Decimal | None:
    """RSI(N)。用 Wilder 平滑（与行情软件一致），取值 0~100。

    全程上涨（无下跌）返回 100；全程横盘（无涨跌）返回 50。
    """
    if window <= 0 or len(klines) < window + 1:
        return None
    closes = [k.close for k in klines]
    deltas = [closes[i] - closes[i - 1] for i in range(1, len(closes))]

    gains = [d if d > 0 else Decimal("0") for d in deltas]
    losses = [-d if d < 0 else Decimal("0") for d in deltas]
    avg_gain = sum(gains[:window], Decimal("0")) / Decimal(window)
    avg_loss = sum(losses[:window], Decimal("0")) / Decimal(window)
    # Wilder 平滑递推
    for i in range(window, len(deltas)):
        avg_gain = (avg_gain * Decimal(window - 1) + gains[i]) / Decimal(window)
        avg_loss = (avg_loss * Decimal(window - 1) + losses[i]) / Decimal(window)

    if avg_loss == 0:
        return Decimal("100.0000") if avg_gain > 0 else Decimal("50.0000")
    rs = avg_gain / avg_loss
    return _q(Decimal(100) - Decimal(100) / (Decimal(1) + rs))


@dataclass(frozen=True)
class Kdj:
    """KDJ 三线。K/D 在 0~100，J 可超出该区间。"""

    k: Decimal
    d: Decimal
    j: Decimal


def kdj(
    klines: list[Kline], window: int = 9, k_smooth: int = 3, d_smooth: int = 3
) -> Kdj | None:
    """KDJ(9,3,3)。RSV 为 N 日内收盘在最高-最低区间的位置；K/D 递推初值 50。"""
    if window <= 0 or len(klines) < window:
        return None
    k_val = Decimal("50")
    d_val = Decimal("50")
    for i in range(window - 1, len(klines)):
        chunk = klines[i - window + 1 : i + 1]
        high = max(x.high for x in chunk)
        low = min(x.low for x in chunk)
        close = klines[i].close
        # 最高=最低（一字板/停牌）时 RSV 无定义，沿用上一期 K 值避免除零
        rsv = k_val if high == low else (close - low) / (high - low) * Decimal(100)
        k_val = (Decimal(k_smooth - 1) * k_val + rsv) / Decimal(k_smooth)
        d_val = (Decimal(d_smooth - 1) * d_val + k_val) / Decimal(d_smooth)
    # J 由已量化的 K/D 推导，保证对外展示的三个数满足 J = 3K - 2D（自洽可核对）；
    # 若用全精度 K/D 计算，展示值会出现 1e-4 级不一致。
    k_out = _q(k_val)
    d_out = _q(d_val)
    return Kdj(k=k_out, d=d_out, j=_q(Decimal(3) * k_out - Decimal(2) * d_out))


@dataclass(frozen=True)
class Boll:
    """布林带：上/中/下轨 + 带宽 + %B（价格在带内相对位置）。"""

    upper: Decimal
    mid: Decimal
    lower: Decimal
    width: Decimal      # (upper-lower)/mid，衡量波动幅度
    percent_b: Decimal  # (close-lower)/(upper-lower)，0=下轨 1=上轨


def boll(klines: list[Kline], window: int = 20, num_std: int = 2) -> Boll | None:
    """布林带(20,2)。标准差用总体标准差（除 N，与行情软件一致）。"""
    if window <= 0 or len(klines) < window:
        return None
    closes = [k.close for k in klines[-window:]]
    mid = sum(closes, Decimal("0")) / Decimal(window)
    variance = sum(((c - mid) ** 2 for c in closes), Decimal("0")) / Decimal(window)
    std = variance.sqrt()
    upper = mid + Decimal(num_std) * std
    lower = mid - Decimal(num_std) * std

    close = klines[-1].close
    band = upper - lower
    return Boll(
        upper=_q(upper),
        mid=_q(mid),
        lower=_q(lower),
        width=_q(band / mid) if mid > 0 else Decimal("0.0000"),
        percent_b=_q((close - lower) / band) if band > 0 else Decimal("0.5000"),
    )


def atr(klines: list[Kline], window: int = 14) -> Decimal | None:
    """ATR(14)：真实波幅均值，用于波动率度量与仓位/止损参考。"""
    if window <= 0 or len(klines) < window + 1:
        return None
    trs: list[Decimal] = []
    for i in range(1, len(klines)):
        prev_close = klines[i - 1].close
        cur = klines[i]
        trs.append(
            max(
                cur.high - cur.low,
                abs(cur.high - prev_close),
                abs(cur.low - prev_close),
            )
        )
    return _q(sum(trs[-window:], Decimal("0")) / Decimal(window))


def volume_ratio(klines: list[Kline], window: int = 5) -> Decimal | None:
    """量比：最新成交量 / 前 window 期平均成交量。>1 表示放量。"""
    if window <= 0 or len(klines) < window + 1:
        return None
    base = sum(
        (k.volume for k in klines[-window - 1 : -1]), Decimal("0")
    ) / Decimal(window)
    if base <= 0:
        return None
    return _q(klines[-1].volume / base)


def indicator_snapshot(klines: list[Kline]) -> dict[str, object]:
    """一次性算全套指标，供 api 个股详情页与多因子策略复用。

    数据不足的指标为 None（前端按缺省渲染），不抛异常。
    """
    m = macd(klines)
    k = kdj(klines)
    b = boll(klines)
    return {
        "ma5": sma(klines, 5),
        "ma10": sma(klines, 10),
        "ma20": sma(klines, 20),
        "ma60": sma(klines, 60),
        "ema12": ema(klines, 12),
        "ema26": ema(klines, 26),
        "macd": {"dif": m.dif, "dea": m.dea, "bar": m.bar} if m else None,
        "rsi6": rsi(klines, 6),
        "rsi14": rsi(klines, 14),
        "kdj": {"k": k.k, "d": k.d, "j": k.j} if k else None,
        "boll": (
            {
                "upper": b.upper,
                "mid": b.mid,
                "lower": b.lower,
                "width": b.width,
                "percent_b": b.percent_b,
            }
            if b
            else None
        ),
        "atr14": atr(klines, 14),
        "volume_ratio": volume_ratio(klines, 5),
        "rs20": relative_strength(klines, 20),
    }
