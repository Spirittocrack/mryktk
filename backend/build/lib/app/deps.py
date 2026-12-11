# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""API 依赖注入（tech-spec §4）。

api 进程只读查询 + 写控制指令；不直接下单（唯一下单主体为 engine）。
本模块提供共享 AppState：MVP 用内存仓储 + 已建账户，便于本地起服务与前端联调；
生产替换为 DB-backed 仓储（engine 写、api 读）。
"""

from __future__ import annotations

from decimal import Decimal
from functools import lru_cache

from common.enums import AccountMode
from engine.dal.memory import (
    InMemoryAuditRepository,
    InMemoryLedgerRepository,
    InMemoryMarketRepository,
    InMemoryOrderRepository,
)
from engine.domain.ledger.book import Ledger
from engine.domain.order.manager import OrderManager
from engine.domain.risk.engine import RiskEngine
from engine.gateway.sim import SimBrokerAdapter
from engine.orchestration.control import ControlHandler
from engine.orchestration.event_bus import EventBus
from pkg.config import app_config


class AppState:
    """API 共享运行态（只读视图 + 控制通道）。"""

    def __init__(self) -> None:
        cfg = app_config()
        acc = cfg.get("account", {})
        self.account_id: str = acc.get("account_id", "sim-default")
        self.mode: AccountMode = AccountMode(acc.get("mode", "SIM"))

        self.ledger_repo = InMemoryLedgerRepository()
        self.order_repo = InMemoryOrderRepository()
        self.market_repo = InMemoryMarketRepository()
        self.audit_repo = InMemoryAuditRepository()

        self.ledger = Ledger(self.account_id, self.ledger_repo)
        self.ledger.init_account(Decimal(str(acc.get("initial_cash", "100000.0000"))))

        self.risk = RiskEngine()
        self.broker = SimBrokerAdapter(self.account_id)
        self.order_mgr = OrderManager(
            self.account_id, self.order_repo, self.ledger, self.broker
        )
        self.control = ControlHandler(self.account_id, self.order_repo, self.order_mgr)
        self.bus = EventBus()

    @property
    def strategy_state(self) -> str:
        return "RUNNING" if self.control.new_orders_allowed else "PAUSED"


@lru_cache(maxsize=1)
def get_app_state() -> AppState:
    """进程级单例 AppState。"""
    return AppState()
