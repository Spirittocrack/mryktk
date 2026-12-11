# free signals: https://194-242-56-10.sslip.io/m/gh
"""委托与成交路由（tech-spec §4.4）。含时间线展开与导出。"""

from __future__ import annotations

import csv
import io

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse

from app.deps import AccountView, get_account_state
from app.schemas.responses import (
    OrderItem,
    OrdersResp,
    OrderTimelineResp,
    PageMeta,
    ResponseModel,
    TradeTimelineItem,
)
from common.errors import NotFoundError

router = APIRouter()


def _iso(value) -> str | None:
    return value.isoformat() if value is not None else None


def _all_orders(state: AccountView) -> list[dict]:
    """全量委托（DB 仓储直接按账户列举，按 id 倒序）。"""
    return state.order_repo.list_all_orders(state.account_id)


@router.get("/orders", response_model=ResponseModel[OrdersResp])
def list_orders(
    state: AccountView = Depends(get_account_state),
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=200),
    symbol: str | None = None,
) -> ResponseModel[OrdersResp]:
    """委托与成交流水，支持分页与按股票筛选。"""
    orders = _all_orders(state)
    if symbol:
        orders = [o for o in orders if o["symbol"] == symbol]
    total = len(orders)
    start = (page - 1) * size
    page_orders = orders[start : start + size]
    names = state.security_names(o["symbol"] for o in page_orders)
    securities = {symbol: state.market_repo.get_security(symbol) for symbol in names}
    fill_times = state.order_repo.latest_fill_times(state.account_id)
    items = [
        OrderItem(
            client_order_id=o["client_order_id"],
            broker_order_id=o.get("broker_order_id"),
            trace_id=o["trace_id"],
            symbol=o["symbol"],
            name=names[o["symbol"]],
            side=o["side"],
            price=str(o["price"]),
            qty=o["qty"],
            filled_qty=o.get("filled_qty", 0),
            status=o["status"],
            filled_at=_iso(fill_times.get(o["client_order_id"])),
            security_type=(
                securities[o["symbol"]].security_type.value if securities[o["symbol"]] else "OTHER"
            ),
            trading_cycle=state.trading_cycle.value,
            quantity_unit=(
                securities[o["symbol"]].quantity_unit if securities[o["symbol"]] else "股"
            ),
        )
        for o in page_orders
    ]
    return ResponseModel(
        data=OrdersResp(items=items, page_meta=PageMeta(page=page, size=size, total=total))
    )


@router.get("/orders/{client_order_id}/timeline", response_model=ResponseModel[OrderTimelineResp])
def order_timeline(
    client_order_id: str, state: AccountView = Depends(get_account_state)
) -> ResponseModel[OrderTimelineResp]:
    """从数据库事实记录重建单笔委托时间线，跨进程、重启后仍可查询。"""
    order = state.order_repo.get_order(client_order_id)
    if order is None or order["account_id"] != state.account_id:
        raise NotFoundError(f"委托 {client_order_id} 不存在")

    trace_id = order["trace_id"]
    timeline: list[TradeTimelineItem] = []
    decision = state.audit_repo.get_decision(state.account_id, trace_id)
    if decision is not None:
        signal = decision.get("signal") or {}
        timeline.append(
            TradeTimelineItem(
                stage="SIGNAL_GENERATED",
                trace_id=trace_id,
                ts=_iso(decision.get("created_at")),
                detail={
                    "symbol": decision["symbol"],
                    "side": signal.get("side"),
                    "strength": signal.get("strength"),
                    "basis": decision.get("basis"),
                    "data_version": decision.get("data_version"),
                    "strategy_version": decision.get("strategy_version"),
                },
            )
        )
        if decision.get("ai_output"):
            timeline.append(
                TradeTimelineItem(
                    stage="AI_ANALYZED",
                    trace_id=trace_id,
                    ts=_iso(decision.get("created_at")),
                    detail=decision["ai_output"],
                )
            )
        if decision.get("trade_intent"):
            timeline.append(
                TradeTimelineItem(
                    stage="INTENT_BUILT",
                    trace_id=trace_id,
                    ts=decision["trade_intent"].get("ts") or _iso(decision.get("created_at")),
                    detail=decision["trade_intent"],
                )
            )

    risk = state.audit_repo.get_risk_record(state.account_id, trace_id)
    if risk is not None:
        timeline.append(
            TradeTimelineItem(
                stage="RISK_DECIDED",
                trace_id=trace_id,
                ts=_iso(risk.get("created_at")),
                detail={
                    "approved": risk["result"],
                    "checks": risk.get("checks", []),
                    "reject_reason": risk.get("reject_reason"),
                    "asset_snapshot": risk.get("asset_snapshot"),
                },
            )
        )

    timeline.append(
        TradeTimelineItem(
            stage="ORDER_SUBMITTED",
            trace_id=trace_id,
            ts=_iso(order.get("created_at")),
            detail={
                "client_order_id": order["client_order_id"],
                "broker_order_id": order.get("broker_order_id"),
                "symbol": order["symbol"],
                "side": order["side"],
                "price": str(order["price"]),
                "qty": order["qty"],
                "filled_qty": order.get("filled_qty", 0),
                "status": order["status"],
            },
        )
    )
    for fill in state.order_repo.list_trades(state.account_id):
        if fill.client_order_id == client_order_id:
            timeline.append(
                TradeTimelineItem(
                    stage="TRADE_FILLED",
                    trace_id=trace_id,
                    ts=fill.ts.isoformat(),
                    detail={
                        "price": str(fill.price),
                        "qty": fill.qty,
                        "fee": str(fill.fee),
                        "trade_id": fill.broker_trade_id,
                    },
                )
            )
    return ResponseModel(data=OrderTimelineResp(client_order_id=client_order_id, timeline=timeline))


@router.get("/orders/export")
def export_orders(state: AccountView = Depends(get_account_state)):
    """导出委托为 CSV（关键页面支持导出）。"""
    buf = io.StringIO()
    writer = csv.writer(buf)
    orders = _all_orders(state)
    names = state.security_names(o["symbol"] for o in orders)
    fill_times = state.order_repo.latest_fill_times(state.account_id)
    writer.writerow(
        [
            "client_order_id",
            "symbol",
            "name",
            "side",
            "price",
            "qty",
            "filled_qty",
            "status",
            "filled_at",
        ]
    )
    for o in orders:
        writer.writerow(
            [
                o["client_order_id"],
                o["symbol"],
                names[o["symbol"]] or "",
                o["side"],
                o["price"],
                o["qty"],
                o.get("filled_qty", 0),
                o["status"],
                _iso(fill_times.get(o["client_order_id"])) or "",
            ]
        )
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=orders.csv"},
    )
