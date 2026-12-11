# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""独立风控引擎（确定性、独立运行）——tech-spec §3.7。

对每条 TradeIntent 做规则检查，输出 RiskDecision{approved, adjusted_qty, reject_reason, asset_snapshot}。
关键：
- AI/策略异常不影响风控运行（不接受 AI 字段写入风控参数）
- 预交易检查计入"已挂出未成交委托"（额度以 available_cash 为准，冻结已扣）
- 仓位/行业/单股上限、日内-2%、回撤8%/10% 拦截
- 行情异常拒依赖该行情的新单（由调用方在传入前置 MarketStaleError，此处提供 blocked_by_market 入口）
"""

from __future__ import annotations

from decimal import Decimal

from common.enums import OrderSide, RiskState
from common.models import AccountSnapshot, RiskDecision, Security, TradeIntent
from engine.domain.risk.params import RiskParams, load_risk_params
from pkg.money import align_lot, money


class RiskEngine:
    """确定性风控。evaluate 不抛业务异常，用 RiskDecision.approved 表达结果。"""

    def __init__(self, params: RiskParams | None = None) -> None:
        self._params = params or load_risk_params()

    @property
    def params(self) -> RiskParams:
        return self._params

    def runtime_state(self, snapshot: AccountSnapshot) -> RiskState:
        """根据当日盈亏与回撤计算风控运行态。"""
        p = self._params
        # daily_pnl_ratio 为负表示亏损
        if snapshot.daily_pnl_ratio <= -p.daily_loss_halt_ratio:
            return RiskState.NEW_OPEN_HALTED
        if snapshot.drawdown_ratio >= p.drawdown_halt_ratio:
            return RiskState.NEW_OPEN_HALTED
        if snapshot.drawdown_ratio >= p.drawdown_warn_ratio:
            return RiskState.DRAWDOWN_WARN
        return RiskState.NORMAL

    def evaluate(
        self,
        intent: TradeIntent,
        snapshot: AccountSnapshot,
        security: Security,
        market_stale: bool = False,
        gateway_healthy: bool = True,
    ) -> RiskDecision:
        """对交易意图做规则检查，返回放行决策与最终数量。"""
        checks: list[str] = []
        p = self._params

        def reject(reason: str) -> RiskDecision:
            return RiskDecision(
                trace_id=intent.trace_id,
                approved=False,
                adjusted_qty=0,
                reject_reason=reason,
                checks=checks,
                asset_snapshot=snapshot,
            )

        # 1) 行情异常 -> 拒依赖该行情的新单
        checks.append("market_fresh")
        if market_stale:
            return reject("行情过期/异常，拒绝依赖该行情的新订单")

        # 2) 交易接口异常 -> 暂停新单
        checks.append("gateway_healthy")
        if not gateway_healthy:
            return reject("交易接口异常，暂停新下单，优先查询与恢复")

        # 卖出：只做可交易性与运行态限制，不受开仓限额约束（减仓有利于风控）
        if intent.side == OrderSide.SELL:
            checks.append("sell_pass")
            return RiskDecision(
                trace_id=intent.trace_id,
                approved=True,
                adjusted_qty=intent.target_qty,
                checks=checks,
                asset_snapshot=snapshot,
            )

        # ---- 以下为买入（新开仓/加仓）约束 ----

        # 3) 运行态：日内-2% / 回撤10% -> 停新开仓
        state = self.runtime_state(snapshot)
        checks.append(f"runtime_state={state.value}")
        if state == RiskState.NEW_OPEN_HALTED:
            return reject(f"风控运行态 {state.value}，停止新开仓")

        # 4) 不使用杠杆：买入本金不得超过可用现金
        checks.append("no_leverage")
        ref_price = intent.ref_price
        if ref_price <= 0:
            return reject("参考价非法")

        # 逐手回退：在各上限内计算最大可买数量
        lot = security.lot_size
        max_qty = align_lot(intent.target_qty, lot)
        if max_qty <= 0:
            return reject("数量不足 1 手")

        net = snapshot.net_asset
        if net <= 0:
            return reject("净资产非正，禁止开仓")

        # 现有该股/行业市值
        cur_stock_val = snapshot.positions_value_by_symbol.get(intent.symbol, Decimal("0"))
        industry = security.industry or intent.symbol
        cur_ind_val = snapshot.positions_value_by_industry.get(industry, Decimal("0"))
        cur_total_val = snapshot.total_position_value

        def value_of(q: int) -> Decimal:
            return money(ref_price * Decimal(q))

        # 逐个上限收敛到最大可买手数
        def within_limits(q: int) -> bool:
            if q <= 0:
                return False
            add = value_of(q)
            # 现金（不加杠杆）
            if add > snapshot.available_cash:
                return False
            # 总仓位 <= 60%
            if cur_total_val + add > money(net * p.max_total_position_ratio):
                return False
            # 单股 <= 10%
            if cur_stock_val + add > money(net * p.max_single_stock_ratio):
                return False
            # 单行业 <= 20%
            if cur_ind_val + add > money(net * p.max_single_industry_ratio):
                return False
            return True

        approved_qty = 0
        q = max_qty
        while q > 0:
            if within_limits(q):
                approved_qty = q
                break
            q -= lot

        if approved_qty <= 0:
            checks.extend(
                ["total_position_limit", "single_stock_limit", "single_industry_limit", "cash_limit"]
            )
            return reject("超出仓位/行业/单股上限或现金不足，全额拒绝")

        checks.extend(
            ["total_position_limit", "single_stock_limit", "single_industry_limit", "cash_limit"]
        )
        return RiskDecision(
            trace_id=intent.trace_id,
            approved=True,
            adjusted_qty=approved_qty,
            reject_reason=None if approved_qty == max_qty else "按限额下调数量",
            checks=checks,
            asset_snapshot=snapshot,
        )
