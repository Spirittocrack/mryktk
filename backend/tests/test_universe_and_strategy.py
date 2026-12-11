"""股票池筛选与多因子策略测试（离线，不打网络）。"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

from common.enums import Board, OrderSide, SecurityStatus
from common.models import Kline, Security
from engine.domain.market.eastmoney import MarketListRow
from engine.domain.market.universe import (
    UniverseFilter,
    board_of,
    build_dynamic_universe,
    to_security,
)
from engine.domain.strategy.base import StrategyContext
from engine.domain.strategy.multi_factor import MultiFactorStrategy, momentum_confirmed
from engine.domain.strategy.registry import get_registry


def _row(
    symbol="600000.SH",
    name="浦发银行",
    price="9.02",
    amount="500000000",
    total_mv="200000000000",
    turnover="1.5",
    industry="银行",
) -> MarketListRow:
    return MarketListRow(
        symbol=symbol,
        name=name,
        price=Decimal(price) if price else None,
        change_pct=Decimal("1.0"),
        volume=Decimal("1000000"),
        amount=Decimal(amount) if amount else None,
        turnover_rate=Decimal(turnover) if turnover else None,
        total_mv=Decimal(total_mv) if total_mv else None,
        circ_mv=Decimal(total_mv) if total_mv else None,
        industry=industry,
    )


# ---------- 板块推断 ----------


def test_board_of_by_code_prefix():
    assert board_of("600000.SH") is Board.MAIN_SH
    assert board_of("601398.SH") is Board.MAIN_SH
    assert board_of("000001.SZ") is Board.MAIN_SZ
    assert board_of("002185.SZ") is Board.MAIN_SZ
    assert board_of("300308.SZ") is Board.CHINEXT
    assert board_of("301000.SZ") is Board.CHINEXT
    assert board_of("688825.SH") is Board.STAR


def test_to_security_defaults():
    sec = to_security(_row())
    assert sec.symbol == "600000.SH"
    assert sec.name == "浦发银行"
    assert sec.lot_size == 100
    assert sec.price_tick == Decimal("0.01")
    assert sec.status is SecurityStatus.NORMAL
    assert sec.industry == "银行"


# ---------- 筛选规则 ----------


def test_filter_accepts_normal_stock():
    ok, reason = UniverseFilter().accepts(_row())
    assert ok is True
    assert reason == ""


def test_filter_excludes_st_and_delisting():
    flt = UniverseFilter()
    assert flt.accepts(_row(name="ST长虹"))[1] == "risk_warning"
    assert flt.accepts(_row(name="*ST辅仁"))[1] == "risk_warning"
    assert flt.accepts(_row(name="退市海润"))[1] == "risk_warning"


def test_filter_can_allow_st_when_configured():
    flt = UniverseFilter(exclude_st=False)
    assert flt.accepts(_row(name="ST长虹"))[0] is True


def test_filter_excludes_star_by_default():
    """科创板申报单位 200 股且有准入门槛，与 MVP 的 100 股口径不符。"""
    flt = UniverseFilter()
    assert flt.accepts(_row(symbol="688825.SH"))[1] == "star_excluded"
    assert UniverseFilter(allow_star=True).accepts(_row(symbol="688825.SH"))[0] is True


def test_filter_chinext_toggle():
    assert UniverseFilter().accepts(_row(symbol="300308.SZ"))[0] is True
    assert (
        UniverseFilter(allow_chinext=False).accepts(_row(symbol="300308.SZ"))[1]
        == "chinext_excluded"
    )


def test_filter_rejects_missing_price():
    """停牌（无价）不可交易。"""
    assert UniverseFilter().accepts(_row(price=None))[1] == "no_price"


def test_filter_liquidity_threshold():
    flt = UniverseFilter(min_amount=Decimal("100000000"))
    assert flt.accepts(_row(amount="50000000"))[1] == "amount_below_min"
    assert flt.accepts(_row(amount="100000000"))[0] is True  # 边界含等号


def test_filter_market_cap_bounds():
    flt = UniverseFilter(min_total_mv=Decimal("5000000000"), max_total_mv=Decimal("100000000000"))
    assert flt.accepts(_row(total_mv="1000000000"))[1] == "mktcap_below_min"
    assert flt.accepts(_row(total_mv="200000000000"))[1] == "mktcap_above_max"
    assert flt.accepts(_row(total_mv="50000000000"))[0] is True


def test_filter_turnover_bounds():
    flt = UniverseFilter(min_turnover=Decimal("0.5"), max_turnover=Decimal("25"))
    assert flt.accepts(_row(turnover="0.1"))[1] == "turnover_below_min"
    assert flt.accepts(_row(turnover="40"))[1] == "turnover_above_max"
    assert flt.accepts(_row(turnover="5"))[0] is True


def test_filter_from_config_parses_yaml_shape():
    flt = UniverseFilter.from_config(
        {
            "top_n": 15,
            "min_amount": 200000000,
            "min_total_mv": 8000000000,
            "max_turnover": 30,
            "exclude_st": False,
            "allow_star": True,
        }
    )
    assert flt.top_n == 15
    assert flt.min_amount == Decimal("200000000")
    assert flt.max_turnover == Decimal("30")
    assert flt.exclude_st is False
    assert flt.allow_star is True
    # 未提供项用默认值
    assert flt.allow_chinext is True


def test_filter_from_empty_config_uses_defaults():
    flt = UniverseFilter.from_config({})
    assert flt.top_n == 30
    assert flt.exclude_st is True


# ---------- 动态股票池构建 ----------


class _FakeSource:
    """假数据源：返回固定列表，不打网络。"""

    def __init__(self, rows: list[MarketListRow]) -> None:
        self._rows = rows
        self.calls = 0

    def list_market(self, page_size=100, sort_field="f6", pages=1):
        self.calls += 1
        return self._rows

    def close(self) -> None:
        """与真实源接口一致（runner 在 finally 中调用）。"""

    def search(self, keyword, limit=3):
        return []


def test_build_dynamic_universe_applies_filter_and_top_n():
    rows = [
        _row(symbol="600000.SH", name="浦发银行"),
        _row(symbol="688825.SH", name="长鑫科技"),  # 科创板，排除
        _row(symbol="000521.SZ", name="ST长虹"),  # ST，排除
        _row(symbol="300308.SZ", name="中际旭创"),
        _row(symbol="601398.SH", name="工商银行"),
    ]
    picked = build_dynamic_universe(_FakeSource(rows), UniverseFilter(top_n=2))
    assert [s.symbol for s in picked] == ["600000.SH", "300308.SZ"]


def test_build_dynamic_universe_empty_source_returns_empty():
    """数据源不可用返回空，由 runner 回退静态池。"""
    assert build_dynamic_universe(_FakeSource([]), UniverseFilter()) == []


# ---------- 多因子策略 ----------


def _klines(
    closes: list[str],
    symbol="600000.SH",
    volumes: list[str] | None = None,
    flat_ohlc: bool = False,
) -> list[Kline]:
    out: list[Kline] = []
    for i, c in enumerate(closes):
        price = Decimal(c)
        out.append(
            Kline(
                symbol=symbol,
                ts=datetime(2026, 1, 1) + timedelta(days=i),
                freq="1d",
                open=price,
                high=price if flat_ohlc else price * Decimal("1.01"),
                low=price if flat_ohlc else price * Decimal("0.99"),
                close=price,
                volume=Decimal(volumes[i]) if volumes else Decimal("1000000"),
                data_version=f"v{i}",
            )
        )
    return out


def _sec(symbol="600000.SH") -> Security:
    return Security(
        symbol=symbol,
        board=board_of(symbol),
        status=SecurityStatus.NORMAL,
        price_tick=Decimal("0.01"),
        lot_size=100,
        industry="test",
    )


def test_strategy_registered():
    strategy = get_registry().get("multi_factor")
    assert strategy is not None
    assert strategy.name == "multi_factor"
    # 首版策略仍可用（可配置切换，不破坏兼容）
    assert get_registry().get("trend_rs") is not None


def test_evaluate_insufficient_factors_returns_none():
    """数据太短时有效因子不足，不得凭 1~2 个因子下注。"""
    conviction, reason = MultiFactorStrategy().evaluate(_klines(["10", "11", "12"]))
    assert conviction is None
    assert "有效因子" in reason


def test_evaluate_uptrend_is_bullish():
    closes = [str(Decimal("10") + Decimal("0.1") * i) for i in range(80)]
    conviction, reason = MultiFactorStrategy().evaluate(_klines(closes))
    assert conviction is not None
    assert conviction > 0
    assert "综合分" in reason


def test_evaluate_downtrend_is_bearish():
    closes = [str(Decimal("30") - Decimal("0.2") * i) for i in range(80)]
    conviction, _ = MultiFactorStrategy().evaluate(_klines(closes))
    assert conviction is not None
    assert conviction < 0


def test_evaluate_conviction_within_bounds():
    """综合分必须落在 [-1,1]。"""
    for closes in (
        [str(Decimal("1") + Decimal("5") * i) for i in range(80)],  # 暴涨
        [str(max(Decimal("1"), Decimal("500") - Decimal("6") * i)) for i in range(80)],
    ):
        conviction, _ = MultiFactorStrategy().evaluate(_klines(closes))
        assert conviction is not None
        assert Decimal("-1") <= conviction <= Decimal("1")


def test_evaluate_reason_scores_are_quantized():
    """因子分须量化到 4 位，否则 reason 里出现 28 位小数无法阅读。"""
    closes = [str(Decimal("10") + Decimal("0.1") * i) for i in range(80)]
    _, reason = MultiFactorStrategy().evaluate(_klines(closes))
    # reason 形如 "综合分=X｜trend=Y（…）；momentum=Z（…）"
    for token in reason.replace("｜", "；").split("；"):
        if "=" not in token:
            continue
        value = token.split("=", 1)[1].split("（")[0].strip()
        if "." in value:
            assert len(value.split(".")[1]) <= 4, f"未量化: {token}"


def test_generate_signals_respects_max_holdings():
    """买入候选按综合分择优，且不超过剩余可用持仓数。"""
    strategy = MultiFactorStrategy(require_momentum_confirmation=False)
    symbols = [f"60000{i}.SH" for i in range(5)]
    klines = {
        # 斜率递增 -> 综合分递增，便于验证排序择优
        s: _klines(
            [str(Decimal("10") + Decimal("0.05") * (i + 1) * j) for j in range(80)],
            symbol=s,
        )
        for i, s in enumerate(symbols)
    }
    ctx = StrategyContext(
        ts=datetime(2026, 9, 21, 10, 0),
        trace_id="t1",
        universe=[_sec(s) for s in symbols],
        klines=klines,
        current_positions={},
        max_holdings=2,
    )
    signals = strategy.generate_signals(ctx)
    assert len(signals) <= 2
    assert all(s.side is OrderSide.BUY for s in signals)
    # 取的是综合分最高的两只
    strengths = [s.strength for s in signals]
    assert strengths == sorted(strengths, reverse=True)


def test_generate_signals_skips_buy_when_symbol_is_not_buyable():
    """现金闸门关闭时不生成买入信号。"""
    strategy = MultiFactorStrategy()
    closes = [str(Decimal("10") + Decimal("0.1") * i) for i in range(80)]
    ctx = StrategyContext(
        ts=datetime(2026, 9, 21, 10, 0),
        trace_id="cash-gate",
        universe=[_sec()],
        klines={"600000.SH": _klines(closes)},
        current_positions={},
        buyable_symbols=set(),
    )

    assert strategy.generate_signals(ctx) == []


def test_generate_signals_sells_held_on_bearish():
    strategy = MultiFactorStrategy()
    closes = [str(max(Decimal("1"), Decimal("40") - Decimal("0.4") * i)) for i in range(80)]
    ctx = StrategyContext(
        ts=datetime(2026, 9, 21, 10, 0),
        trace_id="t2",
        universe=[_sec()],
        klines={"600000.SH": _klines(closes)},
        current_positions={"600000.SH": 1000},
        max_holdings=5,
        buyable_symbols=set(),
    )
    signals = strategy.generate_signals(ctx)
    assert len(signals) == 1
    assert signals[0].side is OrderSide.SELL
    assert signals[0].strength > 0  # 强度取绝对值


def test_generate_signals_no_double_buy_when_held():
    """已持仓且看多时不重复买入。"""
    strategy = MultiFactorStrategy()
    closes = [str(Decimal("10") + Decimal("0.1") * i) for i in range(80)]
    ctx = StrategyContext(
        ts=datetime(2026, 9, 21, 10, 0),
        trace_id="t3",
        universe=[_sec()],
        klines={"600000.SH": _klines(closes)},
        current_positions={"600000.SH": 1000},
        max_holdings=5,
    )
    assert strategy.generate_signals(ctx) == []


def test_generate_signals_empty_klines_skipped():
    strategy = MultiFactorStrategy()
    ctx = StrategyContext(
        ts=datetime(2026, 9, 21, 10, 0),
        trace_id="t4",
        universe=[_sec()],
        klines={},
        current_positions={},
        max_holdings=5,
    )
    assert strategy.generate_signals(ctx) == []


def test_signal_carries_traceability_fields():
    """决策可追溯：trace_id / strategy_version / data_version 必须带上。"""
    strategy = MultiFactorStrategy(require_momentum_confirmation=False)
    closes = [str(Decimal("10") + Decimal("0.1") * i) for i in range(80)]
    ctx = StrategyContext(
        ts=datetime(2026, 9, 21, 10, 0),
        trace_id="rt-20260921",
        universe=[_sec()],
        klines={"600000.SH": _klines(closes)},
        current_positions={},
        max_holdings=5,
    )
    sig = strategy.generate_signals(ctx)[0]
    assert sig.trace_id == "rt-20260921-600000.SH"
    assert sig.strategy_version == strategy.version
    assert sig.data_version == "v79"
    assert sig.reason


def test_buy_requires_breakout_and_volume_confirmation():
    closes = [str(Decimal("10") + Decimal("0.1") * i) for i in range(80)]
    closes[-1] = "20"
    normal_volume = ["1000000"] * 80
    confirmed_volume = normal_volume[:-5] + ["3000000"] * 5

    assert momentum_confirmed(_klines(closes, volumes=normal_volume))[0] is False
    confirmed, detail = momentum_confirmed(
        _klines(closes, volumes=confirmed_volume, flat_ohlc=True)
    )
    assert confirmed is True
    assert "60期突破=是" in detail


def test_momentum_confirmation_handles_minimum_window():
    closes = [str(Decimal("10") + Decimal("0.1") * i) for i in range(61)]
    confirmed, _ = momentum_confirmed(_klines(closes))
    assert confirmed is False


def test_unconfirmed_bullish_candidate_is_not_bought():
    closes = [str(Decimal("10") + Decimal("0.1") * i) for i in range(80)]
    ctx = StrategyContext(
        ts=datetime(2026, 9, 21, 10, 0),
        trace_id="unconfirmed",
        universe=[_sec()],
        klines={"600000.SH": _klines(closes)},
        current_positions={},
    )

    assert MultiFactorStrategy().generate_signals(ctx) == []


# ---------- 股票池兜底链路 ----------


def test_load_universe_prefers_persisted_over_static(monkeypatch):
    """动态取数失败时优先复用已落库股票池，而非骤缩到静态 6 只。

    回归防护：免费源限频是常态，直接退回硬编码静态列表会让池子从 30 只缩到 6 只。
    """
    from engine import runner

    persisted = [_sec("600036.SH"), _sec("300750.SZ"), _sec("601318.SH")]

    class _Repo:
        def list_securities(self):
            return persisted

    monkeypatch.setattr(runner, "app_config", lambda: {"universe_builder": {"mode": "dynamic"}})
    monkeypatch.setattr(runner, "build_dynamic_universe", lambda *a, **k: [])
    monkeypatch.setattr(runner, "EastmoneyMarketSource", lambda: _FakeSource([]))

    got = runner.load_universe(_Repo())
    assert [s.symbol for s in got] == [s.symbol for s in persisted]


def test_backfill_security_names_updates_legacy_rows(monkeypatch):
    """升级前证券记录名称为空时，在引擎启动阶段补齐并持久化。"""
    from engine import runner
    from engine.domain.market.eastmoney import SearchHit

    securities = [_sec("600036.SH")]

    class _NamedSource(_FakeSource):
        def search(self, keyword, limit=3):
            return [SearchHit(symbol="600036.SH", name="招商银行", market_label="沪A")]

    class _Repo:
        def list_securities(self):
            return securities

        def upsert_security(self, security):
            securities[0] = security

    monkeypatch.setattr(runner, "EastmoneyMarketSource", lambda: _NamedSource([]))

    assert runner.backfill_security_names(_Repo()) == 1
    assert securities[0].name == "招商银行"


def test_load_universe_enriches_persisted_security_name(monkeypatch):
    """动态列表失败时，历史证券名称可由代码搜索补齐。"""
    from engine import runner
    from engine.domain.market.eastmoney import SearchHit

    persisted = [_sec("600036.SH")]

    class _NamedSource(_FakeSource):
        def search(self, keyword, limit=3):
            return [SearchHit(symbol="600036.SH", name="招商银行", market_label="沪A")]

    class _Repo:
        def list_securities(self):
            return persisted

    monkeypatch.setattr(runner, "app_config", lambda: {"universe_builder": {"mode": "dynamic"}})
    monkeypatch.setattr(runner, "build_dynamic_universe", lambda *a, **k: [])
    monkeypatch.setattr(runner, "EastmoneyMarketSource", lambda: _NamedSource([]))

    got = runner.load_universe(_Repo())
    assert got[0].name == "招商银行"


def test_load_universe_falls_back_to_static_when_db_empty(monkeypatch):
    from engine import runner

    class _EmptyRepo:
        def list_securities(self):
            return []

    monkeypatch.setattr(
        runner,
        "app_config",
        lambda: {
            "universe_builder": {"mode": "dynamic"},
            "universe": [{"symbol": "600000.SH", "board": "MAIN_SH", "industry": "bank"}],
        },
    )
    monkeypatch.setattr(runner, "build_dynamic_universe", lambda *a, **k: [])
    monkeypatch.setattr(runner, "EastmoneyMarketSource", lambda: _FakeSource([]))

    got = runner.load_universe(_EmptyRepo())
    assert [s.symbol for s in got] == ["600000.SH"]


def test_load_universe_static_mode_skips_network(monkeypatch):
    """mode=static 时不应触发任何动态构建。"""
    from engine import runner

    called = []
    monkeypatch.setattr(
        runner,
        "app_config",
        lambda: {
            "universe_builder": {"mode": "static"},
            "universe": [{"symbol": "600519.SH", "name": "贵州茅台", "board": "MAIN_SH"}],
        },
    )
    monkeypatch.setattr(runner, "build_dynamic_universe", lambda *a, **k: called.append(1) or [])
    got = runner.load_universe(None)
    assert [s.symbol for s in got] == ["600519.SH"]
    assert got[0].name == "贵州茅台"
    assert called == []


def test_load_universe_uses_dynamic_when_available(monkeypatch):
    from engine import runner

    dynamic = [_sec("300308.SZ"), _sec("600176.SH")]
    monkeypatch.setattr(runner, "app_config", lambda: {"universe_builder": {"mode": "dynamic"}})
    monkeypatch.setattr(runner, "build_dynamic_universe", lambda *a, **k: dynamic)
    monkeypatch.setattr(runner, "EastmoneyMarketSource", lambda: _FakeSource([]))
    got = runner.load_universe(None)
    assert [s.symbol for s in got] == ["300308.SZ", "600176.SH"]


def test_t0_static_universe_uses_security_specific_rules(monkeypatch):
    from common.enums import SecurityType, TradingCycle
    from engine import runner

    monkeypatch.setattr(
        runner,
        "app_config",
        lambda: {
            "t0_universe": [
                {
                    "symbol": "118060.SH",
                    "name": "瑞可转债",
                    "board": "MAIN_SH",
                    "security_type": "CONVERTIBLE_BOND",
                    "trading_cycle": "T0",
                    "price_tick": "0.001",
                    "lot_size": 10,
                    "quantity_unit": "张",
                }
            ]
        },
    )
    security = runner.load_static_universe("t0_universe")[0]
    assert security.security_type == SecurityType.CONVERTIBLE_BOND
    assert security.trading_cycle == TradingCycle.T0
    assert security.price_tick == Decimal("0.001")
    assert security.lot_size == 10
    assert security.quantity_unit == "张"



def test_t0_universe_merges_persisted_t0_securities(monkeypatch):
    from common.enums import SecurityType, TradingCycle
    from engine import runner
    from pkg.accounts import account_profiles

    configured = {
        "symbol": "511010.SH",
        "name": "国债ETF国泰",
        "board": "MAIN_SH",
        "security_type": "BOND_ETF",
        "trading_cycle": "T0",
        "price_tick": "0.001",
        "lot_size": 100,
        "quantity_unit": "份",
    }
    persisted = Security(
        symbol="118060.SH",
        name="瑞可转债",
        board=Board.MAIN_SH,
        status=SecurityStatus.NORMAL,
        price_tick=Decimal("0.001"),
        lot_size=10,
        security_type=SecurityType.CONVERTIBLE_BOND,
        trading_cycle=TradingCycle.T0,
        quantity_unit="张",
    )

    class _Repo:
        def list_securities(self):
            return [persisted, _sec("600000.SH")]

    monkeypatch.setattr(runner, "app_config", lambda: {"t0_universe": [configured]})
    got = runner.load_universe(_Repo(), account_profiles()[TradingCycle.T0])

    assert {security.symbol for security in got} == {"511010.SH", "118060.SH"}
