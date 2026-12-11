# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""持仓路由（tech-spec §4.3）。"""

from __future__ import annotations

from decimal import Decimal

from fastapi import APIRouter, Depends

from app.deps import AccountView, get_account_state
from app.schemas.responses import PositionItem, PositionsResp, ResponseModel
from pkg.money import money

router = APIRouter()


@router.get("/positions", response_model=ResponseModel[PositionsResp])
def list_positions(state: AccountView = Depends(get_account_state)) -> ResponseModel[PositionsResp]:
    """持仓明细：总量/可卖/冻结/成本/现价/浮盈亏/仓位占比。"""
    net = state.ledger.net_asset()
    positions = state.ledger.positions()
    names = state.security_names(p.symbol for p in positions)
    securities = {symbol: state.market_repo.get_security(symbol) for symbol in names}
    items: list[PositionItem] = []
    for p in positions:
        ratio = (p.market_value / net).quantize(Decimal("0.0001")) if net > 0 else Decimal("0")
        items.append(
            PositionItem(
                symbol=p.symbol,
                name=names[p.symbol],
                total_qty=p.total_qty,
                sellable_qty=p.sellable_qty,
                frozen_qty=p.frozen_qty,
                avg_cost=str(p.avg_cost),
                market_price=str(p.market_price),
                float_pnl=str(money(p.float_pnl)),
                position_ratio=str(ratio),
                security_type=(
                    securities[p.symbol].security_type.value if securities[p.symbol] else "OTHER"
                ),
                trading_cycle=state.trading_cycle.value,
                quantity_unit=(
                    securities[p.symbol].quantity_unit if securities[p.symbol] else "股"
                ),
            )
        )
    return ResponseModel(data=PositionsResp(items=items))
