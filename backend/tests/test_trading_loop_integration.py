# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""交易闭环集成测试：multi_factor 策略 + 真实撮合链路（离线，确定性）。

覆盖 tick() 的完整链路：状态机 -> 行情 -> 策略信号 -> 风控 -> 委托 -> 模拟撮合
-> 成交去重记账 -> 落库。用假行情源保证可复现（不依赖真实盘口与网络）。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from common.enums import Board, SecurityStatus, SystemState
from common.models import Kline, Position, Quote, Security
from engine.dal.sql import (
    SqlAuditRepository,
    SqlLedgerRepository,
    SqlOrderRepository,
    SqlReconciliationRepository,
    SqlRuntimeStateRepository,
)
from engine.dao.models import Base
from engine.domain.intent.builder import IntentBuilder
from engine.domain.ledger.book import Ledger
from engine.domain.order.manager import OrderManager
from engine.domain.risk.engine import RiskEngine
from engine.domain.strategy.multi_factor import MultiFactorStrategy
from engine.engine_app import TradingEngine
from engine.gateway.sim import SimBrokerAdapter
from engine.orchestration.calendar_state_machine import CalendarStateMachine
from engine.orchestration.trading_loop import TradingLoop
from pkg.trading_calendar import TradingCalendar

# 交易日 + 连续竞价时点（下午盘），保证状态机进入可下单时段
TRADE_DAY = date(2026, 9, 21)
PM_TS = datetime(2026, 9, 21, 13, 30, 0)

SYMBOL = "600176.SH"


@pytest.fixture
def sf():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


def _security(symbol: str = SYMBOL) -> Security:
    return Security(
        symbol=symbol,
        board=Board.MAIN_SH,
        status=SecurityStatus.NORMAL,
        price_tick=Decimal("0.01"),
        lot_size=100,
        industry="materials",
    )


def _uptrend_klines(symbol: str = SYMBOL, n: int = 80) -> list[Kline]:
    """构造稳定上涨日线，使多因子综合分显著高于买入门限。"""
    out: list[Kline] = []
    for i in range(n):
        close = Decimal("20") + Decimal("0.25") * i
        out.append(
            Kline(
                symbol=symbol,
                ts=datetime(2026, 1, 1) + timedelta(days=i),
                freq="1d",
                open=close,
                high=close,
                low=close * Decimal("0.99"),
                close=close,
                volume=Decimal("4000000") if i >= n - 5 else Decimal("1000000"),
                data_version=f"d{i}",
            )
        )
    return out


def _downtrend_klines(symbol: str = SYMBOL, n: int = 80) -> list[Kline]:
    """构造稳定下跌日线，使已有持仓产生卖出信号。"""
    out: list[Kline] = []
    for i in range(n):
        close = Decimal("60") - Decimal("0.4") * i
        out.append(
            Kline(
                symbol=symbol,
                ts=datetime(2026, 1, 1) + timedelta(days=i),
                freq="1d",
                open=close,
                high=close * Decimal("1.01"),
                low=close * Decimal("0.99"),
                close=close,
                volume=Decimal("1000000"),
                data_version=f"down-{i}",
            )
        )
    return out


class _FakeFeed:
    """假行情源：实时报价时间戳跟随传入的 now，保证不被判 stale。"""

    def __init__(self, symbol: str, price: Decimal, klines: list[Kline]) -> None:
        self._symbol = symbol
        self._price = price
        self._klines = klines
        self.ts = PM_TS

    def get_realtime(self, symbol: str) -> Quote | None:
        if symbol != self._symbol:
            return None
        return Quote(
            symbol=symbol,
            ts=self.ts,
            price=self._price,
            prev_close=self._price * Decimal("0.99"),
            volume=Decimal("3000000"),
            source="fake",
        )

    def get_kline(self, symbol, freq, start, end) -> list[Kline]:
        return self._klines if symbol == self._symbol else []


def _build_loop(sf, feed) -> tuple[TradingLoop, SqlOrderRepository, Ledger, SqlAuditRepository]:
    account_id = "it-acc"
    order_repo = SqlOrderRepository(sf)
    ledger_repo = SqlLedgerRepository(sf)
    audit_repo = SqlAuditRepository(sf)

    ledger = Ledger(account_id, ledger_repo)
    ledger.init_account(Decimal("100000"))

    broker = SimBrokerAdapter(account_id, order_repo, ledger)
    order_mgr = OrderManager(account_id, order_repo, ledger, broker)
    engine = TradingEngine(
        account_id,
        ledger,
        RiskEngine(),
        order_mgr,
        order_repo,
        IntentBuilder(),
        audit_repo=audit_repo,
    )
    calendar = TradingCalendar({TRADE_DAY})
    loop = TradingLoop(
        account_id=account_id,
        engine=engine,
        broker=broker,
        feed=feed,
        state_machine=CalendarStateMachine(calendar),
        strategy=MultiFactorStrategy(),
        universe=[_security()],
        order_repo=order_repo,
        ledger=ledger,
        runtime_repo=SqlRuntimeStateRepository(sf),
        reconciliation_repo=SqlReconciliationRepository(sf),
        decision_interval_sec=0,  # 测试中不做决策频率节流
    )
    return loop, order_repo, ledger, audit_repo


def test_tick_produces_order_and_fill_end_to_end(sf):
    """上涨行情下应走完 信号->委托->成交->记账，并落库可被 api 读取。"""
    feed = _FakeFeed(SYMBOL, Decimal("40.00"), _uptrend_klines())
    loop, order_repo, ledger, audit_repo = _build_loop(sf, feed)

    summary = loop.tick(PM_TS)

    assert summary["state"] == SystemState.CONTINUOUS_PM.value
    assert summary["quotes"] == 1
    assert summary["signals"] >= 1
    assert summary["orders"] >= 1
    assert summary["fills"] >= 1

    orders = order_repo.list_all_orders("it-acc")
    trades = order_repo.list_trades("it-acc")
    assert len(orders) >= 1
    assert len(trades) >= 1
    assert orders[0]["symbol"] == SYMBOL
    assert orders[0]["side"] == "BUY"

    # 决策与风控均留痕（可追溯）
    assert len(audit_repo.list_decisions()) >= 1
    assert len(audit_repo.list_risk_records()) >= 1


def test_fill_respects_t1_and_lot_size(sf):
    """成交后：持仓可卖为 0（T+1）、数量为 100 整数倍、现金减少。"""
    feed = _FakeFeed(SYMBOL, Decimal("40.00"), _uptrend_klines())
    loop, _order_repo, ledger, _audit = _build_loop(sf, feed)

    loop.tick(PM_TS)

    positions = ledger.positions()
    assert len(positions) == 1
    pos = positions[0]
    assert pos.total_qty > 0
    assert pos.total_qty % 100 == 0  # A 股申报单位
    assert pos.sellable_qty == 0  # 当日买入次日才可卖
    assert ledger.available_cash() < Decimal("100000")


def test_second_tick_does_not_rebuy_held_symbol(sf):
    """已持仓标的不重复买入（避免同一信号反复开仓）。"""
    feed = _FakeFeed(SYMBOL, Decimal("40.00"), _uptrend_klines())
    loop, order_repo, _ledger, _audit = _build_loop(sf, feed)

    loop.tick(PM_TS)
    first_count = len(order_repo.list_all_orders("it-acc"))

    feed.ts = PM_TS + timedelta(minutes=10)
    second = loop.tick(PM_TS + timedelta(minutes=10))

    assert second["orders"] == 0
    assert len(order_repo.list_all_orders("it-acc")) == first_count


def test_insufficient_cash_does_not_generate_buy_or_order(sf):
    """现金不足一手本金与手续费时，策略层即不产生买入信号。"""
    feed = _FakeFeed(SYMBOL, Decimal("40.00"), _uptrend_klines())
    loop, order_repo, ledger, _audit = _build_loop(sf, feed)
    account = ledger._repo.load_account("it-acc")
    account["available_cash"] = Decimal("0.0005")
    ledger._repo.save_account("it-acc", account)

    summary = loop.tick(PM_TS)

    assert summary["signals"] == 0
    assert summary["orders"] == 0
    assert summary["fills"] == 0
    assert order_repo.list_all_orders("it-acc") == []


def test_insufficient_cash_still_executes_sell(sf):
    """现金不足只关闭买入，已有可卖持仓仍按策略卖出并回笼现金。"""
    feed = _FakeFeed(SYMBOL, Decimal("28.00"), _downtrend_klines())
    loop, order_repo, ledger, _audit = _build_loop(sf, feed)
    account = ledger._repo.load_account("it-acc")
    account["available_cash"] = Decimal("0.0005")
    ledger._repo.save_account("it-acc", account)
    ledger._repo.save_position(
        "it-acc",
        Position(
            symbol=SYMBOL,
            total_qty=100,
            sellable_qty=100,
            avg_cost=Decimal("40.00"),
            market_price=Decimal("28.00"),
        ),
    )

    summary = loop.tick(PM_TS)

    assert summary["signals"] == 1
    assert summary["orders"] == 1
    assert summary["fills"] == 1
    assert order_repo.list_all_orders("it-acc")[0]["side"] == "SELL"
    assert ledger.position(SYMBOL).total_qty == 0
    assert ledger.available_cash() > Decimal("0.0005")


def test_stale_quote_blocks_new_orders(sf):
    """行情过期（stale）必须拒新单——防止按旧价下单。"""
    feed = _FakeFeed(SYMBOL, Decimal("40.00"), _uptrend_klines())
    # 报价时间远早于 now，超过 stale 阈值
    feed.ts = PM_TS - timedelta(hours=2)
    loop, order_repo, _ledger, _audit = _build_loop(sf, feed)

    summary = loop.tick(PM_TS)

    assert summary["quotes"] == 1
    assert summary["signals"] == 0  # stale 标的被排除在可交易集合外
    assert summary["orders"] == 0
    assert order_repo.list_all_orders("it-acc") == []


def test_non_trading_day_does_not_collect_or_order(sf):
    """非交易日进入 MAINTENANCE：不采集、不报单。"""
    feed = _FakeFeed(SYMBOL, Decimal("40.00"), _uptrend_klines())
    loop, order_repo, _ledger, _audit = _build_loop(sf, feed)

    # 2026-09-20 为周日（日历只含 TRADE_DAY）
    summary = loop.tick(datetime(2026, 9, 20, 13, 30))

    assert summary["state"] == SystemState.MAINTENANCE.value
    assert summary["quotes"] == 0
    assert summary["orders"] == 0
    assert order_repo.list_all_orders("it-acc") == []


def test_lunch_break_collects_but_does_not_order(sf):
    """午休时段：仍采集行情与估值，但不下单。"""
    feed = _FakeFeed(SYMBOL, Decimal("40.00"), _uptrend_klines())
    lunch = datetime(2026, 9, 21, 12, 0, 0)
    feed.ts = lunch
    loop, order_repo, _ledger, _audit = _build_loop(sf, feed)

    summary = loop.tick(lunch)

    assert summary["state"] == SystemState.LUNCH.value
    assert summary["quotes"] == 1  # 采集继续
    assert summary["orders"] == 0  # 但不报单
    assert order_repo.list_all_orders("it-acc") == []


def test_downtrend_generates_no_buy(sf):
    """下跌行情综合分为负，不应买入。"""
    feed = _FakeFeed(SYMBOL, Decimal("28.00"), _downtrend_klines())
    loop, order_repo, _ledger, _audit = _build_loop(sf, feed)

    summary = loop.tick(PM_TS)

    assert summary["orders"] == 0
    assert order_repo.list_all_orders("it-acc") == []


def test_warmup_seeds_daily_klines(sf):
    """预热必须加载真实日线；否则只有秒级快照会导致指标无意义、永不触发。"""
    feed = _FakeFeed(SYMBOL, Decimal("40.00"), _uptrend_klines(n=64))
    loop, _order_repo, _ledger, _audit = _build_loop(sf, feed)

    loaded = loop.warmup(TRADE_DAY)

    assert loaded[SYMBOL] == 64
    series = loop._history.series(SYMBOL)
    assert len(series) == 64
    assert {k.freq for k in series} == {"1d"}


def test_post_close_reconciliation_is_clean_and_idempotent(sf):
    """盘后自动生成一次账户级对账结果；重复 tick 不重复插入。"""
    feed = _FakeFeed(SYMBOL, Decimal("40.00"), _uptrend_klines())
    loop, _order_repo, _ledger, _audit = _build_loop(sf, feed)
    loop.tick(PM_TS)

    post_close = datetime(2026, 9, 21, 15, 10)
    first = loop.tick(post_close)
    second = loop.tick(post_close + timedelta(minutes=5))
    latest = SqlReconciliationRepository(sf).latest_result("it-acc")

    assert first["reconciled"] is True
    assert first["reconciliation_clean"] is True
    assert second["reconciled"] is False
    assert latest["trade_date"] == TRADE_DAY
    assert latest["unexplained_diff_count"] == 0
