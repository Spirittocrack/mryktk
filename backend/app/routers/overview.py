# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""账户总览路由（tech-spec §4.2）。"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends

from app.deps import AccountView, get_account_state
from app.schemas.responses import (
    CashPolicy,
    OverviewMetrics,
    OverviewResp,
    ResponseModel,
    StatusBar,
    StrategyInfo,
)
from engine.domain.strategy.registry import get_registry
from pkg.config import app_config
from pkg.money import money

router = APIRouter()

_TARGET = Decimal("1000000")


@router.get("/overview", response_model=ResponseModel[OverviewResp])
def get_overview(state: AccountView = Depends(get_account_state)) -> ResponseModel[OverviewResp]:
    """账户健康度与目标进度总览。业务逻辑取自账本 service，路由保持薄层。"""
    acc = state.ledger.state()
    net = state.ledger.net_asset()
    # 累计收益 = 净资产 - 初始本金 - 追加本金（追加本金不计入收益）
    cumulative = money(net - acc.initial_cash - acc.deposit_total)
    progress = (net / _TARGET).quantize(Decimal("0.0001")) if _TARGET > 0 else Decimal("0")

    # 当日盈亏：持仓浮动盈亏合计 + 当日已实现收益（MVP 以浮盈近似当日变动）
    daily_pnl = money(sum((p.float_pnl for p in state.ledger.positions()), Decimal("0")))

    # 市场状态和策略均由后端真实运行配置推导，前端不维护重复文案。
    market_state = _resolve_market_state()
    strategy_name = str(app_config().get("engine", {}).get("strategy", "trend_rs"))
    strategy = get_registry().get(strategy_name) or get_registry().get("trend_rs")

    latest_recon = state.reconciliation_repo.latest_result(state.account_id)

    resp = OverviewResp(
        status_bar=StatusBar(
            account_mode=state.mode.value,
            account_id=state.account_id,
            account_name=state.display_name,
            trading_cycle=state.trading_cycle.value,
            market_state=market_state,
            strategy_state=state.strategy_state,
            strategy=StrategyInfo(**state.strategy_description(strategy)),
            quote_update_time=_latest_quote_time(state),
            broker_connected=True,
            last_recon=(latest_recon["trade_date"].isoformat() if latest_recon else None),
            reconciliation=(
                {
                    "trade_date": latest_recon["trade_date"].isoformat(),
                    "unexplained_diff_count": latest_recon["unexplained_diff_count"],
                    "status": ("CLEAN" if latest_recon["unexplained_diff_count"] == 0 else "DIFF"),
                }
                if latest_recon is not None
                else None
            ),
        ),
        metrics=OverviewMetrics(
            net_asset=str(net),
            available_cash=str(acc.available_cash),
            frozen_cash=str(acc.frozen_cash),
            position_value=str(state.ledger.total_position_value()),
            daily_pnl=str(daily_pnl),
            cumulative_return=str(cumulative),
            max_drawdown="0.0000",
            target_progress=str(progress),
        ),
        quote_stale=state.quote_stale(),
        cash_policy=CashPolicy(
            **state.ledger.cash_policy(datetime.now(ZoneInfo("Asia/Shanghai")).date())
        ),
    )
    return ResponseModel(data=resp)


def _resolve_market_state() -> str:
    """按当前北京时间与交易日历推导市场状态。"""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from engine.orchestration.calendar_loader import build_calendar_for_year
    from engine.orchestration.calendar_state_machine import resolve_state

    now = datetime.now(ZoneInfo("Asia/Shanghai")).replace(tzinfo=None)
    calendar = build_calendar_for_year(now.year)
    return resolve_state(now, calendar).value


def _latest_quote_time(state: AccountView) -> str | None:
    """最近一次成交时间作为数据更新时间参考。"""
    trades = state.order_repo.list_trades(state.account_id)
    if not trades:
        return None
    return max(t.ts for t in trades).isoformat()
