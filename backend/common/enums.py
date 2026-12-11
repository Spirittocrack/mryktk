# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""跨 api/engine 共享的枚举定义。

集中定义交易域枚举，保证 backtest / sim / ledger / api 口径一致，避免字符串字面量分叉。
"""

from __future__ import annotations

from enum import Enum


class TradingCycle(str, Enum):
    """账户交易制度。T+0 与 T+1 资金、持仓和订单完全隔离。"""

    T0 = "T0"
    T1 = "T1"


class SecurityType(str, Enum):
    """证券类型；交易制度以证券元数据为准，不按名称或代码模糊猜测。"""

    STOCK = "STOCK"
    BOND = "BOND"
    CONVERTIBLE_BOND = "CONVERTIBLE_BOND"
    BOND_ETF = "BOND_ETF"
    MONEY_ETF = "MONEY_ETF"
    OTHER = "OTHER"


class AccountMode(str, Enum):
    """账户模式：模拟盘与实盘物理隔离。"""

    SIM = "SIM"
    LIVE = "LIVE"


class OrderSide(str, Enum):
    """委托方向。"""

    BUY = "BUY"
    SELL = "SELL"


class OrderStatus(str, Enum):
    """委托状态机取值（tech-spec §7）。

    CREATED -> SUBMITTED -> ACKED -> PARTIALLY_FILLED -> FILLED
                                   \\-> CANCELLED / REJECTED / EXPIRED
    """

    CREATED = "CREATED"
    SUBMITTED = "SUBMITTED"
    ACKED = "ACKED"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"


TERMINAL_ORDER_STATUS = frozenset(
    {OrderStatus.FILLED, OrderStatus.CANCELLED, OrderStatus.REJECTED, OrderStatus.EXPIRED}
)


class SecurityStatus(str, Enum):
    """证券状态，用于停牌/风险警示前置校验。"""

    NORMAL = "NORMAL"
    ST = "ST"  # 风险警示
    HALT = "HALT"  # 停牌
    DELISTED = "DELISTED"


class SystemState(str, Enum):
    """交易时段状态机（北京时间，tech-spec §3.1）。"""

    PRE_OPEN = "PRE_OPEN"  # 08:45-09:15 盘前检查/同步/恢复
    AUCTION_OPEN = "AUCTION_OPEN"  # 09:15-09:25 仅识别集合竞价
    PRE_CONT = "PRE_CONT"  # 09:25-09:30 准备连续竞价
    CONTINUOUS_AM = "CONTINUOUS_AM"  # 09:30-11:30
    LUNCH = "LUNCH"  # 11:30-13:00 维持查询、停撮合
    CONTINUOUS_PM = "CONTINUOUS_PM"  # 13:00-14:57
    AUCTION_CLOSE = "AUCTION_CLOSE"  # 14:57-15:00 仅识别
    POST_CLOSE = "POST_CLOSE"  # 盘后初步对账+日报
    FINAL_RECON = "FINAL_RECON"  # 券商日终数据可用后最终对账
    MAINTENANCE = "MAINTENANCE"  # 非交易日：数据维护/研究/回测


class TradingGate(str, Enum):
    """下单闸门状态：重启必经 RECOVERING -> TRADING_ENABLED（防重复下单）。"""

    RECOVERING = "RECOVERING"
    TRADING_ENABLED = "TRADING_ENABLED"


class RiskState(str, Enum):
    """风控运行态，与下单闸门叠加。"""

    NORMAL = "NORMAL"
    NEW_OPEN_HALTED = "NEW_OPEN_HALTED"  # 日内 -2% / 回撤 10%
    DRAWDOWN_WARN = "DRAWDOWN_WARN"  # 回撤 8%


class CashFlowType(str, Enum):
    """资金流水分账类型（收益口径关键：入金/出金/调整不计入收益）。"""

    BUY = "BUY"
    SELL = "SELL"
    FEE = "FEE"
    DIV = "DIV"  # 分红
    DEPOSIT = "DEPOSIT"  # 入金（追加本金，不计入收益）
    WITHDRAW = "WITHDRAW"
    ADJUST = "ADJUST"


class ControlCommand(str, Enum):
    """api -> engine 干预指令。"""

    PAUSE = "PAUSE"
    RESUME = "RESUME"
    EMERGENCY_STOP = "EMERGENCY_STOP"


class EventType(str, Enum):
    """事件总线事件类型（tech-spec §5.1），每事件带 trace_id 串联时间线。"""

    MARKET_TICK = "MarketTick"
    ANNOUNCEMENT_ARRIVED = "AnnouncementArrived"
    SIGNAL_GENERATED = "SignalGenerated"
    INTENT_BUILT = "IntentBuilt"
    RISK_DECIDED = "RiskDecided"
    ORDER_SUBMITTED = "OrderSubmitted"
    ORDER_ACKED = "OrderAcked"
    TRADE_FILLED = "TradeFilled"
    LEDGER_UPDATED = "LedgerUpdated"
    RECON_DONE = "ReconDone"
    STATE_CHANGED = "StateChanged"


class Board(str, Enum):
    """板块，用于按板块配置申报单位/价格单位。"""

    MAIN_SH = "MAIN_SH"  # 沪市主板
    MAIN_SZ = "MAIN_SZ"  # 深市主板
    STAR = "STAR"  # 科创板
    CHINEXT = "CHINEXT"  # 创业板
