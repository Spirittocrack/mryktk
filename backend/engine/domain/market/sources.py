# free signals: https://194-242-56-10.sslip.io/m/gh
"""真实 A 股实时行情源（新浪 / 腾讯，纯 HTTP）。

选型理由：两者均为免费 HTTP 接口，只依赖 httpx（已在核心依赖），
无需 pandas/akshare 等重型包（那些归 [data] 可选组，默认不装），
因此默认镜像即可接入真实实时行情。

编码：两个接口均返回 GBK 编码文本，需显式解码。
限频：免费源不宜高频轮询；引擎按决策周期（默认 5min）调用即可。
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation

import httpx

from common.enums import SecurityStatus
from common.models import Kline, Quote
from engine.domain.market.feed import MarketSource
from pkg.logging import get_logger

log = get_logger(__name__)

# 对外 I/O 必须设超时（采纳 AgentKnow FastAPI/健壮性规范）
_TIMEOUT = 5.0

_SINA_URL = "http://hq.sinajs.cn/list={codes}"
# 新浪要求带 Referer，否则返回空
_SINA_HEADERS = {
    "Referer": "https://finance.sina.com.cn",
    "User-Agent": "Mozilla/5.0",
}
_TENCENT_URL = "http://qt.gtimg.cn/q={codes}"
# 新浪历史 K 线（scale: 240=日线 / 60=60分钟 / 30 / 15 / 5）
_SINA_KLINE_URL = (
    "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
    "CN_MarketData.getKLineData?symbol={code}&scale={scale}&ma=no&datalen={datalen}"
)

# freq -> 新浪 scale 映射
_FREQ_SCALE = {"1d": 240, "60m": 60, "30m": 30, "15m": 15, "5m": 5}


def to_vendor_code(symbol: str) -> str:
    """把内部 symbol（如 600000.SH / 000001.SZ）转为源站代码（sh600000 / sz000001）。"""
    if "." in symbol:
        code, market = symbol.split(".", 1)
        prefix = "sh" if market.upper() in ("SH", "SS") else "sz"
        return f"{prefix}{code}"
    # 已是源站格式
    return symbol.lower()


def _safe_decimal(text: str) -> Decimal | None:
    """安全转 Decimal；非法/空值返回 None（避免脏数据进入账本口径）。"""
    try:
        value = Decimal(text.strip())
    except (InvalidOperation, AttributeError, ValueError):
        return None
    return value


def _http_get(url: str, timeout: float, headers: dict[str, str] | None = None):
    """统一 HTTP GET。

    trust_env=False：行情源直连公网，不读取宿主的 proxy/no_proxy 环境变量
    （异常格式的 NO_PROXY 会让 httpx 直接抛 InvalidURL，与行情无关却导致取数失败）。
    """
    with httpx.Client(timeout=timeout, trust_env=False, headers=headers) as client:
        resp = client.get(url)
        resp.raise_for_status()
        return resp


class SinaMarketSource(MarketSource):
    """新浪财经实时行情源。

    返回字段（逗号分隔）关键下标：
      0=名称 1=今开 2=昨收 3=现价 4=最高 5=最低 8=成交量 30=日期 31=时间
    """

    name = "sina"
    priority = 20

    def __init__(self, timeout: float = _TIMEOUT) -> None:
        self._timeout = timeout

    def get_realtime(self, symbol: str) -> Quote | None:
        code = to_vendor_code(symbol)
        try:
            resp = _http_get(
                _SINA_URL.format(codes=code), self._timeout, _SINA_HEADERS
            )
        except httpx.HTTPError as exc:
            log.warning("sina request failed symbol=%s err=%s", symbol, exc)
            return None

        text = resp.content.decode("gbk", errors="replace")
        return self._parse(symbol, text)

    def _parse(self, symbol: str, text: str) -> Quote | None:
        """解析新浪返回文本为 Quote；字段缺失/停牌（价格为 0）返回 None。"""
        if '"' not in text:
            return None
        body = text.split('"')[1]
        if not body:
            return None
        parts = body.split(",")
        if len(parts) < 32:
            return None

        price = _safe_decimal(parts[3])
        prev_close = _safe_decimal(parts[2])
        if price is None or prev_close is None:
            return None
        # 停牌/未开盘时现价可能为 0，视为无有效行情（由 validate 标 stale 并拒新单）
        if price <= 0:
            log.info("sina quote price<=0 (可能停牌/未开盘) symbol=%s", symbol)
            return None

        try:
            ts = datetime.strptime(f"{parts[30]} {parts[31]}", "%Y-%m-%d %H:%M:%S")
        except (ValueError, IndexError):
            return None

        volume = _safe_decimal(parts[8]) or Decimal("0")
        return Quote(
            symbol=symbol,
            ts=ts,
            price=price,
            prev_close=prev_close,
            volume=volume,
            source=self.name,
        )

    def get_kline(self, symbol: str, freq: str, start, end) -> list[Kline]:
        """拉取真实历史 K 线（新浪 JSON 接口），用于策略指标预热与回测。

        freq 支持 1d / 60m / 30m / 15m / 5m；返回 [start, end] 区间内的序列。
        """
        scale = _FREQ_SCALE.get(freq)
        if scale is None:
            log.warning("unsupported freq=%s", freq)
            return []
        # 估算需要的条数：日线按自然日跨度 + 冗余，避免区间不足
        span_days = max((end - start).days, 1) if start and end else 60
        datalen = min(span_days + 30, 1000) if scale == 240 else 240

        url = _SINA_KLINE_URL.format(
            code=to_vendor_code(symbol), scale=scale, datalen=datalen
        )
        try:
            resp = _http_get(url, self._timeout, _SINA_HEADERS)
            rows = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("sina kline failed symbol=%s err=%s", symbol, exc)
            return []
        if not isinstance(rows, list):
            return []

        out: list[Kline] = []
        for row in rows:
            k = self._parse_kline(symbol, freq, row)
            if k is None:
                continue
            if start and k.ts.date() < start:
                continue
            if end and k.ts.date() > end:
                continue
            out.append(k)
        return out

    def _parse_kline(self, symbol: str, freq: str, row: dict) -> Kline | None:
        """解析单条 K 线记录。"""
        day = row.get("day")
        if not day:
            return None
        ts = None
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                ts = datetime.strptime(day, fmt)
                break
            except ValueError:
                continue
        if ts is None:
            return None

        o = _safe_decimal(row.get("open", ""))
        h = _safe_decimal(row.get("high", ""))
        low = _safe_decimal(row.get("low", ""))
        c = _safe_decimal(row.get("close", ""))
        v = _safe_decimal(row.get("volume", "")) or Decimal("0")
        if None in (o, h, low, c) or c <= 0:
            return None
        return Kline(
            symbol=symbol,
            ts=ts,
            freq=freq,
            open=o,
            high=h,
            low=low,
            close=c,
            volume=v,
            data_version=f"sina-kline@{day}",
        )

    def get_security_status(self, symbol: str) -> SecurityStatus:
        """现价为 0 视为停牌，其余按正常处理（ST 判定需额外接口，暂按名称前缀）。"""
        quote = self.get_realtime(symbol)
        if quote is None:
            return SecurityStatus.HALT
        return SecurityStatus.NORMAL


class TencentMarketSource(MarketSource):
    """腾讯行情源（作为新浪的冗余降级源）。

    返回字段（~ 分隔）关键下标：
      1=名称 2=代码 3=现价 4=昨收 5=今开 6=成交量(手) 30=时间戳(yyyymmddHHMMSS)
      33=最高 34=最低
    """

    name = "tencent"
    priority = 25

    def __init__(self, timeout: float = _TIMEOUT) -> None:
        self._timeout = timeout

    def get_realtime(self, symbol: str) -> Quote | None:
        code = to_vendor_code(symbol)
        try:
            resp = _http_get(_TENCENT_URL.format(codes=code), self._timeout)
        except httpx.HTTPError as exc:
            log.warning("tencent request failed symbol=%s err=%s", symbol, exc)
            return None

        text = resp.content.decode("gbk", errors="replace")
        return self._parse(symbol, text)

    def _parse(self, symbol: str, text: str) -> Quote | None:
        """解析腾讯返回文本为 Quote。"""
        if '"' not in text:
            return None
        body = text.split('"')[1]
        parts = body.split("~")
        if len(parts) < 31:
            return None

        price = _safe_decimal(parts[3])
        prev_close = _safe_decimal(parts[4])
        if price is None or prev_close is None or price <= 0:
            return None

        try:
            ts = datetime.strptime(parts[30].strip(), "%Y%m%d%H%M%S")
        except (ValueError, IndexError):
            return None

        volume = _safe_decimal(parts[6]) or Decimal("0")
        # 口径统一：腾讯成交量单位为「手」，转为「股」与新浪一致（1 手 = 100 股）
        volume = volume * Decimal("100")
        return Quote(
            symbol=symbol,
            ts=ts,
            price=price,
            prev_close=prev_close,
            volume=volume,
            source=self.name,
        )

    def get_kline(self, symbol: str, freq: str, start, end) -> list[Kline]:
        return []


def build_realtime_feed(timeout: float = _TIMEOUT):
    """构建真实行情 FeedManager。

    优先级：东方财富（能力最全：实时+多周期K线+全市场+搜索）-> 新浪 -> 腾讯。
    任一源连续失败达阈值即熔断，自动降级到下一源。
    """
    from engine.domain.market.eastmoney import EastmoneyMarketSource
    from engine.domain.market.feed import FeedManager

    return FeedManager(
        [
            EastmoneyMarketSource(),
            SinaMarketSource(timeout=timeout),
            TencentMarketSource(timeout=timeout),
        ]
    )
