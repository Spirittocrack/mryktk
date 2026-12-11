# free signals: https://194-242-56-10.sslip.io/m/gh
"""内存版 Repository 实现。

用途：
1. 单元测试无需真实 PostgreSQL 即可覆盖幂等/去重/对账等验收硬指标；
2. SimBrokerAdapter 与 engine 在本地跑通全链路。

关键：在内存实现中同样以唯一键强制去重（对应 DB UNIQUE 约束），
保证"重复回报不重复记账"的行为在测试与生产口径一致。
"""

from __future__ import annotations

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


class InMemoryOrderRepository(OrderRepository):
    def __init__(self) -> None:
        self._orders: dict[str, dict] = {}
        self._sequences: dict[str, int] = {}
        # 成交去重键集合：(account_id, trade_date, broker_trade_id)
        self._trade_keys: set[tuple[str, date, str]] = set()
        self._trades: list[Fill] = []

    def save_order(self, req: OrderRequest, status: str) -> None:
        # 模拟 UNIQUE(account_id, client_order_id)：重复 client_order_id 视为已存在
        if req.client_order_id in self._orders:
            return
        self._orders[req.client_order_id] = {
            "account_id": req.account_id,
            "client_order_id": req.client_order_id,
            "broker_order_id": None,
            "trace_id": req.trace_id,
            "symbol": req.symbol,
            "side": req.side.value,
            "price": req.price,
            "qty": req.qty,
            "filled_qty": 0,
            "reserved_cash": 0,
            "status": status,
        }

    def update_order_status(
        self, client_order_id: str, status: str, broker_order_id: str | None = None
    ) -> None:
        o = self._orders.get(client_order_id)
        if o is None:
            return
        o["status"] = status
        if broker_order_id is not None:
            o["broker_order_id"] = broker_order_id

    def set_reserved_cash(self, client_order_id: str, amount) -> None:
        order = self._orders.get(client_order_id)
        if order is not None:
            order["reserved_cash"] = amount

    @staticmethod
    def _to_dict(order: dict) -> dict:
        item = dict(order)
        item["status"] = reconcile_order_status(
            item["status"],
            item["qty"],
            item.get("filled_qty", 0),
            item.get("broker_order_id"),
        )
        return item

    def get_order(self, client_order_id: str) -> dict | None:
        order = self._orders.get(client_order_id)
        return self._to_dict(order) if order else None

    def list_open_orders(self, account_id: str) -> list[dict]:
        terminal = {"FILLED", "CANCELLED", "REJECTED", "EXPIRED"}
        orders = [
            self._to_dict(order)
            for order in self._orders.values()
            if order["account_id"] == account_id
        ]
        return [order for order in orders if order["status"] not in terminal]

    def list_all_orders(self, account_id: str) -> list[dict]:
        return [
            self._to_dict(order)
            for order in reversed(list(self._orders.values()))
            if order["account_id"] == account_id
        ]

    def exists_trade(self, account_id: str, trade_date: date, broker_trade_id: str) -> bool:
        return (account_id, trade_date, broker_trade_id) in self._trade_keys

    def save_trade(self, fill: Fill) -> bool:
        key = (fill.account_id, fill.trade_date, fill.broker_trade_id)
        if key in self._trade_keys:
            return False  # 去重命中，不重复记账
        self._trade_keys.add(key)
        self._trades.append(fill)
        # 累加委托已成交数量
        o = self._orders.get(fill.client_order_id)
        if o is not None:
            o["filled_qty"] += fill.qty
            o["reserved_cash"] = max(
                Decimal("0"),
                Decimal(o.get("reserved_cash", 0)) - (fill.price * Decimal(fill.qty) + fill.fee),
            )
            o["status"] = "FILLED" if o["filled_qty"] >= o["qty"] else "PARTIALLY_FILLED"
        return True

    def list_trades(self, account_id: str) -> list[Fill]:
        return [f for f in self._trades if f.account_id == account_id]

    def latest_fill_times(self, account_id: str) -> dict[str, datetime]:
        result: dict[str, datetime] = {}
        for fill in self.list_trades(account_id):
            current = result.get(fill.client_order_id)
            if current is None or fill.ts > current:
                result[fill.client_order_id] = fill.ts
        return result

    def reserve_client_order_id(self, account_id: str, trace_id: str) -> str:
        sequence = self._sequences.get(account_id, 1)
        self._sequences[account_id] = sequence + 1
        return f"CO-{account_id}-{sequence:012d}"


class InMemoryLedgerRepository(LedgerRepository):
    def __init__(self) -> None:
        self._accounts: dict[str, dict] = {}
        self._positions: dict[str, dict[str, Position]] = {}
        self._cash_flows: dict[str, list[CashFlow]] = {}

    def load_account(self, account_id: str) -> dict | None:
        a = self._accounts.get(account_id)
        return dict(a) if a else None

    def save_account(self, account_id: str, state: dict) -> None:
        self._accounts[account_id] = dict(state)

    def raise_initial_cash_floor(self, account_id: str, target: Decimal) -> bool:
        account = self._accounts.get(account_id)
        target = Decimal(str(target))
        if account is None or Decimal(account["initial_cash"]) >= target:
            return False
        delta = target - Decimal(account["initial_cash"])
        account["initial_cash"] = target
        account["available_cash"] = Decimal(account["available_cash"]) + delta
        return True

    def load_positions(self, account_id: str) -> list[Position]:
        return list(self._positions.get(account_id, {}).values())

    def save_position(self, account_id: str, pos: Position) -> None:
        self._positions.setdefault(account_id, {})[pos.symbol] = pos

    def append_cash_flow(self, account_id: str, flow: CashFlow) -> None:
        self._cash_flows.setdefault(account_id, []).append(flow)

    def list_cash_flows(self, account_id: str) -> list[CashFlow]:
        return list(self._cash_flows.get(account_id, []))


class InMemoryRuntimeStateRepository(RuntimeStateRepository):
    def __init__(self) -> None:
        self._state: dict[str, dict] = {}
        self._commands: list[dict] = []
        self._next_command_id = 1

    def load(self, account_id: str) -> dict:
        return dict(
            self._state.get(
                account_id,
                {
                    "new_orders_allowed": True,
                    "last_settled_date": None,
                    "last_decision_at": None,
                },
            )
        )

    def _update(self, account_id: str, **values) -> None:
        state = self.load(account_id)
        state.update(values)
        self._state[account_id] = state

    def set_new_orders_allowed(self, account_id: str, allowed: bool) -> None:
        self._update(account_id, new_orders_allowed=allowed)

    def set_last_settled_date(self, account_id: str, value: date) -> None:
        self._update(account_id, last_settled_date=value)

    def set_last_decision_at(self, account_id: str, value: datetime) -> None:
        self._update(account_id, last_decision_at=value)

    def enqueue_control(self, account_id: str, command: str, issued_by: str) -> int:
        command_id = self._next_command_id
        self._next_command_id += 1
        self._commands.append(
            {
                "id": command_id,
                "account_id": account_id,
                "command": command,
                "status": "PENDING",
                "issued_by": issued_by,
            }
        )
        return command_id

    def list_pending_controls(self, account_id: str) -> list[dict]:
        return [
            {"id": item["id"], "command": item["command"]}
            for item in self._commands
            if item["account_id"] == account_id and item["status"] == "PENDING"
        ]

    def mark_control(self, command_id: int, status: str) -> None:
        for item in self._commands:
            if item["id"] == command_id:
                item["status"] = status
                return


class InMemoryReconciliationRepository(ReconciliationRepository):
    def __init__(self) -> None:
        self._results: dict[tuple[str, date], dict] = {}

    def save_result(
        self,
        account_id: str,
        trade_date: date,
        diffs: list[dict],
        unexplained_diff_count: int,
    ) -> None:
        self._results[(account_id, trade_date)] = {
            "account_id": account_id,
            "trade_date": trade_date,
            "diffs": list(diffs),
            "unexplained_diff_count": unexplained_diff_count,
        }

    def latest_result(self, account_id: str) -> dict | None:
        rows = [
            result
            for (stored_account_id, _), result in self._results.items()
            if stored_account_id == account_id
        ]
        return dict(max(rows, key=lambda item: item["trade_date"])) if rows else None


class InMemoryBacktestRepository(BacktestRepository):
    def __init__(self) -> None:
        self._runs: list[dict] = []

    def save_run(self, result: dict, account_id: str = "sim-default") -> int:
        item = {**result, "account_id": account_id}
        item["id"] = len(self._runs) + 1
        self._runs.append(item)
        return item["id"]

    def latest_run(self, account_id: str = "sim-default") -> dict | None:
        matching = [
            item for item in self._runs if item.get("account_id", "sim-default") == account_id
        ]
        return dict(matching[-1]) if matching else None


class InMemoryMarketRepository(MarketRepository):
    def __init__(self, securities: dict[str, Security] | None = None) -> None:
        self._securities: dict[str, Security] = dict(securities or {})
        self._announcements: list[Announcement] = []

    def add_security(self, sec: Security) -> None:
        self._securities[sec.symbol] = sec

    def get_security(self, symbol: str) -> Security | None:
        return self._securities.get(symbol)

    def list_securities(self) -> list[Security]:
        return list(self._securities.values())

    def save_announcement(self, ann: Announcement) -> None:
        self._announcements.append(ann)

    def list_announcements(self, symbol: str | None = None) -> list[Announcement]:
        if symbol is None:
            return list(self._announcements)
        return [a for a in self._announcements if a.symbol == symbol]


class InMemoryAuditRepository(AuditRepository):
    def __init__(self) -> None:
        self._decisions: list[tuple[str, Signal, AISuggestion | None]] = []
        self._risk_records: list[tuple[str, RiskDecision]] = []
        self._intents: dict[tuple[str, str], TradeIntent] = {}
        self._state_log: list[dict] = []
        self._audit_logs: list[dict] = []

    def save_decision(
        self,
        signal: Signal,
        account_id: str = "sim-default",
        ai: AISuggestion | None = None,
    ) -> None:
        self._decisions.append((account_id, signal, ai))

    def save_intent(self, intent: TradeIntent, account_id: str = "sim-default") -> None:
        self._intents[(account_id, intent.trace_id)] = intent

    def save_risk_record(self, decision: RiskDecision, account_id: str = "sim-default") -> None:
        self._risk_records.append((account_id, decision))

    def log_state_change(self, from_state: str, to_state: str) -> None:
        self._state_log.append({"from_state": from_state, "to_state": to_state})

    def audit(self, actor: str, action: str, before: dict, after: dict) -> None:
        self._audit_logs.append(
            {"actor": actor, "action": action, "before": before, "after": after}
        )

    def list_state_log(self) -> list[dict]:
        return list(self._state_log)

    def list_audit_logs(self) -> list[dict]:
        return list(self._audit_logs)

    def list_decisions(self, account_id: str | None = None) -> list[dict]:
        rows = self._decisions
        if account_id is not None:
            rows = [row for row in rows if row[0] == account_id]
        return [
            {
                "trace_id": signal.trace_id,
                "symbol": signal.symbol,
                "signal": {
                    "side": signal.side.value,
                    "strength": str(signal.strength),
                    "ts": signal.ts.isoformat(),
                },
                "basis": signal.reason,
                "data_version": signal.data_version,
                "strategy_version": signal.strategy_version,
                "trade_intent": (
                    {
                        "symbol": intent.symbol,
                        "side": intent.side.value,
                        "target_qty": intent.target_qty,
                        "ref_price": str(intent.ref_price),
                        "signal_id": intent.signal_id,
                        "ai_suggestion_id": intent.ai_suggestion_id,
                        "valid_until": intent.valid_until.isoformat()
                        if intent.valid_until
                        else None,
                        "ts": intent.ts.isoformat(),
                    }
                    if (intent := self._intents.get((account_id, signal.trace_id))) is not None
                    else None
                ),
                "ai_output": (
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
            }
            for _, signal, ai in rows
        ]

    def list_risk_records(self, account_id: str | None = None) -> list[dict]:
        rows = self._risk_records
        if account_id is not None:
            rows = [row for row in rows if row[0] == account_id]
        return [
            {
                "trace_id": decision.trace_id,
                "checks": decision.checks,
                "adjusted_qty": decision.adjusted_qty,
                "result": decision.approved,
                "reject_reason": decision.reject_reason,
            }
            for _, decision in rows
        ]

    def get_decision(self, account_id: str, trace_id: str) -> dict | None:
        return next(
            (row for row in self.list_decisions(account_id) if row["trace_id"] == trace_id),
            None,
        )

    def get_risk_record(self, account_id: str, trace_id: str) -> dict | None:
        return next(
            (row for row in self.list_risk_records(account_id) if row["trace_id"] == trace_id),
            None,
        )

    @property
    def decisions(self) -> list[Signal]:
        return [signal for _, signal, _ in self._decisions]

    @property
    def risk_records(self) -> list[RiskDecision]:
        return [decision for _, decision in self._risk_records]
