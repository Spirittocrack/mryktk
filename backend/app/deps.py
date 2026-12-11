# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""API 依赖注入。

API 进程只读业务数据并写控制指令。T+0/T+1 账户共享仓储连接，但账本、
控制状态、自选列表和查询结果按 account_id 完全隔离；未传 account 时默认 T+1。
"""

from __future__ import annotations

from collections.abc import Iterable
from functools import lru_cache

from fastapi import Depends, Query

from common.enums import AccountMode, TradingCycle
from engine.dal.sql import (
    SqlAuditRepository,
    SqlBacktestRepository,
    SqlLedgerRepository,
    SqlMarketRepository,
    SqlOrderRepository,
    SqlReconciliationRepository,
    SqlRuntimeStateRepository,
)
from engine.dal.watchlist import SqlWatchlistRepository
from engine.dao.session import create_all, get_session_factory
from engine.domain.ledger.book import Ledger
from engine.domain.market.sources import build_realtime_feed
from engine.domain.market.watchlist_service import WatchlistService
from engine.domain.risk.engine import RiskEngine
from engine.orchestration.control import ControlHandler
from engine.orchestration.event_bus import EventBus
from pkg.accounts import AccountProfile, account_profiles
from pkg.config import app_config


class AccountView:
    """单个交易制度账户的 API 视图。"""

    def __init__(self, parent: AppState, profile: AccountProfile, watchlist_repo) -> None:
        self._parent = parent
        self.profile = profile
        self.account_id = profile.account_id
        self.mode: AccountMode = profile.mode
        self.trading_cycle = profile.key
        self.display_name = profile.display_name
        self.ledger_repo = parent.ledger_repo
        self.order_repo = parent.order_repo
        self.market_repo = parent.market_repo
        self.audit_repo = parent.audit_repo
        self.backtest_repo = parent.backtest_repo
        self.runtime_repo = parent.runtime_repo
        self.reconciliation_repo = parent.reconciliation_repo
        self.ledger = Ledger(
            profile.account_id,
            parent.ledger_repo,
            trading_cycle=profile.key,
            display_name=profile.display_name,
        )
        self.ledger.init_account(profile.initial_cash)
        self.risk = RiskEngine()
        self.control = ControlHandler(profile.account_id, parent.runtime_repo)
        default_symbols = (
            (app_config().get("watchlist", {}) or {}).get("default_symbols", [])
            if profile.key == TradingCycle.T1
            else [item["symbol"] for item in app_config().get("t0_universe", []) or []]
        )
        self.watchlist = WatchlistService(
            profile.account_id,
            watchlist_repo,
            parent.feed,
            default_symbols=default_symbols,
            trading_cycle=profile.key,
            market_repo=parent.market_repo,
        )
        self.bus = parent.bus

    def strategy_description(self, strategy) -> dict[str, object]:
        """在策略自身说明上附加当前账户规则，供总览和设置页共用。"""
        description = strategy.describe()
        asset_labels = {
            "STOCK": "股票",
            "BOND": "债券",
            "CONVERTIBLE_BOND": "可转债",
            "BOND_ETF": "债券 ETF",
            "MONEY_ETF": "货币 ETF",
            "OTHER": "其他证券",
        }
        assets = "、".join(
            asset_labels[item.value] for item in self.profile.eligible_security_types
        )
        cycle_rule = (
            "买入成交后当日即可卖出"
            if self.trading_cycle == TradingCycle.T0
            else "当日买入次一交易日方可卖出"
        )
        return {
            **description,
            "summary": f"{description['summary']} 当前运行于 {self.trading_cycle.value} 独立账户。",
            "rules": [*description.get("rules", []), f"可交易品种：{assets}", cycle_rule],
        }

    @property
    def strategy_state(self) -> str:
        return "RUNNING" if self.control.new_orders_allowed else "PAUSED"

    def quote_stale(self) -> bool:
        positions = self.ledger.positions()
        return bool(positions) and all(position.market_price <= 0 for position in positions)

    def security_names(self, symbols: Iterable[str]) -> dict[str, str | None]:
        return self._parent.security_names(symbols)


class AppState:
    """API 共享运行态；持有两个隔离账户，并保留旧版 T+1 属性访问方式。"""

    def __init__(self) -> None:
        create_all()
        sf = get_session_factory()
        self.ledger_repo = SqlLedgerRepository(sf)
        self.order_repo = SqlOrderRepository(sf)
        self.market_repo = SqlMarketRepository(sf)
        self.audit_repo = SqlAuditRepository(sf)
        self.backtest_repo = SqlBacktestRepository(sf)
        self.runtime_repo = SqlRuntimeStateRepository(sf)
        self.reconciliation_repo = SqlReconciliationRepository(sf)
        self.feed = build_realtime_feed()
        self.bus = EventBus()
        watchlist_repo = SqlWatchlistRepository(sf)
        self.accounts = {
            cycle: AccountView(self, profile, watchlist_repo)
            for cycle, profile in account_profiles().items()
        }

        # 兼容既有内部调用与测试：未选择账户时仍指向 T+1。
        default = self.accounts[TradingCycle.T1]
        self.account_id = default.account_id
        self.mode = default.mode
        self.ledger = default.ledger
        self.risk = default.risk
        self.control = default.control
        self.watchlist = default.watchlist

    def for_account(self, cycle: TradingCycle | str = TradingCycle.T1) -> AccountView:
        return self.accounts[TradingCycle(cycle)]

    @property
    def strategy_state(self) -> str:
        return self.for_account().strategy_state

    def quote_stale(self) -> bool:
        return self.for_account().quote_stale()

    def security_names(self, symbols: Iterable[str]) -> dict[str, str | None]:
        wanted = set(symbols)
        names = {
            security.symbol: security.name
            for security in self.market_repo.list_securities()
            if security.symbol in wanted and security.name
        }
        if len(names) < len(wanted):
            for key in ("universe", "t0_universe"):
                for item in app_config().get(key, []) or []:
                    symbol = item.get("symbol")
                    if symbol in wanted and symbol not in names:
                        names[symbol] = item.get("name")
        return {symbol: names.get(symbol) for symbol in wanted}


@lru_cache(maxsize=1)
def get_app_state() -> AppState:
    return AppState()


def get_account_state(
    account: TradingCycle = Query(TradingCycle.T1),
    state: AppState = Depends(get_app_state),
) -> AccountView:
    """解析账户查询参数；默认 T+1，保持旧 API 行为。"""
    return state.for_account(account)
