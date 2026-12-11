# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""引擎交易循环（tech-spec §3.1 / §3.4-§3.10）。

把已实现的领域服务接成真正长驻的闭环：
交易日历状态机 tick -> 真实行情采集 -> 校验 -> 策略信号 -> 风控 -> 下单
  -> 模拟撮合 -> 成交回报去重记账 -> 落库（供 api 读取）

设计要点：
- 行情来自真实源（新浪/腾讯），经 validate 打 stale 标记；stale 行情拒新单。
- 启动时读取真实历史日线，盘中快照只更新当日 K 线，避免混用秒级与日线数据。
- 只在连续竞价时段（CONTINUOUS_AM/PM）撮合下单；其余时段只采集/对账（第一版不参与集合竞价）。
- 所有记录落 DB，api 进程据此读取，实现"engine 写、api 读"。
"""

from __future__ import annotations

from collections import defaultdict, deque
from datetime import date, datetime, timedelta
from decimal import Decimal

from common.enums import OrderSide, SecurityStatus, SystemState
from common.models import Kline, Quote, Security
from engine.dal.repositories import ReconciliationRepository, RuntimeStateRepository
from engine.domain.market.feed import FeedManager
from engine.domain.market.validate import validate_quote
from engine.domain.recon.reconciler import Reconciler
from engine.domain.strategy.base import Strategy, StrategyContext
from engine.engine_app import TradingEngine
from engine.gateway.sim import SimBrokerAdapter
from engine.orchestration.calendar_state_machine import (
    CalendarStateMachine,
    is_trading_window,
)
from pkg.logging import get_logger
from pkg.money import money

log = get_logger(__name__)


class QuoteHistory:
    """把历史日线与盘中最新价合并为同频序列，供策略计算指标。

    同一交易日内只更新最后一根日线，不把 15 秒行情快照混进日线序列，
    避免均线、突破与量能因子因频率混杂而失真。
    """

    def __init__(self, maxlen: int = 240) -> None:
        self._series: dict[str, deque[Kline]] = defaultdict(lambda: deque(maxlen=maxlen))

    def update_daily(self, quote: Quote) -> None:
        series = self._series[quote.symbol]
        current = Kline(
            symbol=quote.symbol,
            ts=quote.ts,
            freq="1d",
            open=quote.price,
            high=quote.price,
            low=quote.price,
            close=quote.price,
            volume=quote.volume,
            data_version=f"{quote.source or 'rt'}@{quote.ts.isoformat()}",
        )
        if series and series[-1].ts.date() == quote.ts.date():
            previous = series[-1]
            series[-1] = current.model_copy(
                update={
                    "open": previous.open,
                    "high": max(previous.high, quote.price),
                    "low": min(previous.low, quote.price),
                }
            )
            return
        series.append(current)

    def series(self, symbol: str) -> list[Kline]:
        return list(self._series.get(symbol, []))

    def as_dict(self) -> dict[str, list[Kline]]:
        return {sym: list(dq) for sym, dq in self._series.items()}

    def seed(self, symbol: str, klines: list[Kline]) -> None:
        """预热历史序列（接入历史数据源后使用）。"""
        self._series[symbol].extend(klines)


class TradingLoop:
    """交易循环编排。每个 tick 推进状态机并在交易时段执行一轮决策。"""

    def __init__(
        self,
        account_id: str,
        engine: TradingEngine,
        broker: SimBrokerAdapter,
        feed: FeedManager,
        state_machine: CalendarStateMachine,
        strategy: Strategy,
        universe: list[Security],
        order_repo,
        ledger,
        runtime_repo: RuntimeStateRepository | None = None,
        reconciliation_repo: ReconciliationRepository | None = None,
        control=None,
        stale_threshold_sec: int = 60,
        decision_interval_sec: int = 300,
    ) -> None:
        self.account_id = account_id
        self._engine = engine
        self._broker = broker
        self._feed = feed
        self._sm = state_machine
        self._strategy = strategy
        self._universe = {s.symbol: s for s in universe}
        self._order_repo = order_repo
        self._ledger = ledger
        self._runtime = runtime_repo
        self._reconciliation_repo = reconciliation_repo
        self._reconciler = Reconciler(ledger)
        self._control = control
        self._stale_threshold = stale_threshold_sec
        self._decision_interval = decision_interval_sec
        self._history = QuoteHistory()
        runtime = runtime_repo.load(account_id) if runtime_repo is not None else {}
        self._last_decision_at: datetime | None = runtime.get("last_decision_at")
        self._last_settled_date = runtime.get("last_settled_date")
        self._warmed = False

    # ---------- 历史预热 ----------

    def warmup(self, today: date, lookback_days: int = 90) -> dict[str, int]:
        """用真实历史日线预热策略序列。

        trend_rs 是日线选股策略（tech-spec §3.4），必须以真实日线计算均线与相对强弱；
        仅靠盘中实时快照累积的秒级序列无趋势含义，会导致永不触发信号。
        """
        start = today - timedelta(days=lookback_days)
        loaded: dict[str, int] = {}
        for symbol in self._universe:
            klines = self._feed.get_kline(symbol, "1d", start, today)
            if klines:
                self._history.seed(symbol, klines)
            loaded[symbol] = len(klines)
            log.info("warmup %s daily klines=%d", symbol, len(klines))
        self._warmed = True
        return loaded

    # ---------- 行情 ----------

    def collect_quotes(self, now: datetime) -> dict[str, Quote]:
        """采集全股票池实时行情并做校验（stale 标记）。"""
        quotes: dict[str, Quote] = {}
        for symbol in self._universe:
            raw = self._feed.get_realtime(symbol)
            if raw is None:
                log.warning("no quote available symbol=%s", symbol)
                continue
            quote = validate_quote(raw, now, self._stale_threshold)
            quotes[symbol] = quote
            self._history.update_daily(quote)
        return quotes

    # ---------- 单个 tick ----------

    def consume_control_commands(self) -> int:
        return self._control.consume_pending() if self._control is not None else 0

    def tick(self, now: datetime) -> dict:
        """推进一个 tick。返回本次动作摘要（便于日志与测试断言）。"""
        state = self._sm.tick(now)
        summary: dict = {"state": state.value, "quotes": 0, "signals": 0, "orders": 0, "fills": 0}

        summary["control_commands"] = self.consume_control_commands()

        today = now.date()
        if state == SystemState.MAINTENANCE:
            return summary  # 非交易日：不采集、不报单

        if state in (SystemState.POST_CLOSE, SystemState.FINAL_RECON):
            summary.update(self._run_reconciliation(today))
            return summary

        # 每个交易日按账户制度同步可卖数量；日期持久化，重启后不会重复处理。
        if self._last_settled_date != today:
            bought_today: dict[str, int] = {}
            for fill in self._order_repo.list_trades(self.account_id):
                if fill.trade_date == today and fill.side == OrderSide.BUY:
                    bought_today[fill.symbol] = bought_today.get(fill.symbol, 0) + fill.qty
            self._ledger.settle_t1(bought_today)
            self._last_settled_date = today
            if self._runtime is not None:
                self._runtime.set_last_settled_date(self.account_id, today)
            summary["settled_t1"] = True

        # 首次进入交易时段前用真实历史日线预热策略序列
        if not self._warmed:
            self.warmup(today)
            summary["warmed"] = True

        quotes = self.collect_quotes(now)
        summary["quotes"] = len(quotes)
        if not quotes:
            return summary

        # 用最新价更新持仓估值（净资产/浮盈实时反映）
        self._ledger.mark_prices({s: q.price for s, q in quotes.items() if not q.stale})
        # 把行情注入模拟撮合（撮合用当时可交易价格口径）
        self._broker.set_market(
            quotes,
            self._universe,
            {s: (q.prev_close or q.price) for s, q in quotes.items()},
        )

        # 仅连续竞价时段做交易决策
        if not is_trading_window(state):
            return summary
        summary["fills"] += self._settle_open_orders(today)
        if not self._due_for_decision(now):
            return summary
        self._last_decision_at = now
        if self._runtime is not None:
            self._runtime.set_last_decision_at(self.account_id, now)

        signals = self._generate_signals(now, quotes)
        summary["signals"] = len(signals)

        for sig in signals:
            sec = self._universe.get(sig.symbol)
            quote = quotes.get(sig.symbol)
            if sec is None or quote is None:
                continue
            coid = self._engine.process_signal(
                sig,
                sec,
                quote,
                quote.prev_close or quote.price,
                today,
                ai=None,
                market_stale=quote.stale,
            )
            if not coid:
                continue
            summary["orders"] += 1
            if self._settle_order(coid, today):
                summary["fills"] += 1
        return summary

    def _run_reconciliation(self, trade_date: date) -> dict[str, object]:
        """盘后按账户执行一次幂等对账，并把结果持久化供 API 查询。"""
        if self._reconciliation_repo is None:
            return {"reconciled": False}
        latest = self._reconciliation_repo.latest_result(self.account_id)
        if latest is not None and latest["trade_date"] == trade_date:
            return {
                "reconciled": False,
                "reconciliation_clean": latest["unexplained_diff_count"] == 0,
            }
        settlement = self._broker.query_settlement(trade_date)
        result = self._reconciler.reconcile(settlement)
        self._reconciliation_repo.save_result(
            self.account_id,
            trade_date,
            result.diffs,
            result.unexplained_diff_count,
        )
        log.info(
            "reconciliation done account_id=%s trade_date=%s unexplained=%d",
            self.account_id,
            trade_date.isoformat(),
            result.unexplained_diff_count,
        )
        return {
            "reconciled": True,
            "reconciliation_clean": result.is_clean,
        }

    def _settle_open_orders(self, trade_date: date) -> int:
        """继续撮合重启前留下的未完成委托。"""
        fills = 0
        for order in self._order_repo.list_open_orders(self.account_id):
            if self._settle_order(order["client_order_id"], trade_date):
                fills += 1
        return fills

    def _due_for_decision(self, now: datetime) -> bool:
        """决策频率控制（默认 5min，避免高频与免费源限频）。"""
        if self._last_decision_at is None:
            return True
        return (now - self._last_decision_at).total_seconds() >= self._decision_interval

    def _generate_signals(self, now: datetime, quotes: dict[str, Quote]) -> list:
        """跑策略产生信号（仅用非 stale 行情的标的）。"""
        tradable = [
            self._universe[s]
            for s, q in quotes.items()
            if not q.stale and self._universe[s].status == SecurityStatus.NORMAL
        ]
        buy_allowed = self._control is None or self._control.new_orders_allowed
        ctx = StrategyContext(
            ts=now,
            trace_id=f"rt-{now.strftime('%Y%m%d%H%M%S')}",
            universe=tradable,
            klines=self._history.as_dict(),
            current_positions={p.symbol: p.total_qty for p in self._ledger.positions()},
            buyable_symbols=(
                {
                    sec.symbol
                    for sec in tradable
                    if self._engine.can_buy(sec, quotes[sec.symbol], now.date())
                }
                if buy_allowed
                else set()
            ),
        )
        try:
            return self._strategy.generate_signals(ctx)
        except Exception as exc:  # 策略异常不得影响风控与主循环
            log.warning("strategy failed err=%s", exc)
            return []

    def _settle_order(self, client_order_id: str, trade_date) -> bool:
        """对已下委托做一次模拟撮合并记账（含费用按生效日期计算）。"""
        order = self._order_repo.get_order(client_order_id)
        if order is None or not order.get("broker_order_id"):
            return False
        fill = self._broker.match(order["broker_order_id"], Decimal("1"))
        if fill is None:
            return False
        amount = money(fill.price * Decimal(fill.qty))
        fee = self._ledger.estimate_fee(fill.side, amount, trade_date)
        fill = fill.model_copy(update={"fee": fee})
        return self._engine.on_fill(fill)
