# free signals: https://194-242-56-10.sslip.io/m/gh
"""回测路由（tech-spec §4.7）：查询/发起回测，支持无 AI vs 加 AI。"""

from __future__ import annotations

from decimal import Decimal

from fastapi import APIRouter, Depends

from app.deps import AccountView, get_account_state
from app.schemas.responses import BacktestResp, BacktestRunReq, ResponseModel
from common.errors import ValidationError
from engine.domain.strategy.registry import get_registry

router = APIRouter()


@router.get("/backtest", response_model=ResponseModel[BacktestResp])
def latest_backtest(state: AccountView = Depends(get_account_state)) -> ResponseModel[BacktestResp]:
    """返回最近一次已持久化的回测结果，页面刷新或服务重启后可恢复。"""
    latest = state.backtest_repo.latest_run(state.account_id)
    return ResponseModel(
        data=(
            BacktestResp(**latest, trading_cycle=state.trading_cycle.value)
            if latest is not None
            else None
        )
    )


@router.post("/backtest", response_model=ResponseModel[BacktestResp])
def run_backtest(
    req: BacktestRunReq, state: AccountView = Depends(get_account_state)
) -> ResponseModel[BacktestResp]:
    """发起回测任务（MVP 同步返回骨架结果；历史数据接入后回放真实 K 线）。

    真正的回放由 backtest.engine.BacktestEngine 执行，需注入历史 K 线与股票池；
    此处校验策略存在性并返回占位结构，历史数据源接入后填充。
    """
    strategy = get_registry().get(req.strategy)
    if strategy is None:
        raise ValidationError(f"未知策略 {req.strategy}")
    if req.ai_mode not in ("NO_AI", "WITH_AI"):
        raise ValidationError("ai_mode 仅支持 NO_AI / WITH_AI")

    resp = BacktestResp(
        ai_mode=req.ai_mode,
        trading_cycle=state.trading_cycle.value,
        strategy_version=strategy.version,
        initial_equity=str(state.profile.initial_cash.quantize(Decimal("0.0001"))),
        final_equity=str(state.profile.initial_cash.quantize(Decimal("0.0001"))),
        metrics={"note": "接入历史数据后由 BacktestEngine 回放填充"},
        equity_curve=[],
    )
    state.backtest_repo.save_run(resp.model_dump(), state.account_id)
    return ResponseModel(data=resp)
