"""系统设置路由（tech-spec §4.8）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.deps import AccountView, get_account_state
from app.schemas.responses import ResponseModel, SettingsResp
from engine.domain.strategy.registry import get_registry
from pkg.config import app_config, datasource_config

router = APIRouter()


@router.get("/settings", response_model=ResponseModel[SettingsResp])
def get_settings(state: AccountView = Depends(get_account_state)) -> ResponseModel[SettingsResp]:
    """数据源、策略配置、账户连接、运行状态。凭证不外露（仅名称/用途）。"""
    ds = datasource_config()
    strategy_name = str(app_config().get("engine", {}).get("strategy", "trend_rs"))
    strategy = get_registry().get(strategy_name) or get_registry().get("trend_rs")
    # 数据源仅暴露名称/优先级/开关，不含 token 等凭证
    safe_sources = [
        {
            "name": s.get("name"),
            "kind": s.get("kind"),
            "priority": s.get("priority"),
            "enabled": s.get("enabled"),
        }
        for s in ds.get("sources", [])
    ]
    return ResponseModel(
        data=SettingsResp(
            datasources={"sources": safe_sources},
            strategy={**state.strategy_description(strategy), "default": strategy.name},
            account={
                "account_id": state.account_id,
                "display_name": state.display_name,
                "mode": state.mode.value,
                "trading_cycle": state.trading_cycle.value,
                "initial_cash": str(state.ledger.state().initial_cash),
                "eligible_security_types": [
                    item.value for item in state.profile.eligible_security_types
                ],
            },
            runtime_state=state.strategy_state,
        )
    )
