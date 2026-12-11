# free signals: https://194-242-56-10.sslip.io/m/gh
"""自选股仓储、服务与接口测试（离线：假数据源，不打网络）。"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from common.models import Kline, Quote
from engine.dal.watchlist import SqlWatchlistRepository
from engine.dao.models import Base
from engine.domain.market.eastmoney import SearchHit
from engine.domain.market.watchlist_service import WatchlistService


@pytest.fixture
def sf():
    """独立 sqlite 内存库（含唯一约束，与生产表结构一致）。"""
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


class _FakeFeed:
    """假 FeedManager：可控行情与 K 线，可模拟取数失败。"""

    def __init__(self, quotes=None, klines=None) -> None:
        self._quotes = quotes or {}
        self._klines = klines or {}

    def get_realtime(self, symbol: str) -> Quote | None:
        return self._quotes.get(symbol)

    def get_kline(self, symbol, freq, start, end) -> list[Kline]:
        return self._klines.get((symbol, freq), [])


class _FakeSearch:
    """假搜索源。"""

    def __init__(self, hits=None) -> None:
        self._hits = hits or []

    def search(self, keyword: str, limit: int = 10, trading_cycle=None):
        return [h for h in self._hits if keyword in h.symbol or keyword in h.name][:limit]


def _quote(symbol="600000.SH", price="9.02", prev="9.07") -> Quote:
    return Quote(
        symbol=symbol,
        ts=datetime(2026, 9, 21, 10, 30),
        price=Decimal(price),
        prev_close=Decimal(prev),
        volume=Decimal("1000000"),
        source="fake",
    )


def _klines(symbol="600000.SH", n=80) -> list[Kline]:
    out = []
    for i in range(n):
        price = Decimal("10") + Decimal("0.1") * i
        out.append(
            Kline(
                symbol=symbol,
                ts=datetime(2026, 1, 1) + timedelta(days=i),
                freq="1d",
                open=price,
                high=price * Decimal("1.01"),
                low=price * Decimal("0.99"),
                close=price,
                volume=Decimal("1000000"),
                data_version=f"v{i}",
            )
        )
    return out


# ---------- 仓储 ----------


def test_add_and_list(sf):
    repo = SqlWatchlistRepository(sf)
    assert repo.add("acc", "600000.SH", name="浦发银行") is True
    assert repo.add("acc", "000001.SZ", name="平安银行") is True
    items = repo.list_items("acc")
    assert [i.symbol for i in items] == ["600000.SH", "000001.SZ"]
    assert items[0].name == "浦发银行"


def test_add_is_idempotent_and_updates_fields(sf):
    """重复添加返回 False 且更新名称/备注，不报错、不产生重复行。"""
    repo = SqlWatchlistRepository(sf)
    assert repo.add("acc", "600000.SH") is True
    assert repo.add("acc", "600000.SH", name="浦发银行", note="观察") is False
    items = repo.list_items("acc")
    assert len(items) == 1
    assert items[0].name == "浦发银行"
    assert items[0].note == "观察"


def test_accounts_are_isolated(sf):
    """不同账户的自选股互不可见。"""
    repo = SqlWatchlistRepository(sf)
    repo.add("acc-a", "600000.SH")
    repo.add("acc-b", "000001.SZ")
    assert [i.symbol for i in repo.list_items("acc-a")] == ["600000.SH"]
    assert [i.symbol for i in repo.list_items("acc-b")] == ["000001.SZ"]


def test_remove_returns_whether_deleted(sf):
    repo = SqlWatchlistRepository(sf)
    repo.add("acc", "600000.SH")
    assert repo.remove("acc", "600000.SH") is True
    assert repo.remove("acc", "600000.SH") is False
    assert repo.list_items("acc") == []


def test_exists(sf):
    repo = SqlWatchlistRepository(sf)
    assert repo.exists("acc", "600000.SH") is False
    repo.add("acc", "600000.SH")
    assert repo.exists("acc", "600000.SH") is True


def test_sort_order_appends_to_end(sf):
    repo = SqlWatchlistRepository(sf)
    for s in ("600000.SH", "000001.SZ", "600519.SH"):
        repo.add("acc", s)
    assert [i.sort_order for i in repo.list_items("acc")] == [1, 2, 3]


# ---------- 服务 ----------


def test_list_with_quotes_computes_change(sf):
    """涨跌幅 = (现价-昨收)/昨收 x100，保留 2 位。"""
    repo = SqlWatchlistRepository(sf)
    repo.add("acc", "600000.SH", name="浦发银行")
    svc = WatchlistService("acc", repo, _FakeFeed(quotes={"600000.SH": _quote()}), _FakeSearch())
    rows = svc.list_with_quotes()
    assert len(rows) == 1
    assert rows[0].price == Decimal("9.02")
    assert rows[0].change == Decimal("-0.05")
    assert rows[0].change_pct == Decimal("-0.55")
    assert rows[0].stale is False


def test_list_with_quotes_marks_stale_when_no_quote(sf):
    """取不到行情的标的仍返回，标 stale（前端显式标注非实时）。"""
    repo = SqlWatchlistRepository(sf)
    repo.add("acc", "600000.SH")
    svc = WatchlistService("acc", repo, _FakeFeed(), _FakeSearch())
    rows = svc.list_with_quotes()
    assert len(rows) == 1
    assert rows[0].stale is True
    assert rows[0].price is None


def test_add_autofills_name_from_search(sf):
    repo = SqlWatchlistRepository(sf)
    search = _FakeSearch([SearchHit("600000.SH", "浦发银行", "沪A")])
    svc = WatchlistService("acc", repo, _FakeFeed(), search)
    assert svc.add("600000.SH") is True
    assert repo.list_items("acc")[0].name == "浦发银行"


def test_ensure_defaults_seeds_once(sf):
    repo = SqlWatchlistRepository(sf)
    svc = WatchlistService(
        "acc",
        repo,
        _FakeFeed(),
        _FakeSearch(),
        default_symbols=["600000.SH", "000001.SZ"],
    )
    svc.ensure_defaults()
    assert len(repo.list_items("acc")) == 2
    # 再次调用不重复灌入
    svc.ensure_defaults()
    assert len(repo.list_items("acc")) == 2


def test_ensure_defaults_skips_when_user_has_items(sf):
    repo = SqlWatchlistRepository(sf)
    repo.add("acc", "600519.SH")
    svc = WatchlistService("acc", repo, _FakeFeed(), _FakeSearch(), default_symbols=["600000.SH"])
    svc.ensure_defaults()
    assert [i.symbol for i in repo.list_items("acc")] == ["600519.SH"]


def test_detail_returns_indicators_and_conviction(sf):
    repo = SqlWatchlistRepository(sf)
    feed = _FakeFeed(
        quotes={"600000.SH": _quote()},
        klines={("600000.SH", "1d"): _klines()},
    )
    svc = WatchlistService("acc", repo, feed, _FakeSearch())
    detail = svc.detail("600000.SH", freq="1d", bars=60)
    assert len(detail.klines) == 60  # 按 bars 截断
    assert detail.indicators["ma5"] is not None
    assert detail.indicators["macd"] is not None
    assert detail.conviction is not None
    assert detail.freq == "1d"


def test_detail_unsupported_freq_falls_back_to_daily(sf):
    """service 层兜底：非法周期回退日线而非崩溃。"""
    repo = SqlWatchlistRepository(sf)
    feed = _FakeFeed(klines={("600000.SH", "1d"): _klines()})
    svc = WatchlistService("acc", repo, feed, _FakeSearch())
    assert svc.detail("600000.SH", freq="99x").freq == "1d"


def test_detail_without_klines_has_no_conviction(sf):
    repo = SqlWatchlistRepository(sf)
    svc = WatchlistService("acc", repo, _FakeFeed(quotes={"600000.SH": _quote()}), _FakeSearch())
    detail = svc.detail("600000.SH")
    assert detail.klines == []
    assert detail.conviction is None
    assert detail.indicators == {}


def test_search_delegates_to_search_source(sf):
    repo = SqlWatchlistRepository(sf)
    search = _FakeSearch(
        [SearchHit("600000.SH", "浦发银行", "沪A"), SearchHit("600036.SH", "招商银行", "沪A")]
    )
    svc = WatchlistService("acc", repo, _FakeFeed(), search)
    assert [h.symbol for h in svc.search("银行")] == ["600000.SH", "600036.SH"]


def test_detail_uses_feed_so_it_degrades_across_sources(sf):
    """K 线必须走 FeedManager（多源降级），而非直连单一源。

    回归防护：早期实现直连东财，该源限频时详情页 K 线直接空白。
    """
    repo = SqlWatchlistRepository(sf)
    feed = _FakeFeed(klines={("600000.SH", "1d"): _klines(n=30)})
    svc = WatchlistService("acc", repo, feed, _FakeSearch())
    assert len(svc.detail("600000.SH", bars=120).klines) == 30


def test_t0_search_filters_to_explicit_intraday_assets():
    from common.enums import SecurityType, TradingCycle
    from engine.domain.market.eastmoney import EastmoneyMarketSource

    payload = {
        "QuotationCodeTable": {
            "Data": [
                {
                    "Code": "600000",
                    "Name": "浦发银行",
                    "QuoteID": "1.600000",
                    "Classify": "AStock",
                    "SecurityTypeName": "沪A",
                },
                {
                    "Code": "118060",
                    "Name": "瑞可转债",
                    "QuoteID": "1.118060",
                    "Classify": "Bond",
                    "SecurityTypeName": "债券",
                },
                {
                    "Code": "511010",
                    "Name": "国债ETF国泰",
                    "QuoteID": "1.511010",
                    "Classify": "Fund",
                    "SecurityTypeName": "基金",
                },
                {
                    "Code": "510300",
                    "Name": "沪深300ETF",
                    "QuoteID": "1.510300",
                    "Classify": "Fund",
                    "SecurityTypeName": "基金",
                },
            ]
        }
    }
    hits = EastmoneyMarketSource._parse_search(payload, 10, TradingCycle.T0)

    assert [hit.symbol for hit in hits] == ["118060.SH", "511010.SH"]
    assert hits[0].security_type == SecurityType.CONVERTIBLE_BOND
    assert hits[1].security_type == SecurityType.BOND_ETF


def test_t1_watchlist_rejects_t0_bond(sf):
    from common.enums import SecurityType, TradingCycle

    repo = SqlWatchlistRepository(sf)
    search = _FakeSearch(
        [
            SearchHit(
                "118060.SH",
                "瑞可转债",
                "债券",
                SecurityType.CONVERTIBLE_BOND,
                TradingCycle.T0,
            )
        ]
    )
    service = WatchlistService("acc", repo, _FakeFeed(), search)

    from common.errors import ValidationError

    with pytest.raises(ValidationError):
        service.add("118060.SH")
    assert repo.list_items("acc") == []
