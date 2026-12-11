"""风险中心路由（tech-spec §4.6）。含风控参数调整（带生效日期，人工审计）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.deps import AccountView, get_account_state
from app.schemas.responses import (
    ResponseModel,
    RiskEventItem,
    RiskParamsPatchReq,
    RiskResp,
)

router = APIRouter()


def _params_dict(state: AccountView) -> dict:
    p = state.risk.params
    return {
        "max_total_position_ratio": str(p.max_total_position_ratio),
        "max_single_stock_ratio": str(p.max_single_stock_ratio),
        "max_single_industry_ratio": str(p.max_single_industry_ratio),
        "allow_leverage": p.allow_leverage,
        "daily_loss_halt_ratio": str(p.daily_loss_halt_ratio),
        "drawdown_warn_ratio": str(p.drawdown_warn_ratio),
        "drawdown_halt_ratio": str(p.drawdown_halt_ratio),
        "effective_date": p.effective_date.isoformat(),
    }


@router.get("/risk", response_model=ResponseModel[RiskResp])
def get_risk(state: AccountView = Depends(get_account_state)) -> ResponseModel[RiskResp]:
    """仓位限制、亏损阈值、异常事件、暂停/恢复记录。"""
    events = [
        RiskEventItem(
            trace_id=r["trace_id"],
            result="approved" if r["result"] else "rejected",
            reject_reason=r["reject_reason"],
            checks=r["checks"],
        )
        for r in state.audit_repo.list_risk_records(state.account_id)
    ]
    return ResponseModel(
        data=RiskResp(params=_params_dict(state), runtime_state="NORMAL", events=events)
    )


@router.patch("/risk/params", response_model=ResponseModel[dict])
def patch_risk_params(
    req: RiskParamsPatchReq, state: AccountView = Depends(get_account_state)
) -> ResponseModel[dict]:
    """调整风控参数（带生效日期）。写审计日志（人工干预）。

    注意：此接口仅供人工干预，AI 无权访问（Hard 边界在 domain 层保证）。
    """
    before = _params_dict(state)
    state.audit_repo.audit(
        actor="user",
        action="patch_risk_params",
        before=before,
        after={
            "param_key": req.param_key,
            "value": req.value,
            "effective_date": req.effective_date,
            "account_id": state.account_id,
        },
    )
    # MVP：仅记录审计，参数生效由 engine 重新加载 risk_params 表实现
    return ResponseModel(data={"accepted": True, "param_key": req.param_key})
