# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""多因子打分策略 multi_factor（tech-spec §3.4 扩展）。

非已验证盈利策略。设计借鉴开源实践，但保持**完全确定性**：

- ai-hedge-fund（63k★）的核心工程原则是 "LLM never touches the trade"——
  多个分析师各自独立出观点与置信度，由确定性代码汇总、定仓位、下单，风控是硬闸门。
  本策略采用其"多视角独立打分 -> 加权综合 -> 可解释理由"的结构，但**每个打分器都是
  确定性指标函数，不含 LLM**；AI 建议仍只经既有 ai 模块以结构化建议形式旁路参与，
  无权改风控参数（tech-spec §3.6 AI Hard 边界）。
- qlib（48k★）Alpha158 的做法是把大量因子标准化后加权成单一打分。本策略取其
  "多因子打分 + 排序取头部"的思路，因子数收敛到 5 类（趋势/动量/超买超卖/波动/量能），
  避免在无因子有效性检验（IC/RankIC）的前提下堆砌因子造成过拟合假象。

输出 conviction ∈ [-1, 1]：>0 看多、<0 看空，绝对值为信心强度，直接作为信号 strength。
每个因子的贡献写入 reason，保证决策可追溯（tech-spec §3.3 要求 basis 可读）。
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from common.enums import OrderSide
from common.models import Kline, Signal
from engine.domain.market.features import (
    boll,
    kdj,
    macd,
    relative_strength,
    rsi,
    sma,
    volume_ratio,
)
from engine.domain.strategy.base import Strategy, StrategyContext

_ZERO = Decimal("0")
_ONE = Decimal("1")
# 因子分统一量化精度：未量化的除法会产生 28 位小数，污染 reason 可读性
_SCORE_Q = Decimal("0.0001")


def _clamp(value: Decimal, low: Decimal = -_ONE, high: Decimal = _ONE) -> Decimal:
    """把打分裁剪到 [low, high] 并量化，避免个别极端因子主导综合分。"""
    return max(low, min(high, value)).quantize(_SCORE_Q)


@dataclass(frozen=True)
class FactorScore:
    """单因子打分结果。score ∈ [-1,1]，None 表示数据不足未参与。"""

    name: str
    score: Decimal | None
    detail: str


def score_trend(klines: list[Kline]) -> FactorScore:
    """趋势因子：短均线相对长均线的偏离度（均线多头排列为正）。"""
    short = sma(klines, 5)
    long = sma(klines, 20)
    if short is None or long is None or long <= 0:
        return FactorScore("trend", None, "均线数据不足")
    # 偏离 5% 即打满，避免个别暴涨股主导
    deviation = (short - long) / long
    score = _clamp(deviation * Decimal("20"))
    return FactorScore("trend", score, f"MA5/MA20 偏离 {deviation:.2%}")


def score_momentum(klines: list[Kline], lookback: int = 20) -> FactorScore:
    """动量因子：区间相对强弱（20 日涨幅）。"""
    rs = relative_strength(klines, lookback)
    if rs is None:
        return FactorScore("momentum", None, "动量数据不足")
    # 20 日 ±10% 打满
    return FactorScore("momentum", _clamp(rs * Decimal("10")), f"{lookback}日涨幅 {rs:.2%}")


def score_macd(klines: list[Kline]) -> FactorScore:
    """MACD 因子：柱值相对价格的强度（红柱为正、绿柱为负）。"""
    m = macd(klines)
    if m is None or not klines:
        return FactorScore("macd", None, "MACD 数据不足")
    close = klines[-1].close
    if close <= 0:
        return FactorScore("macd", None, "价格异常")
    # BAR 占价格 1% 即打满
    score = _clamp(m.bar / close * Decimal("100"))
    trend = "红柱（多头）" if m.bar > 0 else "绿柱（空头）"
    return FactorScore("macd", score, f"MACD {trend} BAR={m.bar}")


def score_oscillator(klines: list[Kline]) -> FactorScore:
    """超买超卖因子：RSI + KDJ 反向打分（超卖看多、超买看空）。

    与趋势/动量因子方向相反，起到"别在高位追高"的平衡作用，
    这是纯趋势策略最容易缺失的一环。
    """
    r = rsi(klines, 14)
    k = kdj(klines)
    if r is None or k is None:
        return FactorScore("oscillator", None, "震荡指标数据不足")
    # RSI 50 为中性，向 30/70 两端映射到 ±1 后取反（超卖=正分）
    rsi_score = _clamp((Decimal("50") - r) / Decimal("20"))
    kdj_score = _clamp((Decimal("50") - k.k) / Decimal("30"))
    score = _clamp((rsi_score + kdj_score) / Decimal("2"))
    return FactorScore("oscillator", score, f"RSI14={r} KDJ.K={k.k}")


def score_volatility(klines: list[Kline]) -> FactorScore:
    """波动因子：布林带 %B 反向打分（贴下轨看多、贴上轨看空）+ 带宽收敛加分。"""
    b = boll(klines)
    if b is None:
        return FactorScore("volatility", None, "布林带数据不足")
    # %B: 0=下轨 1=上轨；映射到 +1..-1
    score = _clamp((Decimal("0.5") - b.percent_b) * Decimal("2"))
    return FactorScore("volatility", score, f"BOLL %B={b.percent_b} 带宽={b.width}")


def score_volume(klines: list[Kline]) -> FactorScore:
    """量能因子：量比。放量为正（需配合趋势才有意义，故权重最低）。"""
    vr = volume_ratio(klines, 5)
    if vr is None:
        return FactorScore("volume", None, "量能数据不足")
    # 量比 1 为中性，2 倍量打满
    return FactorScore("volume", _clamp(vr - _ONE), f"量比={vr}")


def momentum_confirmed(klines: list[Kline], lookback: int = 60) -> tuple[bool, str]:
    """近期出现价格突破且 5 期均量放大，过滤弱趋势与无量假突破。"""
    if len(klines) < lookback + 1:
        return False, f"突破确认数据不足（需要 {lookback + 1} 根）"
    first_candidate = max(lookback, len(klines) - 5)
    recent_breakout = any(
        klines[index].close > max(bar.high for bar in klines[index - lookback : index])
        for index in range(first_candidate, len(klines))
    )
    volume_5 = sum((bar.volume for bar in klines[-5:]), Decimal("0")) / Decimal("5")
    volume_20 = sum((bar.volume for bar in klines[-20:]), Decimal("0")) / Decimal("20")
    volume_multiple = volume_5 / volume_20 if volume_20 > 0 else Decimal("0")
    confirmed = recent_breakout and volume_multiple >= Decimal("1.5")
    return confirmed, (
        f"近5期出现{lookback}期突破={'是' if recent_breakout else '否'}，"
        f"量能={volume_multiple.quantize(_SCORE_Q)}倍"
    )


# 因子权重。趋势/动量为主（顺势），震荡/波动为辅（防追高），量能最低（确认作用）。
_DEFAULT_WEIGHTS: dict[str, Decimal] = {
    "trend": Decimal("0.28"),
    "momentum": Decimal("0.24"),
    "macd": Decimal("0.20"),
    "oscillator": Decimal("0.14"),
    "volatility": Decimal("0.09"),
    "volume": Decimal("0.05"),
}


class MultiFactorStrategy(Strategy):
    """多因子加权打分策略。

    买入：综合分 ≥ buy_threshold 且未持仓且持仓数未满。
    卖出：综合分 ≤ sell_threshold 且已持仓。
    中间区间不动作（减少换手，避免在噪声上反复交易）。
    """

    name = "multi_factor"
    display_name = "多因子突破策略"
    version = "1.1.0"
    summary = "综合趋势、动量、MACD、震荡、波动和量能，突破放量确认后分级建仓。"

    def __init__(
        self,
        buy_threshold: Decimal = Decimal("0.25"),
        sell_threshold: Decimal = Decimal("-0.20"),
        min_factors: int = 4,
        weights: dict[str, Decimal] | None = None,
        require_momentum_confirmation: bool = True,
    ) -> None:
        self.buy_threshold = buy_threshold
        self.sell_threshold = sell_threshold
        # 至少多少个因子有效才出信号（防止数据不足时凭 1~2 个因子下注）
        self.min_factors = min_factors
        self.weights = weights or dict(_DEFAULT_WEIGHTS)
        self.require_momentum_confirmation = require_momentum_confirmation

    def describe(self) -> dict[str, object]:
        confirmation = (
            "买入需在近 5 期出现 60 期价格突破，且 5 期均量达到 20 期均量的 1.5 倍"
            if self.require_momentum_confirmation
            else "当前关闭突破放量确认"
        )
        return {
            **super().describe(),
            "rules": [
                f"综合分不低于 {self.buy_threshold} 时进入买入候选，持仓综合分不高于 {self.sell_threshold} 时触发卖出",
                confirmation,
                "买入信号按强度映射为 3% / 5% / 8% 目标仓位，AI 只能降低或否决",
                "现金不足时不买入，卖出继续由持仓信号、账户交易制度和市场规则决定",
            ],
        }

    def evaluate(self, klines: list[Kline]) -> tuple[Decimal | None, str]:
        """对单个标的算综合分。返回 (conviction, 可读理由)。

        conviction 为 None 表示有效因子不足，调用方应跳过该标的。
        """
        scores = [
            score_trend(klines),
            score_momentum(klines),
            score_macd(klines),
            score_oscillator(klines),
            score_volatility(klines),
            score_volume(klines),
        ]
        valid = [s for s in scores if s.score is not None]
        if len(valid) < self.min_factors:
            return None, f"有效因子仅 {len(valid)} 个，低于门限 {self.min_factors}"

        # 按实际参与的因子重新归一化权重，避免缺失因子稀释总分
        total_weight = sum((self.weights.get(s.name, _ZERO) for s in valid), _ZERO)
        if total_weight <= 0:
            return None, "因子权重配置异常"

        conviction = (
            sum((s.score * self.weights.get(s.name, _ZERO) for s in valid), _ZERO) / total_weight
        )
        conviction = _clamp(conviction).quantize(Decimal("0.0001"))

        detail = "；".join(f"{s.name}={s.score}（{s.detail}）" for s in valid)
        return conviction, f"综合分={conviction}｜{detail}"

    def generate_signals(self, context: StrategyContext) -> list[Signal]:
        held = {s for s, q in context.current_positions.items() if q > 0}
        buys: list[tuple[Decimal, Signal]] = []
        signals: list[Signal] = []

        for sec in context.universe:
            if sec.symbol not in held and not context.can_buy(sec.symbol):
                continue
            klines = context.klines.get(sec.symbol, [])
            if not klines:
                continue
            conviction, reason = self.evaluate(klines)
            if conviction is None:
                continue

            in_position = sec.symbol in held
            if in_position and conviction <= self.sell_threshold:
                signals.append(
                    self._signal(
                        context,
                        sec.symbol,
                        OrderSide.SELL,
                        abs(conviction),
                        f"多因子转空：{reason}",
                        klines,
                    )
                )
            elif not in_position and conviction >= self.buy_threshold:
                confirmed, confirmation = momentum_confirmed(klines)
                if self.require_momentum_confirmation and not confirmed:
                    continue
                buys.append(
                    (
                        conviction,
                        self._signal(
                            context,
                            sec.symbol,
                            OrderSide.BUY,
                            conviction,
                            f"多因子看多：{reason}｜动量确认：{confirmation}",
                            klines,
                        ),
                    )
                )

        # 买入候选按综合分降序，只取剩余可用持仓数（择优而非先到先得）
        slots = max(context.max_holdings - len(held), 0)
        buys.sort(key=lambda x: x[0], reverse=True)
        signals.extend(sig for _, sig in buys[:slots])
        return signals

    def _signal(
        self,
        context: StrategyContext,
        symbol: str,
        side: OrderSide,
        strength: Decimal,
        reason: str,
        klines: list[Kline],
    ) -> Signal:
        return Signal(
            trace_id=f"{context.trace_id}-{symbol}",
            symbol=symbol,
            side=side,
            strength=strength,
            reason=reason,
            strategy_version=self.version,
            data_version=klines[-1].data_version,
            ts=context.ts,
        )
