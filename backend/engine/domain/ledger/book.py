# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""资金持仓账本（Decimal 记账，支持 T+0/T+1，冻结在途本金+预估费用）。

核心口径（需求 3.10 / tech-spec §3.10）：
- 独立管理 initial_cash / available_cash / frozen_cash / positions
- 买入挂单冻结本金 + 预估费用；成交按增量更新（部分成交不预记全部）
- 已实现收益 realized_pnl（浮盈不计入）；入金/出金/调整不计入收益
- T+1 当日买入次日可卖；T+0 买入成交后立即增加可卖数量
- 预交易可用额度 = available_cash（已扣冻结），保证并发不超仓
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from common.enums import CashFlowType, OrderSide, TradingCycle
from common.errors import ValidationError
from common.models import AccountState, CashFlow, Fill, Position
from engine.dal.repositories import LedgerRepository
from engine.domain.ledger.fees import load_fee_rules
from pkg.astock_rules import calc_fees
from pkg.money import money


class Ledger:
    """账户账本服务。所有金额运算走 Decimal。"""

    def __init__(
        self,
        account_id: str,
        repo: LedgerRepository,
        fee_rules=None,
        trading_cycle: TradingCycle = TradingCycle.T1,
        display_name: str = "",
    ) -> None:
        self.account_id = account_id
        self._repo = repo
        self._fee_rules = fee_rules if fee_rules is not None else load_fee_rules()
        self.trading_cycle = trading_cycle
        self.display_name = display_name

    # ---------- 账户初始化与读取 ----------

    def init_account(self, initial_cash: Decimal) -> None:
        """首次建账或幂等补足基础本金；不重置历史持仓、盈亏与冻结资金。"""
        current = self._repo.load_account(self.account_id)
        if current is None:
            self._repo.save_account(
                self.account_id,
                {
                    "account_id": self.account_id,
                    "display_name": self.display_name,
                    "trading_cycle": self.trading_cycle.value,
                    "initial_cash": money(initial_cash),
                    "available_cash": money(initial_cash),
                    "frozen_cash": Decimal("0.0000"),
                    "realized_pnl": Decimal("0.0000"),
                    "deposit_total": Decimal("0.0000"),
                },
            )
            return
        self._repo.raise_initial_cash_floor(self.account_id, money(initial_cash))
        current = self._repo.load_account(self.account_id) or current
        if (
            current.get("display_name") != self.display_name
            or current.get("trading_cycle") != self.trading_cycle.value
        ):
            current["display_name"] = self.display_name
            current["trading_cycle"] = self.trading_cycle.value
            self._repo.save_account(self.account_id, current)

    def state(self) -> AccountState:
        a = self._repo.load_account(self.account_id)
        if a is None:
            raise ValidationError(f"账户 {self.account_id} 未建账", code="account_not_found")
        return AccountState(
            account_id=self.account_id,
            display_name=str(a.get("display_name") or self.display_name),
            trading_cycle=TradingCycle(a.get("trading_cycle", self.trading_cycle.value)),
            initial_cash=money(a["initial_cash"]),
            available_cash=money(a["available_cash"]),
            frozen_cash=money(a["frozen_cash"]),
            realized_pnl=money(a["realized_pnl"]),
            deposit_total=money(a["deposit_total"]),
        )

    def positions(self) -> list[Position]:
        return self._repo.load_positions(self.account_id)

    def cash_flows(self) -> list[CashFlow]:
        """返回持久化资金流水，供对账侧独立重建交割现金。"""
        return self._repo.list_cash_flows(self.account_id)

    def position(self, symbol: str) -> Position:
        for p in self.positions():
            if p.symbol == symbol:
                return p
        return Position(symbol=symbol)

    def available_cash(self) -> Decimal:
        """预交易可用额度 = 现金 − 冻结（在途挂单本金+预估费用已计入冻结）。"""
        return self.state().available_cash

    # ---------- 费用 ----------

    def estimate_fee(self, side: OrderSide, amount: Decimal, as_of: date) -> Decimal:
        rules = self._fee_rules
        if self.trading_cycle == TradingCycle.T0:
            # 债券、可转债和债券/货币 ETF 不按普通股票卖出印花税口径计费。
            rules = [rule for rule in rules if rule.fee_type == "COMMISSION"]
        return calc_fees(rules, side, amount, as_of)

    def buy_cost(self, price: Decimal, qty: int, as_of: date) -> Decimal:
        """买入所需现金：本金与当日有效的预估费用，与冻结口径一致。"""
        amount = money(price * Decimal(qty))
        return money(amount + self.estimate_fee(OrderSide.BUY, amount, as_of))

    def cash_policy(self, as_of: date) -> dict[str, str]:
        """账户级现金提示；没有逐标的报价时不声称现金一定够买。"""
        minimum_fees = self.estimate_fee(OrderSide.BUY, Decimal("0"), as_of)
        fee_covered = self.available_cash() > minimum_fees
        return {
            "state": "CHECK_PER_ORDER" if fee_covered else "SELL_ONLY",
            "minimum_buy_fees": str(minimum_fees),
            "reason": (
                "每笔买入须足额支付至少一手本金与手续费，现金不足的标的自动跳过。"
                if fee_covered
                else "可用现金不足以支付买入本金与手续费，已暂停买入；继续按策略处理可卖持仓。"
            ),
        }

    def affordable_buy_qty(
        self, price: Decimal, target_qty: int, lot_size: int, as_of: date
    ) -> int:
        """按已扣冻结的现金收敛整手数量，费用也必须足额覆盖。"""
        cash = self.available_cash()
        if price <= 0 or cash <= 0 or target_qty <= 0 or lot_size <= 0:
            return 0
        low, high = 0, target_qty // lot_size
        # 费用随金额单调递增；二分避免小价格/大数量时逐手遍历。
        while low < high:
            mid = (low + high + 1) // 2
            if self.buy_cost(price, mid * lot_size, as_of) <= cash:
                low = mid
            else:
                high = mid - 1
        return low * lot_size

    # ---------- 冻结 / 解冻（买入下单闸门） ----------

    def freeze_for_buy(self, symbol: str, price: Decimal, qty: int, as_of: date) -> Decimal:
        """买入挂单：冻结本金 + 预估费用。返回冻结金额；额度不足抛错。"""
        need = self.buy_cost(price, qty, as_of)
        a = self._repo.load_account(self.account_id)
        avail = money(a["available_cash"])
        if need > avail:
            raise ValidationError(
                f"可用现金不足：需 {need}，可用 {avail}", code="insufficient_cash"
            )
        a["available_cash"] = money(avail - need)
        a["frozen_cash"] = money(Decimal(a["frozen_cash"]) + need)
        self._repo.save_account(self.account_id, a)
        return need

    def unfreeze(self, amount: Decimal) -> None:
        """撤单/拒单/超时未成交：解冻剩余金额回到可用。"""
        a = self._repo.load_account(self.account_id)
        amt = money(amount)
        actual = min(amt, money(a["frozen_cash"]))
        a["frozen_cash"] = money(Decimal(a["frozen_cash"]) - actual)
        a["available_cash"] = money(Decimal(a["available_cash"]) + actual)
        self._repo.save_account(self.account_id, a)

    # ---------- 成交记账（增量） ----------

    def apply_buy_fill(self, fill: Fill, frozen_per_share: Decimal | None = None) -> None:
        """买入成交：T+1 当日不可卖，T+0 当日立即增加可卖数量。"""
        amount = money(fill.price * Decimal(fill.qty))
        cost = money(amount + fill.fee)
        a = self._repo.load_account(self.account_id)
        # 从冻结中扣减实际成本
        a["frozen_cash"] = money(max(Decimal("0"), Decimal(a["frozen_cash"]) - cost))
        self._repo.save_account(self.account_id, a)

        pos = self.position(fill.symbol)
        new_total = pos.total_qty + fill.qty
        # 加权平均成本（含费用摊入）
        old_cost_value = pos.avg_cost * Decimal(pos.total_qty)
        new_cost_value = old_cost_value + cost
        avg_cost = money(new_cost_value / Decimal(new_total)) if new_total > 0 else Decimal("0")
        updated = Position(
            symbol=fill.symbol,
            total_qty=new_total,
            sellable_qty=(
                pos.sellable_qty + fill.qty
                if self.trading_cycle == TradingCycle.T0
                else pos.sellable_qty
            ),
            frozen_qty=pos.frozen_qty,
            avg_cost=avg_cost,
            market_price=fill.price,
        )
        self._repo.save_position(self.account_id, updated)
        self._repo.append_cash_flow(
            self.account_id,
            CashFlow(type=CashFlowType.BUY, amount=amount, ref=fill.broker_trade_id, ts=fill.ts),
        )
        if fill.fee > 0:
            self._repo.append_cash_flow(
                self.account_id,
                CashFlow(
                    type=CashFlowType.FEE, amount=fill.fee, ref=fill.broker_trade_id, ts=fill.ts
                ),
            )

    def apply_sell_fill(self, fill: Fill) -> None:
        """卖出成交：增加可用现金（扣费），减少持仓与可卖，结算已实现收益。"""
        amount = money(fill.price * Decimal(fill.qty))
        proceeds = money(amount - fill.fee)
        a = self._repo.load_account(self.account_id)
        a["available_cash"] = money(Decimal(a["available_cash"]) + proceeds)

        pos = self.position(fill.symbol)
        if fill.qty > pos.sellable_qty:
            raise ValidationError(
                f"{fill.symbol} 可卖数量不足：可卖 {pos.sellable_qty}，卖出 {fill.qty}",
                code="insufficient_sellable",
            )
        # 已实现收益 =（卖价-成本）*数量 - 费用
        realized = money((fill.price - pos.avg_cost) * Decimal(fill.qty) - fill.fee)
        a["realized_pnl"] = money(Decimal(a["realized_pnl"]) + realized)
        self._repo.save_account(self.account_id, a)

        new_total = pos.total_qty - fill.qty
        updated = Position(
            symbol=fill.symbol,
            total_qty=new_total,
            sellable_qty=pos.sellable_qty - fill.qty,
            frozen_qty=pos.frozen_qty,
            avg_cost=pos.avg_cost if new_total > 0 else Decimal("0"),
            market_price=fill.price,
        )
        self._repo.save_position(self.account_id, updated)
        self._repo.append_cash_flow(
            self.account_id,
            CashFlow(type=CashFlowType.SELL, amount=amount, ref=fill.broker_trade_id, ts=fill.ts),
        )
        if fill.fee > 0:
            self._repo.append_cash_flow(
                self.account_id,
                CashFlow(
                    type=CashFlowType.FEE, amount=fill.fee, ref=fill.broker_trade_id, ts=fill.ts
                ),
            )

    # ---------- T+1 结转 ----------

    def settle_t1(self, bought_today: dict[str, int] | None = None) -> None:
        """按账户交易制度结转可卖数量；T+0 始终等于总持仓。"""
        bought_today = bought_today or {}
        for pos in self.positions():
            target_sellable = (
                pos.total_qty
                if self.trading_cycle == TradingCycle.T0
                else max(0, pos.total_qty - bought_today.get(pos.symbol, 0))
            )
            if pos.sellable_qty != target_sellable:
                self._repo.save_position(
                    self.account_id,
                    Position(
                        symbol=pos.symbol,
                        total_qty=pos.total_qty,
                        sellable_qty=target_sellable,
                        frozen_qty=pos.frozen_qty,
                        avg_cost=pos.avg_cost,
                        market_price=pos.market_price,
                    ),
                )

    # ---------- 分红 / 入金 / 出金（不计入收益的分账） ----------

    def deposit(self, amount: Decimal, ts) -> None:
        """追加本金：进可用现金，计入 deposit_total，不计入收益。"""
        a = self._repo.load_account(self.account_id)
        amt = money(amount)
        a["available_cash"] = money(Decimal(a["available_cash"]) + amt)
        a["deposit_total"] = money(Decimal(a["deposit_total"]) + amt)
        self._repo.save_account(self.account_id, a)
        self._repo.append_cash_flow(
            self.account_id, CashFlow(type=CashFlowType.DEPOSIT, amount=amt, ts=ts)
        )

    def dividend(self, symbol: str, amount: Decimal, ts) -> None:
        """现金分红：进可用现金，记入权益（现金分红计入已实现收益）。"""
        a = self._repo.load_account(self.account_id)
        amt = money(amount)
        a["available_cash"] = money(Decimal(a["available_cash"]) + amt)
        a["realized_pnl"] = money(Decimal(a["realized_pnl"]) + amt)
        self._repo.save_account(self.account_id, a)
        self._repo.append_cash_flow(
            self.account_id, CashFlow(type=CashFlowType.DIV, amount=amt, ref=symbol, ts=ts)
        )

    # ---------- 估值 ----------

    def mark_prices(self, prices: dict[str, Decimal]) -> None:
        """更新持仓现价（用于市值与浮盈）。"""
        for pos in self.positions():
            if pos.symbol in prices:
                self._repo.save_position(
                    self.account_id,
                    Position(
                        symbol=pos.symbol,
                        total_qty=pos.total_qty,
                        sellable_qty=pos.sellable_qty,
                        frozen_qty=pos.frozen_qty,
                        avg_cost=pos.avg_cost,
                        market_price=money(prices[pos.symbol]),
                    ),
                )

    def total_position_value(self) -> Decimal:
        return money(sum((p.market_value for p in self.positions()), Decimal("0")))

    def net_asset(self) -> Decimal:
        """净资产 = 可用现金 + 冻结现金 + 持仓市值。"""
        s = self.state()
        return money(s.available_cash + s.frozen_cash + self.total_position_value())
