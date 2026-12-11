# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""DB-backed Repository 实现（SQLAlchemy / PostgreSQL）。

解耦关键（tech-spec §1.1）：engine 写库、api 读库，二者共享同一份数据。
（此前 api 用内存仓储，与 engine 进程内存互不可见，页面因此永远为空。）

幂等保证与内存实现口径一致，且由 DB 唯一约束兜底：
- order_records: UNIQUE(account_id, client_order_id)
- trade_records: UNIQUE(account_id, trade_date, broker_trade_id)
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from common.enums import CashFlowType, OrderSide, SecurityStatus, SecurityType, TradingCycle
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
from common.order_status import reconcile_order_status
from engine.dal.repositories import (
    AuditRepository,
    BacktestRepository,
    LedgerRepository,
    MarketRepository,
    OrderRepository,
    ReconciliationRepository,
    RuntimeStateRepository,
)
from engine.dao import models as m
from pkg.logging import get_logger

log = get_logger(__name__)

_TERMINAL = ("FILLED", "CANCELLED", "REJECTED", "EXPIRED")


class SqlTransactionManager:
    """让多个 SQL 仓储在同一成交事务中复用同一个 Session。"""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._sf = session_factory
        self._current: ContextVar[Session | None] = ContextVar(
            f"sql_transaction_{id(self)}", default=None
        )

    @contextmanager
    def transaction(self) -> Iterator[None]:
        current = self._current.get()
        if current is not None:
            yield
            return
        with self._sf() as session, session.begin():
            # SQLite 默认延迟到首个 DML 才真正 BEGIN；若首个写操作位于
            # SAVEPOINT，释放保存点会提前落盘，外层异常无法完整回滚。
            # 本地 SQLite 显式开启写事务，PostgreSQL 继续使用驱动默认行为。
            connection = session.connection()
            if connection.dialect.name == "sqlite":
                connection.exec_driver_sql("BEGIN IMMEDIATE")
            token = self._current.set(session)
            try:
                yield
            finally:
                self._current.reset(token)

    @contextmanager
    def session(self, *, write: bool = False) -> Iterator[Session]:
        current = self._current.get()
        if current is not None:
            yield current
            return
        with self._sf() as session:
            if write:
                with session.begin():
                    yield session
            else:
                yield session


class _SessionMixin:
    """共享 session 工厂；可选复用跨仓储事务。"""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        transaction_manager: SqlTransactionManager | None = None,
    ) -> None:
        self._sf = session_factory
        self._tx = transaction_manager or SqlTransactionManager(session_factory)

    def _session(self, *, write: bool = False):
        return self._tx.session(write=write)


class SqlOrderRepository(_SessionMixin, OrderRepository):
    """委托与成交仓储（DB）。"""

    def save_order(self, req: OrderRequest, status: str) -> None:
        with self._session(write=True) as s:
            exists = s.scalar(
                select(m.OrderRecord).where(
                    m.OrderRecord.account_id == req.account_id,
                    m.OrderRecord.client_order_id == req.client_order_id,
                )
            )
            if exists is not None:
                return  # 幂等：client_order_id 已持久化
            s.add(
                m.OrderRecord(
                    account_id=req.account_id,
                    client_order_id=req.client_order_id,
                    trace_id=req.trace_id,
                    symbol=req.symbol,
                    side=req.side.value,
                    price=req.price,
                    qty=req.qty,
                    filled_qty=0,
                    reserved_cash=Decimal("0"),
                    status=status,
                )
            )

    def update_order_status(
        self, client_order_id: str, status: str, broker_order_id: str | None = None
    ) -> None:
        with self._session(write=True) as s:
            o = s.scalar(
                select(m.OrderRecord).where(m.OrderRecord.client_order_id == client_order_id)
            )
            if o is None:
                return
            o.status = status
            if broker_order_id is not None:
                o.broker_order_id = broker_order_id

    def set_reserved_cash(self, client_order_id: str, amount) -> None:
        with self._session(write=True) as s:
            order = s.scalar(
                select(m.OrderRecord).where(m.OrderRecord.client_order_id == client_order_id)
            )
            if order is not None:
                order.reserved_cash = amount

    def get_order(self, client_order_id: str) -> dict | None:
        with self._session() as s:
            o = s.scalar(
                select(m.OrderRecord).where(m.OrderRecord.client_order_id == client_order_id)
            )
            return self._to_dict(o) if o else None

    def list_open_orders(self, account_id: str) -> list[dict]:
        with self._session() as s:
            rows = s.scalars(
                select(m.OrderRecord).where(
                    m.OrderRecord.account_id == account_id,
                    m.OrderRecord.status.notin_(_TERMINAL),
                )
            ).all()
            normalized = [self._to_dict(order) for order in rows]
            return [order for order in normalized if order["status"] not in _TERMINAL]

    def list_all_orders(self, account_id: str) -> list[dict]:
        """列出全部委托（api 流水页用；内存实现无此需求故为 DB 扩展）。"""
        with self._session() as s:
            rows = s.scalars(
                select(m.OrderRecord)
                .where(m.OrderRecord.account_id == account_id)
                .order_by(m.OrderRecord.id.desc())
            ).all()
            return [self._to_dict(o) for o in rows]

    def reserve_client_order_id(self, account_id: str, trace_id: str) -> str:
        """原子递增账户级序列，重启或并发下都不会复用委托号。"""
        with self._session(write=True) as s:
            value = s.scalar(
                update(m.OrderSequence)
                .where(m.OrderSequence.account_id == account_id)
                .values(next_value=m.OrderSequence.next_value + 1)
                .returning(m.OrderSequence.next_value)
            )
            if value is None:
                latest_id = s.scalar(
                    select(m.OrderRecord.id)
                    .where(m.OrderRecord.account_id == account_id)
                    .order_by(m.OrderRecord.id.desc())
                    .limit(1)
                )
                sequence = int(latest_id or 0) + 1
                s.add(m.OrderSequence(account_id=account_id, next_value=sequence + 1))
            else:
                sequence = int(value) - 1
        return f"CO-{account_id}-{sequence:012d}"

    def exists_trade(self, account_id: str, trade_date: date, broker_trade_id: str) -> bool:
        with self._session() as s:
            row = s.scalar(
                select(m.TradeRecord).where(
                    m.TradeRecord.account_id == account_id,
                    m.TradeRecord.trade_date == trade_date,
                    m.TradeRecord.broker_trade_id == broker_trade_id,
                )
            )
            return row is not None

    def save_trade(self, fill: Fill) -> bool:
        """保存成交；命中唯一约束返回 False（重复回报不重复记账）。"""
        try:
            with self._session(write=True) as s:
                # 外层可能正在执行“成交 + 账本”共享事务。SAVEPOINT 让唯一键冲突
                # 只回滚本次插入，不污染外层 Session。
                with s.begin_nested():
                    s.add(
                        m.TradeRecord(
                            account_id=fill.account_id,
                            trade_date=fill.trade_date,
                            broker_trade_id=fill.broker_trade_id,
                            broker_order_id=fill.broker_order_id,
                            client_order_id=fill.client_order_id,
                            symbol=fill.symbol,
                            side=fill.side.value,
                            price=fill.price,
                            qty=fill.qty,
                            fee=fill.fee,
                            ts=fill.ts,
                        )
                    )
                    s.flush()
                o = s.scalar(
                    select(m.OrderRecord).where(
                        m.OrderRecord.client_order_id == fill.client_order_id
                    )
                )
                if o is not None:
                    o.filled_qty = (o.filled_qty or 0) + fill.qty
                    reserved = Decimal(str(o.reserved_cash or 0))
                    cost = fill.price * Decimal(fill.qty) + fill.fee
                    o.reserved_cash = max(Decimal("0"), reserved - cost)
                    o.status = "FILLED" if o.filled_qty >= o.qty else "PARTIALLY_FILLED"
        except IntegrityError:
            # 唯一约束兜底：重复 broker_trade_id
            log.info("duplicate fill rejected by DB broker_trade_id=%s", fill.broker_trade_id)
            return False
        return True

    def list_trades(self, account_id: str) -> list[Fill]:
        with self._session() as s:
            rows = s.scalars(
                select(m.TradeRecord).where(m.TradeRecord.account_id == account_id)
            ).all()
            return [
                Fill(
                    account_id=r.account_id,
                    broker_order_id=r.broker_order_id,
                    client_order_id=r.client_order_id,
                    broker_trade_id=r.broker_trade_id,
                    trade_date=r.trade_date,
                    symbol=r.symbol,
                    side=OrderSide(r.side),
                    price=Decimal(str(r.price)),
                    qty=r.qty,
                    fee=Decimal(str(r.fee)),
                    ts=r.ts,
                )
                for r in rows
            ]

    def latest_fill_times(self, account_id: str) -> dict[str, datetime]:
        with self._session() as s:
            rows = s.execute(
                select(m.TradeRecord.client_order_id, func.max(m.TradeRecord.ts))
                .where(m.TradeRecord.account_id == account_id)
                .group_by(m.TradeRecord.client_order_id)
            ).all()
            return {client_order_id: ts for client_order_id, ts in rows if ts is not None}

    @staticmethod
    def _to_dict(o: m.OrderRecord) -> dict:
        return {
            "account_id": o.account_id,
            "client_order_id": o.client_order_id,
            "broker_order_id": o.broker_order_id,
            "trace_id": o.trace_id,
            "symbol": o.symbol,
            "side": o.side,
            "price": Decimal(str(o.price)),
            "qty": o.qty,
            "filled_qty": o.filled_qty or 0,
            "reserved_cash": Decimal(str(o.reserved_cash or 0)),
            "status": reconcile_order_status(
                o.status,
                o.qty,
                o.filled_qty or 0,
                o.broker_order_id,
            ),
            "created_at": o.created_at,
            "updated_at": o.updated_at,
        }


class SqlLedgerRepository(_SessionMixin, LedgerRepository):
    """资金持仓账本仓储（DB）。"""

    def load_account(self, account_id: str) -> dict | None:
        with self._session() as s:
            a = s.scalar(select(m.Account).where(m.Account.account_id == account_id))
            if a is None:
                return None
            return {
                "account_id": a.account_id,
                "display_name": a.display_name or "",
                "trading_cycle": a.trading_cycle or "T1",
                "initial_cash": Decimal(str(a.initial_cash)),
                "available_cash": Decimal(str(a.available_cash)),
                "frozen_cash": Decimal(str(a.frozen_cash)),
                "realized_pnl": Decimal(str(a.realized_pnl)),
                "deposit_total": Decimal(str(a.deposit_total)),
            }

    def save_account(self, account_id: str, state: dict) -> None:
        with self._session(write=True) as s:
            a = s.scalar(select(m.Account).where(m.Account.account_id == account_id))
            if a is None:
                s.add(
                    m.Account(
                        account_id=account_id,
                        display_name=state.get("display_name", ""),
                        trading_cycle=state.get("trading_cycle", "T1"),
                        mode=state.get("mode", "SIM"),
                        initial_cash=state["initial_cash"],
                        available_cash=state["available_cash"],
                        frozen_cash=state["frozen_cash"],
                        realized_pnl=state["realized_pnl"],
                        deposit_total=state["deposit_total"],
                    )
                )
                return
            a.display_name = state.get("display_name", a.display_name)
            a.trading_cycle = state.get("trading_cycle", a.trading_cycle)
            a.initial_cash = state["initial_cash"]
            a.available_cash = state["available_cash"]
            a.frozen_cash = state["frozen_cash"]
            a.realized_pnl = state["realized_pnl"]
            a.deposit_total = state["deposit_total"]

    def raise_initial_cash_floor(self, account_id: str, target: Decimal) -> bool:
        """使用单条条件 UPDATE 幂等补足本金，避免多进程启动重复增资。"""
        target = Decimal(str(target))
        with self._session(write=True) as s:
            result = s.execute(
                update(m.Account)
                .where(
                    m.Account.account_id == account_id,
                    m.Account.initial_cash < target,
                )
                .values(
                    available_cash=m.Account.available_cash + (target - m.Account.initial_cash),
                    initial_cash=target,
                )
            )
            return result.rowcount == 1

    def load_positions(self, account_id: str) -> list[Position]:
        with self._session() as s:
            rows = s.scalars(
                select(m.PositionRecord).where(m.PositionRecord.account_id == account_id)
            ).all()
            return [
                Position(
                    symbol=r.symbol,
                    total_qty=r.total_qty,
                    sellable_qty=r.sellable_qty,
                    frozen_qty=r.frozen_qty,
                    avg_cost=Decimal(str(r.avg_cost)),
                    market_price=Decimal(str(r.market_price)),
                )
                for r in rows
            ]

    def save_position(self, account_id: str, pos: Position) -> None:
        with self._session(write=True) as s:
            r = s.scalar(
                select(m.PositionRecord).where(
                    m.PositionRecord.account_id == account_id,
                    m.PositionRecord.symbol == pos.symbol,
                )
            )
            if r is None:
                s.add(
                    m.PositionRecord(
                        account_id=account_id,
                        symbol=pos.symbol,
                        total_qty=pos.total_qty,
                        sellable_qty=pos.sellable_qty,
                        frozen_qty=pos.frozen_qty,
                        avg_cost=pos.avg_cost,
                        market_price=pos.market_price,
                    )
                )
                return
            r.total_qty = pos.total_qty
            r.sellable_qty = pos.sellable_qty
            r.frozen_qty = pos.frozen_qty
            r.avg_cost = pos.avg_cost
            r.market_price = pos.market_price

    def append_cash_flow(self, account_id: str, flow: CashFlow) -> None:
        with self._session(write=True) as s:
            s.add(
                m.CashFlowRow(
                    account_id=account_id,
                    type=flow.type.value,
                    amount=flow.amount,
                    ref=flow.ref,
                    ts=flow.ts,
                )
            )

    def list_cash_flows(self, account_id: str) -> list[CashFlow]:
        with self._session() as s:
            rows = s.scalars(
                select(m.CashFlowRow).where(m.CashFlowRow.account_id == account_id)
            ).all()
            return [
                CashFlow(
                    type=CashFlowType(r.type),
                    amount=Decimal(str(r.amount)),
                    ref=r.ref,
                    ts=r.ts,
                )
                for r in rows
            ]


class SqlRuntimeStateRepository(_SessionMixin, RuntimeStateRepository):
    """引擎运行状态与控制指令仓储。"""

    def load(self, account_id: str) -> dict:
        with self._session() as s:
            row = s.scalar(
                select(m.EngineRuntimeState).where(m.EngineRuntimeState.account_id == account_id)
            )
            if row is None:
                return {
                    "new_orders_allowed": True,
                    "last_settled_date": None,
                    "last_decision_at": None,
                }
            return {
                "new_orders_allowed": row.new_orders_allowed,
                "last_settled_date": row.last_settled_date,
                "last_decision_at": row.last_decision_at,
            }

    def _get_or_create(self, session: Session, account_id: str) -> m.EngineRuntimeState:
        row = session.scalar(
            select(m.EngineRuntimeState).where(m.EngineRuntimeState.account_id == account_id)
        )
        if row is None:
            row = m.EngineRuntimeState(account_id=account_id, new_orders_allowed=True)
            session.add(row)
        return row

    def set_new_orders_allowed(self, account_id: str, allowed: bool) -> None:
        with self._session(write=True) as s:
            self._get_or_create(s, account_id).new_orders_allowed = allowed

    def set_last_settled_date(self, account_id: str, value: date) -> None:
        with self._session(write=True) as s:
            self._get_or_create(s, account_id).last_settled_date = value

    def set_last_decision_at(self, account_id: str, value: datetime) -> None:
        with self._session(write=True) as s:
            self._get_or_create(s, account_id).last_decision_at = value

    def enqueue_control(self, account_id: str, command: str, issued_by: str) -> int:
        with self._session(write=True) as s:
            row = m.ControlCommand(
                account_id=account_id,
                cmd=command,
                status="PENDING",
                issued_by=issued_by,
            )
            s.add(row)
            s.flush()
            return row.id

    def list_pending_controls(self, account_id: str) -> list[dict]:
        with self._session() as s:
            rows = s.scalars(
                select(m.ControlCommand)
                .where(
                    m.ControlCommand.account_id == account_id,
                    m.ControlCommand.status == "PENDING",
                )
                .order_by(m.ControlCommand.id)
            ).all()
            return [{"id": row.id, "command": row.cmd} for row in rows]

    def mark_control(self, command_id: int, status: str) -> None:
        with self._session(write=True) as s:
            row = s.get(m.ControlCommand, command_id)
            if row is not None:
                row.status = status


class SqlReconciliationRepository(_SessionMixin, ReconciliationRepository):
    """账户级日终对账结果仓储。"""

    def save_result(
        self,
        account_id: str,
        trade_date: date,
        diffs: list[dict],
        unexplained_diff_count: int,
    ) -> None:
        with self._session(write=True) as s:
            row = s.scalar(
                select(m.ReconResult).where(
                    m.ReconResult.account_id == account_id,
                    m.ReconResult.trade_date == trade_date,
                )
            )
            if row is None:
                s.add(
                    m.ReconResult(
                        account_id=account_id,
                        trade_date=trade_date,
                        diffs=diffs,
                        unexplained_diff_count=unexplained_diff_count,
                    )
                )
                return
            row.diffs = diffs
            row.unexplained_diff_count = unexplained_diff_count
            row.updated_at = datetime.now()

    def latest_result(self, account_id: str) -> dict | None:
        with self._session() as s:
            row = s.scalar(
                select(m.ReconResult)
                .where(m.ReconResult.account_id == account_id)
                .order_by(m.ReconResult.trade_date.desc(), m.ReconResult.id.desc())
                .limit(1)
            )
            if row is None:
                return None
            return {
                "account_id": row.account_id,
                "trade_date": row.trade_date,
                "diffs": row.diffs or [],
                "unexplained_diff_count": row.unexplained_diff_count,
                "created_at": row.created_at,
                "updated_at": row.updated_at,
            }


class SqlBacktestRepository(_SessionMixin, BacktestRepository):
    def save_run(self, result: dict, account_id: str = "sim-default") -> int:
        with self._session(write=True) as s:
            row = m.BacktestRun(
                account_id=account_id,
                strategy_version=result["strategy_version"],
                ai_mode=result["ai_mode"],
                metrics=result["metrics"],
                initial_equity=result["initial_equity"],
                final_equity=result["final_equity"],
                equity_curve=result["equity_curve"],
            )
            s.add(row)
            s.flush()
            return row.id

    def latest_run(self, account_id: str = "sim-default") -> dict | None:
        with self._session() as s:
            row = s.scalar(
                select(m.BacktestRun)
                .where(m.BacktestRun.account_id == account_id)
                .order_by(m.BacktestRun.id.desc())
                .limit(1)
            )
            if row is None:
                return None
            return {
                "ai_mode": row.ai_mode,
                "strategy_version": row.strategy_version,
                "initial_equity": str(row.initial_equity),
                "final_equity": str(row.final_equity),
                "metrics": row.metrics,
                "equity_curve": row.equity_curve or [],
            }


class SqlMarketRepository(_SessionMixin, MarketRepository):
    """证券与公告仓储（DB）。"""

    def get_security(self, symbol: str) -> Security | None:
        from common.enums import Board

        with self._session() as s:
            r = s.scalar(select(m.SecurityRow).where(m.SecurityRow.symbol == symbol))
            if r is None:
                return None
            return Security(
                symbol=r.symbol,
                name=r.name,
                board=Board(r.board),
                status=SecurityStatus(r.status),
                price_tick=Decimal(str(r.price_tick)),
                lot_size=r.lot_size,
                industry=r.industry,
                security_type=SecurityType(r.security_type or "STOCK"),
                trading_cycle=TradingCycle(r.trading_cycle or "T1"),
                quantity_unit=r.quantity_unit or "股",
                daily_limit_ratio=(
                    Decimal(str(r.daily_limit_ratio)) if r.daily_limit_ratio is not None else None
                ),
            )

    def upsert_security(self, sec: Security) -> None:
        """写入/更新证券静态信息（engine 盘前同步股票池用）。"""
        with self._session(write=True) as s:
            r = s.scalar(select(m.SecurityRow).where(m.SecurityRow.symbol == sec.symbol))
            if r is None:
                s.add(
                    m.SecurityRow(
                        symbol=sec.symbol,
                        name=sec.name,
                        board=sec.board.value,
                        status=sec.status.value,
                        price_tick=sec.price_tick,
                        lot_size=sec.lot_size,
                        industry=sec.industry,
                        security_type=sec.security_type.value,
                        trading_cycle=sec.trading_cycle.value,
                        quantity_unit=sec.quantity_unit,
                        daily_limit_ratio=sec.daily_limit_ratio,
                    )
                )
                return
            if sec.name:
                r.name = sec.name
            r.board = sec.board.value
            r.status = sec.status.value
            r.price_tick = sec.price_tick
            r.lot_size = sec.lot_size
            r.industry = sec.industry
            r.security_type = sec.security_type.value
            r.trading_cycle = sec.trading_cycle.value
            r.quantity_unit = sec.quantity_unit
            r.daily_limit_ratio = sec.daily_limit_ratio

    def list_securities(self) -> list[Security]:
        """列出已落库的全部证券。

        动态股票池的一级兜底：数据源限频时用「上一次成功构建的股票池」，
        比退回 6 只硬编码静态列表更贴近预期（免费源限频是常态，不应让池子骤缩）。
        """
        from common.enums import Board

        with self._session() as s:
            rows = s.scalars(select(m.SecurityRow)).all()
            return [
                Security(
                    symbol=r.symbol,
                    name=r.name,
                    board=Board(r.board),
                    status=SecurityStatus(r.status),
                    price_tick=Decimal(str(r.price_tick)),
                    lot_size=r.lot_size,
                    industry=r.industry,
                    security_type=SecurityType(r.security_type or "STOCK"),
                    trading_cycle=TradingCycle(r.trading_cycle or "T1"),
                    quantity_unit=r.quantity_unit or "股",
                    daily_limit_ratio=(
                        Decimal(str(r.daily_limit_ratio))
                        if r.daily_limit_ratio is not None
                        else None
                    ),
                )
                for r in rows
            ]

    def save_announcement(self, ann: Announcement) -> None:
        with self._session(write=True) as s:
            s.add(
                m.Announcement(
                    symbol=ann.symbol,
                    source=ann.source,
                    publish_time=ann.publish_time,
                    received_time=ann.received_time,
                    title=ann.title,
                    content_ref=ann.content_ref,
                )
            )

    def list_announcements(self, symbol: str | None = None) -> list[Announcement]:
        with self._session() as s:
            stmt = select(m.Announcement)
            if symbol is not None:
                stmt = stmt.where(m.Announcement.symbol == symbol)
            rows = s.scalars(stmt).all()
            return [
                Announcement(
                    symbol=r.symbol,
                    source=r.source,
                    publish_time=r.publish_time,
                    received_time=r.received_time,
                    title=r.title,
                    content_ref=r.content_ref,
                )
                for r in rows
            ]


class SqlAuditRepository(_SessionMixin, AuditRepository):
    """审计与记录仓储（DB）：决策/风控/状态/操作审计。"""

    def save_decision(
        self,
        signal: Signal,
        account_id: str = "sim-default",
        ai: AISuggestion | None = None,
    ) -> None:
        with self._session(write=True) as s:
            s.add(
                m.DecisionRecord(
                    trace_id=signal.trace_id,
                    account_id=account_id,
                    symbol=signal.symbol,
                    signal={
                        "side": signal.side.value,
                        "strength": str(signal.strength),
                        "ts": signal.ts.isoformat(),
                    },
                    basis=signal.reason,
                    data_version=signal.data_version,
                    ai_output=(
                        {
                            "symbol": ai.symbol,
                            "suggested_weight": str(ai.suggested_weight),
                            "rationale": ai.rationale,
                            "references": ai.references,
                            "valid_until": ai.valid_until.isoformat() if ai.valid_until else None,
                            "model_version": ai.model_version,
                            "prompt_version": ai.prompt_version,
                        }
                        if ai is not None
                        else None
                    ),
                    strategy_version=signal.strategy_version,
                )
            )

    def save_intent(self, intent: TradeIntent, account_id: str = "sim-default") -> None:
        with self._session(write=True) as s:
            row = s.scalar(
                select(m.DecisionRecord)
                .where(
                    m.DecisionRecord.account_id == account_id,
                    m.DecisionRecord.trace_id == intent.trace_id,
                )
                .order_by(m.DecisionRecord.id.desc())
                .limit(1)
            )
            if row is not None:
                row.trade_intent = {
                    "symbol": intent.symbol,
                    "side": intent.side.value,
                    "target_qty": intent.target_qty,
                    "ref_price": str(intent.ref_price),
                    "signal_id": intent.signal_id,
                    "ai_suggestion_id": intent.ai_suggestion_id,
                    "valid_until": intent.valid_until.isoformat() if intent.valid_until else None,
                    "ts": intent.ts.isoformat(),
                }

    def save_risk_record(self, decision: RiskDecision, account_id: str = "sim-default") -> None:
        with self._session(write=True) as s:
            s.add(
                m.RiskRecord(
                    account_id=account_id,
                    trace_id=decision.trace_id,
                    checks={"items": decision.checks, "adjusted_qty": decision.adjusted_qty},
                    result=decision.approved,
                    reject_reason=decision.reject_reason,
                    asset_snapshot=(
                        {
                            "net_asset": str(decision.asset_snapshot.net_asset),
                            "available_cash": str(decision.asset_snapshot.available_cash),
                        }
                        if decision.asset_snapshot
                        else None
                    ),
                )
            )

    def log_state_change(self, from_state: str, to_state: str) -> None:
        with self._session(write=True) as s:
            s.add(m.SystemStateLog(from_state=from_state, to_state=to_state))

    def audit(self, actor: str, action: str, before: dict, after: dict) -> None:
        with self._session(write=True) as s:
            s.add(m.AuditLog(actor=actor, action=action, before=before, after=after))

    def list_state_log(self) -> list[dict]:
        with self._session() as s:
            rows = s.scalars(
                select(m.SystemStateLog).order_by(m.SystemStateLog.id.desc()).limit(200)
            ).all()
            return [{"from_state": r.from_state, "to_state": r.to_state, "ts": r.ts} for r in rows]

    def list_audit_logs(self) -> list[dict]:
        with self._session() as s:
            rows = s.scalars(select(m.AuditLog).order_by(m.AuditLog.id.desc()).limit(200)).all()
            return [
                {"actor": r.actor, "action": r.action, "before": r.before, "after": r.after}
                for r in rows
            ]

    def list_decisions(self, account_id: str | None = None) -> list[dict]:
        """决策记录（api AI 决策页用）。"""
        with self._session() as s:
            stmt = select(m.DecisionRecord)
            if account_id is not None:
                stmt = stmt.where(m.DecisionRecord.account_id == account_id)
            rows = s.scalars(stmt.order_by(m.DecisionRecord.id.desc()).limit(200)).all()
            return [
                {
                    "trace_id": r.trace_id,
                    "symbol": r.symbol,
                    "signal": r.signal,
                    "basis": r.basis,
                    "data_version": r.data_version,
                    "strategy_version": r.strategy_version,
                    "ai_output": r.ai_output,
                }
                for r in rows
            ]

    def list_risk_records(self, account_id: str | None = None) -> list[dict]:
        """风控记录（api 风险中心用）。"""
        with self._session() as s:
            stmt = select(m.RiskRecord)
            if account_id is not None:
                stmt = stmt.where(m.RiskRecord.account_id == account_id)
            rows = s.scalars(stmt.order_by(m.RiskRecord.id.desc()).limit(200)).all()
            return [
                {
                    "trace_id": r.trace_id,
                    "checks": (r.checks or {}).get("items", []),
                    "result": r.result,
                    "reject_reason": r.reject_reason,
                }
                for r in rows
            ]

    def get_decision(self, account_id: str, trace_id: str) -> dict | None:
        with self._session() as s:
            row = s.scalar(
                select(m.DecisionRecord)
                .where(
                    m.DecisionRecord.account_id == account_id,
                    m.DecisionRecord.trace_id == trace_id,
                )
                .order_by(m.DecisionRecord.id.desc())
                .limit(1)
            )
            if row is None:
                return None
            return {
                "trace_id": row.trace_id,
                "symbol": row.symbol,
                "signal": row.signal,
                "basis": row.basis,
                "data_version": row.data_version,
                "strategy_version": row.strategy_version,
                "ai_output": row.ai_output,
                "trade_intent": row.trade_intent,
                "created_at": row.created_at,
            }

    def get_risk_record(self, account_id: str, trace_id: str) -> dict | None:
        with self._session() as s:
            row = s.scalar(
                select(m.RiskRecord)
                .where(
                    m.RiskRecord.account_id == account_id,
                    m.RiskRecord.trace_id == trace_id,
                )
                .order_by(m.RiskRecord.id.desc())
                .limit(1)
            )
            if row is None:
                return None
            return {
                "trace_id": row.trace_id,
                "checks": (row.checks or {}).get("items", []),
                "adjusted_qty": (row.checks or {}).get("adjusted_qty", 0),
                "result": row.result,
                "reject_reason": row.reject_reason,
                "asset_snapshot": row.asset_snapshot,
                "created_at": row.created_at,
            }
