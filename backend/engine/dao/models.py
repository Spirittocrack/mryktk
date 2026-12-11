"""SQLAlchemy 2.0 ORM 模型（tech-spec §6）。

金额统一 NUMERIC(20,4)；幂等/对账关键约束在此声明：
- order_records: UNIQUE(account_id, client_order_id)
- trade_records: UNIQUE(account_id, trade_date, broker_trade_id)
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

MONEY = Numeric(20, 4)


class Base(DeclarativeBase):
    """所有表基类。"""


class _TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class Account(Base, _TimestampMixin):
    __tablename__ = "accounts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(64), default="", server_default="")
    trading_cycle: Mapped[str] = mapped_column(String(4), default="T1", server_default="T1")
    mode: Mapped[str] = mapped_column(String(8))  # SIM / LIVE
    initial_cash: Mapped[float] = mapped_column(MONEY)
    available_cash: Mapped[float] = mapped_column(MONEY)
    frozen_cash: Mapped[float] = mapped_column(MONEY, default=0)
    realized_pnl: Mapped[float] = mapped_column(MONEY, default=0)
    deposit_total: Mapped[float] = mapped_column(MONEY, default=0)


class TradingCalendarRow(Base):
    __tablename__ = "trading_calendar"
    date: Mapped[date] = mapped_column(Date, primary_key=True)
    is_open: Mapped[bool] = mapped_column(Boolean)
    session_note: Mapped[str | None] = mapped_column(String(128), nullable=True)


class SecurityRow(Base, _TimestampMixin):
    __tablename__ = "securities"
    symbol: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    board: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    price_tick: Mapped[float] = mapped_column(Numeric(10, 4), default=0.01)
    lot_size: Mapped[int] = mapped_column(Integer, default=100)
    industry: Mapped[str | None] = mapped_column(String(64), nullable=True)
    security_type: Mapped[str] = mapped_column(String(32), default="STOCK", server_default="STOCK")
    trading_cycle: Mapped[str] = mapped_column(String(4), default="T1", server_default="T1")
    quantity_unit: Mapped[str] = mapped_column(String(8), default="股", server_default="股")
    daily_limit_ratio: Mapped[float | None] = mapped_column(Numeric(8, 4), nullable=True)


class Announcement(Base, _TimestampMixin):
    __tablename__ = "announcements"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(16), index=True)
    source: Mapped[str] = mapped_column(String(64))
    publish_time: Mapped[datetime] = mapped_column(DateTime)  # 三时间戳必存
    received_time: Mapped[datetime] = mapped_column(DateTime)
    title: Mapped[str] = mapped_column(String(512))
    content_ref: Mapped[str | None] = mapped_column(String(512), nullable=True)


class DecisionRecord(Base, _TimestampMixin):
    __tablename__ = "decision_records"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trace_id: Mapped[str] = mapped_column(String(64), index=True)
    account_id: Mapped[str] = mapped_column(
        String(64), index=True, default="sim-default", server_default="sim-default"
    )
    symbol: Mapped[str] = mapped_column(String(16))
    signal: Mapped[dict] = mapped_column(JSON)
    basis: Mapped[str | None] = mapped_column(String(512), nullable=True)
    data_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ai_output: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    trade_intent: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    strategy_version: Mapped[str | None] = mapped_column(String(64), nullable=True)


class RiskRecord(Base, _TimestampMixin):
    __tablename__ = "risk_records"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[str] = mapped_column(
        String(64), index=True, default="sim-default", server_default="sim-default"
    )
    trace_id: Mapped[str] = mapped_column(String(64), index=True)
    checks: Mapped[dict] = mapped_column(JSON)
    result: Mapped[bool] = mapped_column(Boolean)
    reject_reason: Mapped[str | None] = mapped_column(String(256), nullable=True)
    asset_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class OrderRecord(Base, _TimestampMixin):
    __tablename__ = "order_records"
    __table_args__ = (UniqueConstraint("account_id", "client_order_id", name="uq_order_client_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[str] = mapped_column(String(64), index=True)
    client_order_id: Mapped[str] = mapped_column(String(64))
    broker_order_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    trace_id: Mapped[str] = mapped_column(String(64), index=True)
    symbol: Mapped[str] = mapped_column(String(16))
    side: Mapped[str] = mapped_column(String(4))
    price: Mapped[float] = mapped_column(MONEY)
    qty: Mapped[int] = mapped_column(Integer)
    filled_qty: Mapped[int] = mapped_column(Integer, default=0)
    reserved_cash: Mapped[float] = mapped_column(MONEY, default=0)
    status: Mapped[str] = mapped_column(String(20))


class OrderSequence(Base, _TimestampMixin):
    """每账户持久化委托序列；事务内原子递增，避免重启与并发碰撞。"""

    __tablename__ = "order_sequences"
    account_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    next_value: Mapped[int] = mapped_column(Integer, default=1)


class TradeRecord(Base, _TimestampMixin):
    __tablename__ = "trade_records"
    __table_args__ = (
        UniqueConstraint("account_id", "trade_date", "broker_trade_id", name="uq_trade_dedup"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[str] = mapped_column(String(64), index=True)
    trade_date: Mapped[date] = mapped_column(Date)
    broker_trade_id: Mapped[str] = mapped_column(String(64))
    broker_order_id: Mapped[str] = mapped_column(String(64))
    client_order_id: Mapped[str] = mapped_column(String(64), index=True)
    symbol: Mapped[str] = mapped_column(String(16))
    side: Mapped[str] = mapped_column(String(4))
    price: Mapped[float] = mapped_column(MONEY)
    qty: Mapped[int] = mapped_column(Integer)
    fee: Mapped[float] = mapped_column(MONEY, default=0)
    ts: Mapped[datetime] = mapped_column(DateTime)


class CashFlowRow(Base, _TimestampMixin):
    __tablename__ = "cash_flows"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[str] = mapped_column(String(64), index=True)
    type: Mapped[str] = mapped_column(String(16))
    amount: Mapped[float] = mapped_column(MONEY)
    ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    ts: Mapped[datetime] = mapped_column(DateTime)


class PositionRecord(Base, _TimestampMixin):
    __tablename__ = "position_records"
    __table_args__ = (UniqueConstraint("account_id", "symbol", name="uq_position_symbol"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[str] = mapped_column(String(64), index=True)
    symbol: Mapped[str] = mapped_column(String(16))
    total_qty: Mapped[int] = mapped_column(Integer, default=0)
    sellable_qty: Mapped[int] = mapped_column(Integer, default=0)  # T+1：可卖 vs 总持仓分列
    frozen_qty: Mapped[int] = mapped_column(Integer, default=0)
    avg_cost: Mapped[float] = mapped_column(MONEY, default=0)
    market_price: Mapped[float] = mapped_column(MONEY, default=0)


class FeeSchedule(Base, _TimestampMixin):
    __tablename__ = "fee_schedule"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    fee_type: Mapped[str] = mapped_column(String(32))
    rate: Mapped[float] = mapped_column(Numeric(12, 8))
    min_charge: Mapped[float] = mapped_column(MONEY, default=0)
    effective_date: Mapped[date] = mapped_column(Date)
    side: Mapped[str] = mapped_column(String(8), default="BOTH")


class RiskParam(Base, _TimestampMixin):
    __tablename__ = "risk_params"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    param_key: Mapped[str] = mapped_column(String(64))
    value: Mapped[str] = mapped_column(String(64))
    effective_date: Mapped[date] = mapped_column(Date)


class SystemStateLog(Base, _TimestampMixin):
    __tablename__ = "system_state_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    from_state: Mapped[str] = mapped_column(String(32))
    to_state: Mapped[str] = mapped_column(String(32))
    ts: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class ControlCommand(Base, _TimestampMixin):
    __tablename__ = "control_commands"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[str] = mapped_column(String(64), index=True)
    cmd: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16), default="PENDING")
    issued_by: Mapped[str] = mapped_column(String(64))


class EngineRuntimeState(Base, _TimestampMixin):
    """跨进程重启保留的引擎运行状态，每个账户一行。"""

    __tablename__ = "engine_runtime_state"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    new_orders_allowed: Mapped[bool] = mapped_column(Boolean, default=True)
    last_settled_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    last_decision_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class AuditLog(Base, _TimestampMixin):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    actor: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(64))
    before: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    after: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    ts: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class ReconResult(Base, _TimestampMixin):
    __tablename__ = "recon_results"
    __table_args__ = (UniqueConstraint("account_id", "trade_date", name="uq_recon_account_date"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[str] = mapped_column(
        String(64), index=True, default="sim-default", server_default="sim-default"
    )
    trade_date: Mapped[date] = mapped_column(Date, index=True)
    diffs: Mapped[dict] = mapped_column(JSON)
    unexplained_diff_count: Mapped[int] = mapped_column(Integer, default=0)  # 必须=0


class BacktestRun(Base, _TimestampMixin):
    __tablename__ = "backtest_runs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[str] = mapped_column(
        String(64), index=True, default="sim-default", server_default="sim-default"
    )
    strategy_version: Mapped[str] = mapped_column(String(64))
    ai_mode: Mapped[str] = mapped_column(String(16))  # WITH_AI / NO_AI
    metrics: Mapped[dict] = mapped_column(JSON)
    initial_equity: Mapped[float] = mapped_column(MONEY, default=0)
    final_equity: Mapped[float] = mapped_column(MONEY, default=0)
    equity_curve: Mapped[list] = mapped_column(JSON, default=list)


class BacktestTrade(Base, _TimestampMixin):
    __tablename__ = "backtest_trades"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(Integer, index=True)
    symbol: Mapped[str] = mapped_column(String(16))
    side: Mapped[str] = mapped_column(String(4))
    price: Mapped[float] = mapped_column(MONEY)
    qty: Mapped[int] = mapped_column(Integer)
    ts: Mapped[datetime] = mapped_column(DateTime)


class WatchlistItem(Base, _TimestampMixin):
    """自选股（用户通过页面搜索添加）。

    account_id + symbol 唯一：同一账户同一标的只存一条，重复添加走幂等更新。
    """

    __tablename__ = "watchlist_items"
    __table_args__ = (UniqueConstraint("account_id", "symbol", name="uq_watchlist_symbol"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[str] = mapped_column(String(64), index=True)
    symbol: Mapped[str] = mapped_column(String(16))
    name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    note: Mapped[str | None] = mapped_column(String(256), nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
