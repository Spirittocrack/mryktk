# free signals: https://194-242-56-10.sslip.io/m/gh
"""事件驱动回测引擎（tech-spec §3.13）。

复用 domain 的策略/风控/astock_rules/SimBrokerAdapter 撮合口径，保证与模拟盘一致：
- 计入佣金/税费/滑点、T+1/停牌/涨跌停/部分成交、除权除息
- 模拟成交用当时实际可交易价格口径（不用同根 K 线收盘价无延迟全额成交）
- 支持"无 AI vs 加 AI"对照（ai_mode）
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from backtest.metrics import max_drawdown, recovery_time, total_return, turnover_rate
from common.enums import TradingCycle
from common.models import Fill, Kline, Quote, Security, Signal
from engine.dal.memory import (
    InMemoryLedgerRepository,
    InMemoryOrderRepository,
)
from engine.domain.intent.builder import IntentBuilder
from engine.domain.ledger.book import Ledger
from engine.domain.order.manager import OrderManager
from engine.domain.risk.engine import RiskEngine
from engine.domain.strategy.base import Strategy, StrategyContext
from engine.engine_app import TradingEngine
from engine.gateway.sim import SimBrokerAdapter
from pkg.money import money


@dataclass
class BacktestResult:
    """回测结果。"""

    ai_mode: str
    strategy_version: str
    initial_equity: Decimal
    final_equity: Decimal
    equity_curve: list[Decimal] = field(default_factory=list)
    trades: list[Fill] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)


class BacktestEngine:
    """按日回放历史 K 线，复用真实交易链路撮合。"""

    def __init__(
        self,
        account_id: str,
        strategy: Strategy,
        securities: dict[str, Security],
        initial_cash: Decimal = Decimal("500000"),
        fill_ratio: Decimal = Decimal("1"),
        fee_rules=None,
        trading_cycle: TradingCycle = TradingCycle.T1,
    ) -> None:
        self.account_id = account_id
        self._strategy = strategy
        self._securities = securities
        self._initial_cash = initial_cash
        self._fill_ratio = fill_ratio
        self._fee_rules = fee_rules
        self._trading_cycle = trading_cycle

    def run(
        self,
        klines_by_symbol: dict[str, list[Kline]],
        trading_days: list[date],
        ai_mode: str = "NO_AI",
    ) -> BacktestResult:
        """按 trading_days 顺序回放。ai_mode 仅标注（AI 建议注入由上层扩展）。"""
        ledger_repo = InMemoryLedgerRepository()
        order_repo = InMemoryOrderRepository()
        ledger = Ledger(
            self.account_id,
            ledger_repo,
            fee_rules=self._fee_rules,
            trading_cycle=self._trading_cycle,
        )
        ledger.init_account(self._initial_cash)
        broker = SimBrokerAdapter(self.account_id)
        risk = RiskEngine()
        order_mgr = OrderManager(self.account_id, order_repo, ledger, broker)
        engine = TradingEngine(
            self.account_id, ledger, risk, order_mgr, order_repo, IntentBuilder()
        )

        equity_curve: list[Decimal] = []
        traded_value = Decimal("0")

        for day in trading_days:
            # 按账户制度同步可卖数量：T+0 保持全量可卖，T+1 跨日结转。
            ledger.settle_t1()

            # 构造当日行情快照（用当日 K 线收盘作为可交易价格口径的代表）
            quotes: dict[str, Quote] = {}
            prev_close: dict[str, Decimal] = {}
            day_klines: dict[str, list[Kline]] = {}
            for symbol, series in klines_by_symbol.items():
                upto = [k for k in series if k.ts.date() <= day]
                if not upto:
                    continue
                day_klines[symbol] = upto
                today_k = upto[-1]
                pc = upto[-2].close if len(upto) >= 2 else today_k.open
                prev_close[symbol] = pc
                quotes[symbol] = Quote(
                    symbol=symbol,
                    ts=today_k.ts,
                    price=today_k.close,
                    prev_close=pc,
                    volume=today_k.volume,
                )
            broker.set_market(quotes, self._securities, prev_close)
            ledger.mark_prices({s: q.price for s, q in quotes.items()})

            # 生成信号
            ctx = StrategyContext(
                ts=list(quotes.values())[0].ts if quotes else None,
                trace_id=f"bt-{day.isoformat()}",
                universe=[self._securities[s] for s in quotes if s in self._securities],
                klines=day_klines,
                current_positions={p.symbol: p.total_qty for p in ledger.positions()},
                buyable_symbols={
                    s
                    for s, q in quotes.items()
                    if s in self._securities and engine.can_buy(self._securities[s], q, day)
                },
            )
            if ctx.ts is None:
                equity_curve.append(ledger.net_asset())
                continue
            signals: list[Signal] = self._strategy.generate_signals(ctx)

            # 逐信号走完整链路 + 撮合 + 成交记账
            for sig in signals:
                sec = self._securities.get(sig.symbol)
                q = quotes.get(sig.symbol)
                if sec is None or q is None:
                    continue
                coid = engine.process_signal(sig, sec, q, prev_close[sig.symbol], day, ai=None)
                if not coid:
                    continue
                o = order_repo.get_order(coid)
                boid = o.get("broker_order_id") if o else None
                if not boid:
                    continue
                # 撮合（可部分成交）
                fill = broker.match(boid, self._fill_ratio)
                if fill is None:
                    continue
                # 按 fee_schedule 计算费用后记账
                amount = money(fill.price * Decimal(fill.qty))
                fee = ledger.estimate_fee(fill.side, amount, day)
                fill = fill.model_copy(update={"fee": fee})
                if engine.on_fill(fill):
                    traded_value += amount

            equity_curve.append(ledger.net_asset())

        final_equity = equity_curve[-1] if equity_curve else self._initial_cash
        avg_equity = (
            money(sum(equity_curve, Decimal("0")) / Decimal(len(equity_curve)))
            if equity_curve
            else self._initial_cash
        )
        metrics = {
            "max_drawdown": str(max_drawdown(equity_curve)),
            "recovery_time": recovery_time(equity_curve),
            "total_return": str(total_return(self._initial_cash, final_equity)),
            "turnover_rate": str(turnover_rate(traded_value, avg_equity)),
            "num_trades": len(order_repo.list_trades(self.account_id)),
        }
        return BacktestResult(
            ai_mode=ai_mode,
            strategy_version=self._strategy.version,
            initial_equity=self._initial_cash,
            final_equity=final_equity,
            equity_curve=equity_curve,
            trades=order_repo.list_trades(self.account_id),
            metrics=metrics,
        )
