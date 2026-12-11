# free signals: https://194-242-56-10.sslip.io/m/gh
"""跨 api/engine 共享的 Pydantic 数据契约。

金额一律用 Decimal（后端）/ NUMERIC（DB）/ 字符串（对外传输），禁用 float。
每条业务对象带 trace_id 以串联交易时间线（信号->AI->风控->委托->成交）。
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from common.enums import (
    Board,
    CashFlowType,
    OrderSide,
    OrderStatus,
    SecurityStatus,
    SecurityType,
    TradingCycle,
)


class _Model(BaseModel):
    """共享基类：允许 Decimal，序列化时保精度。"""

    model_config = ConfigDict(frozen=False, extra="forbid")


class Security(_Model):
    """证券静态信息 + 状态。"""

    symbol: str
    name: str | None = None
    board: Board = Board.MAIN_SH
    status: SecurityStatus = SecurityStatus.NORMAL
    price_tick: Decimal = Decimal("0.01")  # 最小价格变动单位
    lot_size: int = 100  # 最小申报数量（1 手）
    industry: str | None = None
    security_type: SecurityType = SecurityType.STOCK
    trading_cycle: TradingCycle = TradingCycle.T1
    quantity_unit: str = "股"
    daily_limit_ratio: Decimal | None = None


class Quote(_Model):
    """实时行情快照。stale 标记用于"过期/非实时"显式标注。"""

    symbol: str
    ts: datetime
    price: Decimal
    prev_close: Decimal | None = None
    limit_up: Decimal | None = None
    limit_down: Decimal | None = None
    volume: Decimal = Decimal("0")
    stale: bool = False
    source: str | None = None


class Kline(_Model):
    """K 线（研究可用复权序列，成交结算用当时可交易价格口径）。"""

    symbol: str
    ts: datetime
    freq: str = "1d"
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    data_version: str | None = None


class Announcement(_Model):
    """公告/事件，三时间戳必存（需求 3.2）。"""

    symbol: str
    source: str
    publish_time: datetime
    received_time: datetime
    title: str
    content_ref: str | None = None


class Signal(_Model):
    """策略信号（意图，不是成交）。"""

    trace_id: str
    symbol: str
    side: OrderSide
    strength: Decimal = Decimal("1")  # 信号强度/建议权重方向
    reason: str = ""
    strategy_version: str = ""
    data_version: str | None = None
    ts: datetime


class AISuggestion(_Model):
    """AI 结构化建议（schema 强约束）。仅作分析材料，不得写入风控参数。"""

    trace_id: str
    symbol: str
    suggested_weight: Decimal = Decimal("0")  # [0,1]
    rationale: str = ""
    references: list[str] = Field(default_factory=list)
    valid_until: datetime | None = None
    model_version: str = ""
    prompt_version: str = ""


class TradeIntent(_Model):
    """交易意图：汇聚 Signal + AI 建议，进入风控前不产生任何委托。"""

    trace_id: str
    symbol: str
    side: OrderSide
    target_qty: int  # 期望数量（风控可下调）
    ref_price: Decimal  # 参考价（用于额度预估）
    signal_id: str | None = None
    ai_suggestion_id: str | None = None
    valid_until: datetime | None = None
    ts: datetime


class AccountSnapshot(_Model):
    """风控评估时点的账户资产快照。"""

    account_id: str
    net_asset: Decimal  # 净资产
    available_cash: Decimal  # 可用现金
    frozen_cash: Decimal  # 冻结（含在途挂单本金+预估费用）
    total_position_value: Decimal  # 持仓市值
    daily_pnl_ratio: Decimal = Decimal("0")  # 当日净值涨跌幅
    drawdown_ratio: Decimal = Decimal("0")  # 距历史高点回撤
    positions_value_by_symbol: dict[str, Decimal] = Field(default_factory=dict)
    positions_value_by_industry: dict[str, Decimal] = Field(default_factory=dict)


class RiskDecision(_Model):
    """风控输出：确定性、独立运行。"""

    trace_id: str
    approved: bool
    adjusted_qty: int = 0  # 风控最终放行数量
    reject_reason: str | None = None
    checks: list[str] = Field(default_factory=list)
    asset_snapshot: AccountSnapshot | None = None


class OrderRequest(_Model):
    """下单请求：client_order_id 已先持久化（禁用内存 UUID 直用）。"""

    account_id: str
    client_order_id: str
    trace_id: str
    symbol: str
    side: OrderSide
    price: Decimal
    qty: int


class OrderAck(_Model):
    """网关下单回执。"""

    client_order_id: str
    broker_order_id: str
    status: OrderStatus
    message: str | None = None


class CancelAck(_Model):
    broker_order_id: str
    accepted: bool
    message: str | None = None


class Fill(_Model):
    """成交回报。去重键 (account_id, trade_date, broker_trade_id)。"""

    account_id: str
    broker_order_id: str
    client_order_id: str
    broker_trade_id: str
    trade_date: date
    symbol: str
    side: OrderSide
    price: Decimal
    qty: int
    fee: Decimal = Decimal("0")
    ts: datetime


class OrderStatusView(_Model):
    """query_order 返回的委托状态视图。"""

    client_order_id: str
    broker_order_id: str | None
    status: OrderStatus
    filled_qty: int = 0
    avg_price: Decimal = Decimal("0")


class Position(_Model):
    """持仓：T+1 下 total 与 sellable 分列。"""

    symbol: str
    total_qty: int = 0
    sellable_qty: int = 0
    frozen_qty: int = 0
    avg_cost: Decimal = Decimal("0")
    market_price: Decimal = Decimal("0")

    @property
    def market_value(self) -> Decimal:
        return self.market_price * Decimal(self.total_qty)

    @property
    def float_pnl(self) -> Decimal:
        return (self.market_price - self.avg_cost) * Decimal(self.total_qty)


class AccountState(_Model):
    """账户资金状态（账本对外快照）。"""

    account_id: str
    display_name: str = ""
    trading_cycle: TradingCycle = TradingCycle.T1
    initial_cash: Decimal
    available_cash: Decimal
    frozen_cash: Decimal
    realized_pnl: Decimal = Decimal("0")  # 已实现收益（浮盈不计入）
    deposit_total: Decimal = Decimal("0")  # 追加本金累计（不计入收益）


class CashFlow(_Model):
    type: CashFlowType
    amount: Decimal
    ref: str | None = None
    ts: datetime


class SettlementData(_Model):
    """日终交割数据（对账用）。"""

    account_id: str
    trade_date: date
    cash_balance: Decimal
    positions: list[Position] = Field(default_factory=list)
    fills: list[Fill] = Field(default_factory=list)
