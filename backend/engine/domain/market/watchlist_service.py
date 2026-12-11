# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""自选股与个股行情查询服务（tech-spec §4 扩展）。

分层职责（采纳 AgentKnow doc_3930）：业务逻辑在 service 层，router 只做协议转换。

数据源策略（重要）：
- 行情与 K 线一律走 `FeedManager`，享受多源优先级 + 健康度熔断降级。
  免费源限频是常态（实测东财 K 线接口在高频访问后会持续断连），
  直连单一源会让页面直接空白；经 FeedManager 可自动降级到新浪/腾讯。
- 搜索与全市场列表是东财独有能力（其他源不提供），故直连该源；
  这类功能不可用时只影响"搜索添加"，不影响已有自选股的行情展示。

只读边界：本服务只查行情与指标，**不下单、不改风控**；
唯一下单主体仍是 engine 进程（tech-spec §1.1），api 侧任何路径都不得发起委托。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from common.enums import SecurityType, TradingCycle
from common.errors import ValidationError
from common.models import Kline, Quote, Security
from engine.dal.watchlist import SqlWatchlistRepository
from engine.domain.market.eastmoney import EastmoneyMarketSource, SearchHit
from engine.domain.market.features import indicator_snapshot
from engine.domain.market.feed import FeedManager
from engine.domain.strategy.multi_factor import MultiFactorStrategy
from pkg.logging import get_logger

log = get_logger(__name__)

# 详情页 K 线周期白名单（与数据源 _FREQ_KLT 对齐）
SUPPORTED_FREQS = ("5m", "15m", "30m", "60m", "1d", "1w", "1M")


@dataclass(frozen=True)
class WatchQuote:
    """自选股行情行（列表页用）。"""

    symbol: str
    name: str | None
    note: str | None
    price: Decimal | None
    prev_close: Decimal | None
    change: Decimal | None
    change_pct: Decimal | None
    volume: Decimal | None
    stale: bool
    security_type: SecurityType
    trading_cycle: TradingCycle
    quantity_unit: str


@dataclass(frozen=True)
class SecurityDetail:
    """个股详情（图表页用）：行情 + K 线 + 全套指标 + 多因子评分。"""

    symbol: str
    name: str | None
    freq: str
    quote: Quote | None
    klines: list[Kline]
    indicators: dict[str, object]
    conviction: Decimal | None
    conviction_reason: str
    security_type: SecurityType
    trading_cycle: TradingCycle
    quantity_unit: str


class WatchlistService:
    """自选股与个股行情服务。"""

    def __init__(
        self,
        account_id: str,
        repo: SqlWatchlistRepository,
        feed: FeedManager,
        search_source: EastmoneyMarketSource | None = None,
        default_symbols: list[str] | None = None,
        trading_cycle: TradingCycle = TradingCycle.T1,
        market_repo=None,
    ) -> None:
        self._account_id = account_id
        self._repo = repo
        self._feed = feed
        # 搜索/全市场为东财独有能力，单独持有该源；未注入时按需创建
        self._search_source = search_source or EastmoneyMarketSource()
        self._default_symbols = default_symbols or []
        self._strategy = MultiFactorStrategy()
        self._trading_cycle = trading_cycle
        self._market_repo = market_repo

    # ---------- 自选股 CRUD ----------

    def ensure_defaults(self) -> None:
        """首次使用时灌入默认自选股，避免页面空白。

        走 `add()` 而非直接写库，以便自动补全股票名称（列表页要显示中文名）。
        """
        if self._repo.list_items(self._account_id):
            return
        for symbol in self._default_symbols:
            self.add(symbol)

    def list_with_quotes(self) -> list[WatchQuote]:
        """自选股列表 + 实时行情。取不到行情的标的仍返回（标 stale）。"""
        out: list[WatchQuote] = []
        for item in self._repo.list_items(self._account_id):
            security = self._security_metadata(item.symbol, item.name)
            quote = self._feed.get_realtime(item.symbol)
            change = change_pct = None
            if quote is not None and quote.prev_close and quote.prev_close > 0:
                change = quote.price - quote.prev_close
                change_pct = (change / quote.prev_close * Decimal("100")).quantize(Decimal("0.01"))
            out.append(
                WatchQuote(
                    symbol=item.symbol,
                    name=item.name,
                    note=item.note,
                    price=quote.price if quote else None,
                    prev_close=quote.prev_close if quote else None,
                    change=change,
                    change_pct=change_pct,
                    volume=quote.volume if quote else None,
                    stale=quote is None,
                    security_type=security.security_type,
                    trading_cycle=security.trading_cycle,
                    quantity_unit=security.quantity_unit,
                )
            )
        return out

    def add(self, symbol: str, name: str | None = None, note: str | None = None) -> bool:
        """添加自选股。未传 name 时用搜索接口补全，保证列表可读。"""
        configured = self._security_metadata(symbol, name)
        # 配置内标的可直接使用，避免默认列表初始化依赖外部搜索；未知标的再查元数据。
        hits = (
            []
            if configured.name and configured.security_type != SecurityType.OTHER
            else self._search_source.search(
                symbol.split(".", 1)[0], limit=5, trading_cycle=self._trading_cycle
            )
        )
        matched = next((hit for hit in hits if hit.symbol == symbol), None)
        if configured.security_type == SecurityType.OTHER and (
            matched is None or matched.trading_cycle != self._trading_cycle
        ):
            raise ValidationError(
                f"{symbol} 不属于当前账户支持的交易品种",
                code="security_cycle_mismatch",
            )
        resolved_name = name or (matched.name if matched else configured.name)
        security = (
            configured
            if configured.security_type != SecurityType.OTHER
            else self._security_from_hit(matched)
        )
        if self._market_repo is not None and security is not None:
            self._market_repo.upsert_security(security)
        return self._repo.add(self._account_id, symbol, name=resolved_name, note=note)

    def remove(self, symbol: str) -> bool:
        return self._repo.remove(self._account_id, symbol)

    # ---------- 搜索 ----------

    def search(self, keyword: str, limit: int = 10) -> list[SearchHit]:
        """按当前账户制度搜索可交易标的。"""
        return self._search_source.search(keyword, limit=limit, trading_cycle=self._trading_cycle)

    # ---------- 个股详情 ----------

    def detail(self, symbol: str, freq: str = "1d", bars: int = 120) -> SecurityDetail:
        """个股详情：实时行情 + K 线 + 全套技术指标 + 多因子评分。

        freq 非法时回退日线（由 router 层做枚举校验，此处兜底）。
        """
        if freq not in SUPPORTED_FREQS:
            log.warning("unsupported freq=%s, fallback to 1d", freq)
            freq = "1d"

        quote = self._feed.get_realtime(symbol)
        # 日线按自然日换算区间（含非交易日冗余）；分钟线不按日期裁剪
        if freq == "1d":
            end = date.today()
            start = end - timedelta(days=int(bars * 1.8) + 30)
        else:
            start = end = None
        klines = self._feed.get_kline(symbol, freq, start, end)
        if bars > 0:
            klines = klines[-bars:]

        conviction, reason = (None, "K 线数据不足")
        if klines:
            conviction, reason = self._strategy.evaluate(klines)

        security = self._security_metadata(symbol)
        item = next(
            (i for i in self._repo.list_items(self._account_id) if i.symbol == symbol),
            None,
        )
        return SecurityDetail(
            symbol=symbol,
            name=item.name if item else (quote.symbol if quote else None),
            freq=freq,
            quote=quote,
            klines=klines,
            indicators=indicator_snapshot(klines) if klines else {},
            conviction=conviction,
            conviction_reason=reason,
            security_type=security.security_type,
            trading_cycle=security.trading_cycle,
            quantity_unit=security.quantity_unit,
        )

    def _security_metadata(self, symbol: str, name: str | None = None) -> Security:
        """从账户配置恢复证券元数据；旧股票记录保持 T+1 默认。"""
        from common.enums import Board, SecurityStatus
        from pkg.config import app_config

        if self._market_repo is not None:
            persisted = self._market_repo.get_security(symbol)
            if persisted is not None and persisted.trading_cycle == self._trading_cycle:
                return persisted
        key = "t0_universe" if self._trading_cycle == TradingCycle.T0 else "universe"
        raw = next(
            (item for item in app_config().get(key, []) or [] if item.get("symbol") == symbol),
            None,
        )
        if raw is None:
            return Security(
                symbol=symbol,
                name=name,
                trading_cycle=self._trading_cycle,
                security_type=SecurityType.OTHER,
            )
        return Security(
            symbol=symbol,
            name=raw.get("name") or name,
            board=Board(raw.get("board", "MAIN_SH")),
            status=SecurityStatus.NORMAL,
            price_tick=Decimal(str(raw.get("price_tick", "0.01"))),
            lot_size=int(raw.get("lot_size", 100)),
            industry=raw.get("industry"),
            security_type=SecurityType(raw.get("security_type", "STOCK")),
            trading_cycle=TradingCycle(raw.get("trading_cycle", self._trading_cycle.value)),
            quantity_unit=str(raw.get("quantity_unit", "股")),
            daily_limit_ratio=(
                Decimal(str(raw["daily_limit_ratio"]))
                if raw.get("daily_limit_ratio") is not None
                else None
            ),
        )

    def _security_from_hit(self, hit: SearchHit | None) -> Security | None:
        if hit is None:
            return None
        from common.enums import Board, SecurityStatus

        board = Board.MAIN_SH if hit.symbol.endswith(".SH") else Board.MAIN_SZ
        if hit.security_type == SecurityType.STOCK:
            price_tick, lot_size, quantity_unit, daily_limit = (
                Decimal("0.01"),
                100,
                "股",
                None,
            )
        elif hit.security_type in (SecurityType.BOND, SecurityType.CONVERTIBLE_BOND):
            price_tick, lot_size, quantity_unit, daily_limit = (
                Decimal("0.001"),
                10,
                "张",
                None,
            )
        else:
            price_tick, lot_size, quantity_unit, daily_limit = (
                Decimal("0.001"),
                100,
                "份",
                None,
            )
        return Security(
            symbol=hit.symbol,
            name=hit.name,
            board=board,
            status=SecurityStatus.NORMAL,
            price_tick=price_tick,
            lot_size=lot_size,
            industry=hit.security_type.value.lower(),
            security_type=hit.security_type,
            trading_cycle=hit.trading_cycle,
            quantity_unit=quantity_unit,
            daily_limit_ratio=daily_limit,
        )
