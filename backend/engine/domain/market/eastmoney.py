"""东方财富行情源（纯 HTTP，能力最全的免费源）。

选型理由（对比新浪/腾讯）：同一套 push2 接口即可覆盖
  实时快照 + 多周期 K 线（5/15/30/60min、日/周/月） + 全市场列表（含行业/市值/换手） + 代码搜索，
因此作为最高优先级源；新浪/腾讯保留为冗余降级（见 sources.py）。

健壮性（采纳 AgentKnow 退避重试规范 doc_8590、doc_2861）：
- 实测该源会间歇性 `RemoteProtocolError: Server disconnected`（限频/连接回收），
  单次请求必失败率不低，故在**源内部**做指数退避重试。
- 退避只在这一层做，不向上叠加（FeedManager 的降级不是重试），避免级联重试放大流量。
- 所有请求显式设超时；`trust_env=False` 规避宿主异常 proxy 环境变量。

字段编码：该源价格按 `f59` 位小数缩放整数返回（如 902 表示 9.02），需按精度还原；
本模块统一用 `fltt=2` 让服务端直接返回小数，避免缩放口径分叉。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

import httpx

from common.enums import SecurityType, TradingCycle
from common.models import Kline, Quote
from engine.domain.market.feed import MarketSource
from pkg.logging import get_logger

log = get_logger(__name__)

_TIMEOUT = 8.0
# 重试参数：实测该源常在首次连接时断连，复用连接 + 4 次退避可稳定取数
_MAX_TRIES = 4
_BACKOFF_BASE_SEC = 0.4

_HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Referer": "https://quote.eastmoney.com/",
}

_QUOTE_URL = "https://push2.eastmoney.com/api/qt/stock/get"
_KLINE_URL = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
_CLIST_URL = "https://push2.eastmoney.com/api/qt/clist/get"
_SUGGEST_URL = "https://searchapi.eastmoney.com/api/suggest/get"
# 搜索联想的公开 token（非凭证，是该接口固定的公开常量，无账号语义）
_SUGGEST_TOKEN = "D43BF722C8E33BDC906FB84D85E326E8"

# 沪深 A 股全市场（不含北交所）：深主板+创业板、沪主板+科创板
_FS_A_SHARE = "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23"

# freq -> 东财 klt
_FREQ_KLT = {
    "5m": 5,
    "15m": 15,
    "30m": 30,
    "60m": 60,
    "1d": 101,
    "1w": 102,
    "1M": 103,
}

# clist 字段含义（东财 f-code，固定契约）
_CLIST_FIELDS = "f2,f3,f5,f6,f8,f12,f13,f14,f20,f21,f100"


def to_secid(symbol: str) -> str:
    """内部 symbol（600000.SH / 000001.SZ）-> 东财 secid（1.600000 / 0.000001）。

    东财 market 前缀：1=沪市，0=深市。
    """
    if "." in symbol:
        code, market = symbol.split(".", 1)
        prefix = "1" if market.upper() in ("SH", "SS") else "0"
        return f"{prefix}.{code}"
    # 无后缀时按代码段推断：6 开头为沪市，其余深市
    return f"{'1' if symbol.startswith('6') else '0'}.{symbol}"


def to_symbol(code: str, market: int) -> str:
    """东财 (code, market) -> 内部 symbol。"""
    return f"{code}.{'SH' if int(market) == 1 else 'SZ'}"


def _dec(value: object) -> Decimal | None:
    """安全转 Decimal。东财缺数据时返回字符串 "-"，须判掉。"""
    if value is None or value == "-" or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


@dataclass(frozen=True)
class MarketListRow:
    """全市场列表单行（用于动态股票池构建）。"""

    symbol: str
    name: str
    price: Decimal | None
    change_pct: Decimal | None
    volume: Decimal | None  # 成交量（股）
    amount: Decimal | None  # 成交额（元）
    turnover_rate: Decimal | None  # 换手率（%）
    total_mv: Decimal | None  # 总市值（元）
    circ_mv: Decimal | None  # 流通市值（元）
    industry: str | None


@dataclass(frozen=True)
class SearchHit:
    """代码搜索结果（自选与 T+0 标的搜索用）。"""

    symbol: str
    name: str
    market_label: str
    security_type: SecurityType = SecurityType.STOCK
    trading_cycle: TradingCycle = TradingCycle.T1


def _t0_security_type(classify: str, code: str, name: str) -> SecurityType | None:
    """识别交易所明确支持当日回转的债券与债券/货币 ETF。"""
    if classify == "Bond":
        return SecurityType.CONVERTIBLE_BOND if "转债" in name else SecurityType.BOND
    if classify == "Fund" and code.startswith(("511", "159", "131")):
        if any(token in name for token in ("货币", "添益", "日利", "保证金")):
            return SecurityType.MONEY_ETF
        if any(token in name for token in ("债", "短融", "国债")):
            return SecurityType.BOND_ETF
    return None


class EastmoneyMarketSource(MarketSource):
    """东方财富行情源。能力最全，作为首选源（priority 最小）。"""

    name = "eastmoney"
    priority = 10

    def __init__(self, timeout: float = _TIMEOUT) -> None:
        self._timeout = timeout
        self._client: httpx.Client | None = None

    # ---------- HTTP ----------

    def _get_client(self) -> httpx.Client:
        """惰性创建并复用 Client。

        复用连接是必须的：每次新建 Client 都要重新握手，实测该源对新连接的
        拒绝率显著高于复用连接（表现为 `Server disconnected` 重试到上限仍失败）。
        """
        if self._client is None or self._client.is_closed:
            self._client = httpx.Client(timeout=self._timeout, trust_env=False, headers=_HEADERS)
        return self._client

    def close(self) -> None:
        """释放连接（进程退出/测试清理时调用）。"""
        if self._client is not None and not self._client.is_closed:
            self._client.close()
        self._client = None

    def _get_json(self, url: str, params: dict[str, object]) -> dict | None:
        """带指数退避的 GET + JSON 解析。

        该源会间歇性断连，重试在此处收口；返回 None 表示本源本次不可用，
        由 FeedManager 降级到下一个源（降级不再重试，避免流量放大）。
        """
        for attempt in range(_MAX_TRIES):
            try:
                resp = self._get_client().get(url, params=params)
                resp.raise_for_status()
                return resp.json()
            except (httpx.HTTPError, ValueError) as exc:
                # 断连后连接已不可用，丢弃并在下次重试时重建
                if isinstance(exc, httpx.HTTPError):
                    self.close()
                if attempt == _MAX_TRIES - 1:
                    log.warning("eastmoney request failed url=%s err=%s", url, exc)
                    return None
                time.sleep(_BACKOFF_BASE_SEC * (attempt + 1))
        return None

    # ---------- 实时行情 ----------

    def get_realtime(self, symbol: str) -> Quote | None:
        """实时快照。f43=现价 f60=昨收 f44/f45=最高/最低 f47=成交量(手) f86=时间戳。"""
        data = self._get_json(
            _QUOTE_URL,
            {
                "secid": to_secid(symbol),
                "fltt": 2,  # 返回小数而非缩放整数，统一口径
                "invt": 2,
                "fields": "f43,f44,f45,f46,f47,f48,f57,f58,f60,f86,f169,f170",
            },
        )
        if not data:
            return None
        return self._parse_quote(symbol, data)

    def _parse_quote(self, symbol: str, payload: dict) -> Quote | None:
        """解析实时快照。停牌/未开盘时现价为 0 或缺失，返回 None。"""
        body = payload.get("data")
        if not isinstance(body, dict):
            return None

        price = _dec(body.get("f43"))
        prev_close = _dec(body.get("f60"))
        if price is None or prev_close is None or price <= 0:
            return None

        ts_raw = body.get("f86")
        try:
            # f86 为 Unix 秒（北京时间口径）
            ts = datetime.fromtimestamp(int(ts_raw)) if ts_raw else datetime.now()
        except (TypeError, ValueError, OSError):
            ts = datetime.now()

        # f47 成交量单位「手」，统一换算为「股」，与新浪口径一致
        volume = (_dec(body.get("f47")) or Decimal("0")) * Decimal("100")
        return Quote(
            symbol=symbol,
            ts=ts,
            price=price,
            prev_close=prev_close,
            volume=volume,
            source=self.name,
        )

    # ---------- 历史 K 线 ----------

    def get_kline(
        self, symbol: str, freq: str, start: date | None, end: date | None
    ) -> list[Kline]:
        """多周期 K 线（fqt=1 前复权，与均线/回测口径一致）。"""
        klt = _FREQ_KLT.get(freq)
        if klt is None:
            log.warning("eastmoney unsupported freq=%s", freq)
            return []

        # 日线按自然日跨度 + 冗余估条数；分钟线取固定窗口
        if klt == 101 and start and end:
            lmt = min(max((end - start).days, 1) + 30, 1000)
        else:
            lmt = 300

        data = self._get_json(
            _KLINE_URL,
            {
                "secid": to_secid(symbol),
                "fields1": "f1,f2,f3,f4,f5,f6",
                "fields2": "f51,f52,f53,f54,f55,f56,f57,f58",
                "klt": klt,
                "fqt": 1,
                "lmt": lmt,
                "end": "20500101",
            },
        )
        if not data:
            return []
        return self._parse_klines(symbol, freq, data, start, end)

    def _parse_klines(
        self,
        symbol: str,
        freq: str,
        payload: dict,
        start: date | None = None,
        end: date | None = None,
    ) -> list[Kline]:
        """解析 K 线。每行格式：日期,开,收,高,低,成交量(手),成交额,振幅。"""
        body = payload.get("data")
        if not isinstance(body, dict):
            return []
        rows = body.get("klines")
        if not isinstance(rows, list):
            return []

        out: list[Kline] = []
        for row in rows:
            k = self._parse_kline_row(symbol, freq, str(row))
            if k is None:
                continue
            if start and k.ts.date() < start:
                continue
            if end and k.ts.date() > end:
                continue
            out.append(k)
        return out

    @staticmethod
    def _parse_kline_row(symbol: str, freq: str, row: str) -> Kline | None:
        parts = row.split(",")
        if len(parts) < 6:
            return None

        ts = None
        for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                ts = datetime.strptime(parts[0], fmt)
                break
            except ValueError:
                continue
        if ts is None:
            return None

        o, c, h, low = (_dec(parts[1]), _dec(parts[2]), _dec(parts[3]), _dec(parts[4]))
        if None in (o, c, h, low) or c <= 0:
            return None
        # 成交量单位「手」-> 「股」
        volume = (_dec(parts[5]) or Decimal("0")) * Decimal("100")
        return Kline(
            symbol=symbol,
            ts=ts,
            freq=freq,
            open=o,
            high=h,
            low=low,
            close=c,
            volume=volume,
            data_version=f"em-kline@{parts[0]}",
        )

    # ---------- 全市场列表（股票池构建） ----------

    def list_market(
        self, page_size: int = 100, sort_field: str = "f6", pages: int = 1
    ) -> list[MarketListRow]:
        """按 sort_field 降序拉取沪深 A 股列表。

        sort_field 常用：f6=成交额、f20=总市值、f8=换手率、f3=涨跌幅。
        分页按需拉取，避免一次拉全市场 5000+ 只造成不必要流量。
        """
        rows: list[MarketListRow] = []
        for page in range(1, pages + 1):
            data = self._get_json(
                _CLIST_URL,
                {
                    "pn": page,
                    "pz": page_size,
                    "po": 1,  # 降序
                    "np": 1,
                    "fltt": 2,
                    "invt": 2,
                    "fid": sort_field,
                    "fs": _FS_A_SHARE,
                    "fields": _CLIST_FIELDS,
                },
            )
            if not data:
                break
            batch = self._parse_market_list(data)
            if not batch:
                break
            rows.extend(batch)
        return rows

    @staticmethod
    def _parse_market_list(payload: dict) -> list[MarketListRow]:
        body = payload.get("data")
        if not isinstance(body, dict):
            return []
        diff = body.get("diff")
        if not isinstance(diff, list):
            return []

        out: list[MarketListRow] = []
        for item in diff:
            if not isinstance(item, dict):
                continue
            code = item.get("f12")
            market = item.get("f13")
            name = item.get("f14")
            if not code or market is None or not name:
                continue
            out.append(
                MarketListRow(
                    symbol=to_symbol(str(code), int(market)),
                    name=str(name),
                    price=_dec(item.get("f2")),
                    change_pct=_dec(item.get("f3")),
                    volume=_dec(item.get("f5")),
                    amount=_dec(item.get("f6")),
                    turnover_rate=_dec(item.get("f8")),
                    total_mv=_dec(item.get("f20")),
                    circ_mv=_dec(item.get("f21")),
                    industry=(
                        str(item.get("f100")) if item.get("f100") not in (None, "-") else None
                    ),
                )
            )
        return out

    # ---------- 代码搜索（自选股） ----------

    def search(
        self, keyword: str, limit: int = 10, trading_cycle: TradingCycle = TradingCycle.T1
    ) -> list[SearchHit]:
        """按账户交易制度搜索标的；只返回元数据明确匹配的证券。"""
        if not keyword.strip():
            return []
        data = self._get_json(
            _SUGGEST_URL,
            {
                "input": keyword.strip(),
                "type": 14,
                "token": _SUGGEST_TOKEN,
                "count": max(limit * 2, limit),  # 冗余拉取，过滤非 A 股后仍够 limit
            },
        )
        if not data:
            return []
        return self._parse_search(data, limit, trading_cycle)

    @staticmethod
    def _parse_search(
        payload: dict, limit: int, trading_cycle: TradingCycle = TradingCycle.T1
    ) -> list[SearchHit]:
        table = payload.get("QuotationCodeTable")
        if not isinstance(table, dict):
            return []
        items = table.get("Data")
        if not isinstance(items, list):
            return []

        out: list[SearchHit] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            classify = str(item.get("Classify") or "")
            code = str(item.get("Code") or "")
            quote_id = str(item.get("QuoteID") or "")
            if not code or "." not in quote_id:
                continue
            if trading_cycle == TradingCycle.T1:
                if classify != "AStock":
                    continue
                security_type = SecurityType.STOCK
            else:
                security_type = _t0_security_type(classify, code, str(item.get("Name") or ""))
                if security_type is None:
                    continue
            market = quote_id.split(".", 1)[0]
            if market not in {"0", "1"}:
                continue
            out.append(
                SearchHit(
                    symbol=to_symbol(code, int(market)),
                    name=str(item.get("Name") or ""),
                    market_label=str(item.get("SecurityTypeName") or ""),
                    security_type=security_type,
                    trading_cycle=trading_cycle,
                )
            )
            if len(out) >= limit:
                break
        return out
