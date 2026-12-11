# free signals: https://194-242-56-10.sslip.io/m/gh
"""对外 API 的 Pydantic 响应模型（tech-spec §4）。

采纳 AgentKnow doc_3930：每个接口专属 Resp 模型，不复用；统一响应结构；金额以字符串传输保精度。
"""

from __future__ import annotations

from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict

T = TypeVar("T")


class ResponseModel(BaseModel, Generic[T]):
    """统一响应结构。"""

    code: int = 0
    message: str = "ok"
    data: T | None = None


class PageMeta(BaseModel):
    page: int
    size: int
    total: int


class StrategyInfo(BaseModel):
    name: str
    display_name: str
    version: str
    summary: str
    rules: list[str]


class ReconciliationStatus(BaseModel):
    trade_date: str
    unexplained_diff_count: int
    status: Literal["CLEAN", "DIFF"]


class StatusBar(BaseModel):
    """总览顶部状态栏。"""

    account_mode: str  # SIM / LIVE（醒目区分模拟/实盘）
    account_id: str = "sim-default"
    account_name: str = "T+1 股票账户"
    trading_cycle: Literal["T0", "T1"] = "T1"
    market_state: str
    strategy_state: str
    strategy: StrategyInfo
    quote_update_time: str | None = None
    broker_connected: bool = False
    last_recon: str | None = None
    reconciliation: ReconciliationStatus | None = None


class OverviewMetrics(BaseModel):
    net_asset: str
    available_cash: str
    frozen_cash: str
    position_value: str
    daily_pnl: str
    cumulative_return: str
    max_drawdown: str
    target_progress: str  # 净资产 vs 100 万


class CashPolicy(BaseModel):
    state: Literal["SELL_ONLY", "CHECK_PER_ORDER"]
    minimum_buy_fees: str
    reason: str


class OverviewResp(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status_bar: StatusBar
    metrics: OverviewMetrics
    quote_stale: bool = False  # 行情断线时前端据此标注"过期/非实时"
    cash_policy: CashPolicy


class PositionItem(BaseModel):
    symbol: str
    name: str | None = None
    total_qty: int
    sellable_qty: int
    frozen_qty: int
    avg_cost: str
    market_price: str
    float_pnl: str
    position_ratio: str
    risk_state: str = "NORMAL"
    security_type: str = "STOCK"
    trading_cycle: Literal["T0", "T1"] = "T1"
    quantity_unit: str = "股"


class PositionsResp(BaseModel):
    items: list[PositionItem]


class OrderItem(BaseModel):
    client_order_id: str
    broker_order_id: str | None
    trace_id: str
    symbol: str
    name: str | None = None
    side: str
    price: str
    qty: int
    filled_qty: int
    status: str
    filled_at: str | None = None
    security_type: str = "STOCK"
    trading_cycle: Literal["T0", "T1"] = "T1"
    quantity_unit: str = "股"


class OrdersResp(BaseModel):
    items: list[OrderItem]
    page_meta: PageMeta


class TradeTimelineItem(BaseModel):
    """交易时间线一环。"""

    stage: str  # signal / ai / risk / order / fill
    trace_id: str
    ts: str | None = None
    detail: dict


class OrderTimelineResp(BaseModel):
    client_order_id: str
    timeline: list[TradeTimelineItem]


class AIDecisionItem(BaseModel):
    trace_id: str
    symbol: str
    name: str | None = None
    basis: str
    references: list[str]
    generated_at: str | None
    strategy_version: str
    model_version: str
    prompt_version: str
    valid_until: str | None
    risk_result: str
    related_order: str | None = None


class AIDecisionsResp(BaseModel):
    items: list[AIDecisionItem]


class RiskEventItem(BaseModel):
    trace_id: str
    result: str
    reject_reason: str | None
    checks: list[str]


class RiskResp(BaseModel):
    params: dict
    runtime_state: str
    events: list[RiskEventItem]


class ControlReq(BaseModel):
    """干预指令请求（专属 Req）。"""

    model_config = ConfigDict(extra="forbid")
    reason: str | None = None


class ControlResp(BaseModel):
    result: dict


class RiskParamsPatchReq(BaseModel):
    """调风控参数（带生效日期）。AI 无权走此接口——仅人工干预。"""

    model_config = ConfigDict(extra="forbid")
    param_key: str
    value: str
    effective_date: str


class BacktestRunReq(BaseModel):
    model_config = ConfigDict(extra="forbid")
    strategy: str = "trend_rs"
    ai_mode: str = "NO_AI"  # NO_AI / WITH_AI


class BacktestResp(BaseModel):
    ai_mode: str
    trading_cycle: Literal["T0", "T1"] = "T1"
    strategy_version: str
    initial_equity: str
    final_equity: str
    metrics: dict
    equity_curve: list[str]


class SettingsResp(BaseModel):
    datasources: dict
    strategy: dict
    account: dict
    runtime_state: str


class SettingsPatchReq(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str
    value: str


# ---------- 自选股 / 个股详情 ----------


class SearchHitItem(BaseModel):
    """搜索联想单条结果。"""

    symbol: str
    name: str
    market_label: str
    security_type: str = "STOCK"
    trading_cycle: Literal["T0", "T1"] = "T1"


class SecuritySearchResp(BaseModel):
    """GET /securities/search 响应。"""

    items: list[SearchHitItem]


class WatchlistQuoteItem(BaseModel):
    """自选股列表行（金额字符串传输保精度）。"""

    symbol: str
    name: str | None = None
    note: str | None = None
    price: str | None = None
    prev_close: str | None = None
    change: str | None = None
    change_pct: str | None = None
    volume: str | None = None
    stale: bool = False
    security_type: str = "STOCK"
    trading_cycle: Literal["T0", "T1"] = "T1"
    quantity_unit: str = "股"


class WatchlistResp(BaseModel):
    """GET /watchlist 响应。"""

    items: list[WatchlistQuoteItem]


class WatchlistAddReq(BaseModel):
    """POST /watchlist 请求。"""

    model_config = ConfigDict(extra="forbid")

    symbol: str
    name: str | None = None
    note: str | None = None


class WatchlistAddResp(BaseModel):
    """POST /watchlist 响应。added=False 表示已存在（幂等）。"""

    symbol: str
    added: bool


class WatchlistRemoveResp(BaseModel):
    """DELETE /watchlist/{symbol} 响应。"""

    symbol: str
    removed: bool


class KlineBar(BaseModel):
    """单根 K 线（OHLCV，字符串传输保精度）。"""

    ts: str
    open: str
    high: str
    low: str
    close: str
    volume: str


class SecurityDetailResp(BaseModel):
    """GET /securities/{symbol}/detail 响应。

    indicators 为指标快照（键见 features.indicator_snapshot），值已转字符串；
    缺数据的指标为 null，前端按缺省渲染。
    """

    symbol: str
    name: str | None = None
    freq: str
    price: str | None = None
    prev_close: str | None = None
    change_pct: str | None = None
    stale: bool = False
    bars: list[KlineBar]
    indicators: dict[str, object]
    conviction: str | None = None
    conviction_reason: str = ""
    security_type: str = "STOCK"
    trading_cycle: Literal["T0", "T1"] = "T1"
    quantity_unit: str = "股"
