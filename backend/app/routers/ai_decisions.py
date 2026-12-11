"""AI 决策路由（tech-spec §4.5）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.deps import AccountView, get_account_state
from app.schemas.responses import AIDecisionItem, AIDecisionsResp, ResponseModel

router = APIRouter()


@router.get("/ai-decisions", response_model=ResponseModel[AIDecisionsResp])
def list_ai_decisions(
    state: AccountView = Depends(get_account_state),
) -> ResponseModel[AIDecisionsResp]:
    """透明呈现每条信号的来龙去脉（依据/引用/版本/有效期/风控结果）。"""
    # 风控结果按 trace_id 关联
    risk_by_trace = {r["trace_id"]: r for r in state.audit_repo.list_risk_records(state.account_id)}
    decisions = state.audit_repo.list_decisions(state.account_id)
    names = state.security_names(d["symbol"] for d in decisions)
    items: list[AIDecisionItem] = []
    for d in decisions:
        trace_id = d["trace_id"]
        risk = risk_by_trace.get(trace_id)
        sig = d.get("signal") or {}
        ai_out = d.get("ai_output") or {}
        items.append(
            AIDecisionItem(
                trace_id=trace_id,
                symbol=d["symbol"],
                name=names[d["symbol"]],
                basis=d.get("basis") or "",
                references=ai_out.get("references", []),
                generated_at=sig.get("ts"),
                strategy_version=d.get("strategy_version") or "",
                model_version=ai_out.get("model_version", ""),
                prompt_version=ai_out.get("prompt_version", ""),
                valid_until=ai_out.get("valid_until"),
                risk_result=(
                    ("approved" if risk["result"] else f"rejected: {risk['reject_reason']}")
                    if risk
                    else ""
                ),
            )
        )
    return ResponseModel(data=AIDecisionsResp(items=items))
