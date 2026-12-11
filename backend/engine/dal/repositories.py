# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Repository 接口（对 domain 暴露抽象，便于 mock 测试）。

domain 通过接口依赖 dal，不直接触碰 SQLAlchemy/Parquet。
采纳 AgentKnow 分层规范：service 依赖 repository 接口，repository 封装数据访问。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date, datetime
from decimal import Decimal

from common.models import (
    AISuggestion,
    Announcement,
    CashFlow,
    Fill,
    OrderRequest,
    Position,
    RiskDecision,
    Security,
    Signal,
    TradeIntent,
)


class OrderRepository(ABC):
    """委托与成交仓储。幂等关键：唯一约束在实现层保证。"""

    @abstractmethod
    def save_order(self, req: OrderRequest, status: str) -> None:
        """先持久化 client_order_id 再发送（禁止内存 UUID 直用）。"""

    @abstractmethod
    def update_order_status(
        self, client_order_id: str, status: str, broker_order_id: str | None = None
    ) -> None: ...

    @abstractmethod
    def set_reserved_cash(self, client_order_id: str, amount) -> None: ...

    @abstractmethod
    def get_order(self, client_order_id: str) -> dict | None: ...

    @abstractmethod
    def list_open_orders(self, account_id: str) -> list[dict]:
        """列出未终态委托（重启恢复用）。"""

    @abstractmethod
    def list_all_orders(self, account_id: str) -> list[dict]:
        """按最新优先列出账户全部委托。"""

    @abstractmethod
    def exists_trade(self, account_id: str, trade_date: date, broker_trade_id: str) -> bool:
        """成交去重：唯一键 (account_id, trade_date, broker_trade_id)。"""

    @abstractmethod
    def save_trade(self, fill: Fill) -> bool:
        """保存成交；若去重键已存在返回 False（不重复记账）。"""

    @abstractmethod
    def list_trades(self, account_id: str) -> list[Fill]: ...

    @abstractmethod
    def latest_fill_times(self, account_id: str) -> dict[str, datetime]:
        """按委托返回最近一笔成交时间。"""

    @abstractmethod
    def reserve_client_order_id(self, account_id: str, trace_id: str) -> str:
        """原子预留并返回稳定委托号，随后再持久化完整委托。"""


class RuntimeStateRepository(ABC):
    """引擎运行态与控制指令仓储。

    账户、持仓等业务事实由各自仓储保存；这里持久化会影响重启后行为的运行状态，
    避免暂停状态、T+1 结算日期和决策节流时间退回默认值。
    """

    @abstractmethod
    def load(self, account_id: str) -> dict: ...

    @abstractmethod
    def set_new_orders_allowed(self, account_id: str, allowed: bool) -> None: ...

    @abstractmethod
    def set_last_settled_date(self, account_id: str, value: date) -> None: ...

    @abstractmethod
    def set_last_decision_at(self, account_id: str, value: datetime) -> None: ...

    @abstractmethod
    def enqueue_control(self, account_id: str, command: str, issued_by: str) -> int: ...

    @abstractmethod
    def list_pending_controls(self, account_id: str) -> list[dict]: ...

    @abstractmethod
    def mark_control(self, command_id: int, status: str) -> None: ...


class BacktestRepository(ABC):
    """回测结果仓储。"""

    @abstractmethod
    def save_run(self, result: dict, account_id: str = "sim-default") -> int: ...

    @abstractmethod
    def latest_run(self, account_id: str = "sim-default") -> dict | None: ...


class LedgerRepository(ABC):
    """资金持仓账本仓储。"""

    @abstractmethod
    def load_account(self, account_id: str) -> dict | None: ...

    @abstractmethod
    def save_account(self, account_id: str, state: dict) -> None: ...

    @abstractmethod
    def raise_initial_cash_floor(self, account_id: str, target: Decimal) -> bool:
        """原子补足基础本金；仅当当前本金低于 target 时增加可用现金。"""

    @abstractmethod
    def load_positions(self, account_id: str) -> list[Position]: ...

    @abstractmethod
    def save_position(self, account_id: str, pos: Position) -> None: ...

    @abstractmethod
    def append_cash_flow(self, account_id: str, flow: CashFlow) -> None: ...

    @abstractmethod
    def list_cash_flows(self, account_id: str) -> list[CashFlow]: ...


class MarketRepository(ABC):
    """行情/证券/公告仓储（元数据 + 抽样落库）。"""

    @abstractmethod
    def get_security(self, symbol: str) -> Security | None: ...

    @abstractmethod
    def list_securities(self) -> list[Security]: ...

    @abstractmethod
    def save_announcement(self, ann: Announcement) -> None: ...

    @abstractmethod
    def list_announcements(self, symbol: str | None = None) -> list[Announcement]: ...


class AuditRepository(ABC):
    """审计与记录仓储（决策/风控/状态/操作审计）。"""

    @abstractmethod
    def save_decision(
        self,
        signal: Signal,
        account_id: str = "sim-default",
        ai: AISuggestion | None = None,
    ) -> None: ...

    @abstractmethod
    def save_intent(self, intent: TradeIntent, account_id: str = "sim-default") -> None:
        """把交易意图关联到已持久化的决策记录。"""

    @abstractmethod
    def save_risk_record(self, decision: RiskDecision, account_id: str = "sim-default") -> None: ...

    @abstractmethod
    def log_state_change(self, from_state: str, to_state: str) -> None: ...

    @abstractmethod
    def audit(self, actor: str, action: str, before: dict, after: dict) -> None: ...

    @abstractmethod
    def list_state_log(self) -> list[dict]: ...

    @abstractmethod
    def list_audit_logs(self) -> list[dict]: ...

    @abstractmethod
    def list_decisions(self, account_id: str | None = None) -> list[dict]: ...

    @abstractmethod
    def list_risk_records(self, account_id: str | None = None) -> list[dict]: ...

    @abstractmethod
    def get_decision(self, account_id: str, trace_id: str) -> dict | None:
        """读取单条持久化决策，供跨进程交易时间线重建。"""

    @abstractmethod
    def get_risk_record(self, account_id: str, trace_id: str) -> dict | None:
        """读取单条持久化风控结果，供跨进程交易时间线重建。"""


class ReconciliationRepository(ABC):
    """账户级日终对账结果仓储；同一账户同一交易日幂等覆盖。"""

    @abstractmethod
    def save_result(
        self,
        account_id: str,
        trade_date: date,
        diffs: list[dict],
        unexplained_diff_count: int,
    ) -> None: ...

    @abstractmethod
    def latest_result(self, account_id: str) -> dict | None: ...
