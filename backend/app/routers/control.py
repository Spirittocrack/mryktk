# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""干预控制路由（tech-spec §4）：pause / resume / emergency-stop。

api 不直接下单；控制指令与最终开仓状态先落库，由 engine 消费。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.deps import AccountView, get_account_state
from app.schemas.responses import ControlReq, ControlResp, ResponseModel
from common.enums import ControlCommand

router = APIRouter()


@router.post("/control/pause", response_model=ResponseModel[ControlResp])
def pause(
    req: ControlReq, state: AccountView = Depends(get_account_state)
) -> ResponseModel[ControlResp]:
    """暂停新开仓。"""
    result = state.control.submit(ControlCommand.PAUSE)
    state.audit_repo.audit(
        "user", "pause", {}, {"reason": req.reason, "account_id": state.account_id}
    )
    return ResponseModel(data=ControlResp(result=result))


@router.post("/control/resume", response_model=ResponseModel[ControlResp])
def resume(
    req: ControlReq, state: AccountView = Depends(get_account_state)
) -> ResponseModel[ControlResp]:
    """恢复策略运行。"""
    result = state.control.submit(ControlCommand.RESUME)
    state.audit_repo.audit(
        "user", "resume", {}, {"reason": req.reason, "account_id": state.account_id}
    )
    return ResponseModel(data=ControlResp(result=result))


@router.post("/control/emergency-stop", response_model=ResponseModel[ControlResp])
def emergency_stop(
    req: ControlReq, state: AccountView = Depends(get_account_state)
) -> ResponseModel[ControlResp]:
    """紧急停止：停新单 + 撤可撤单 + 继续收报（不杀进程、不清仓）。"""
    result = state.control.submit(ControlCommand.EMERGENCY_STOP)
    state.audit_repo.audit(
        "user", "emergency_stop", {}, {"reason": req.reason, "account_id": state.account_id}
    )
    return ResponseModel(data=ControlResp(result=result))
