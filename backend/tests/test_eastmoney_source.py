# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""东方财富数据源解析测试（离线：用固定真实报文，不打网络）。

报文样本取自真实接口响应（2026-09-21 盘中），保证解析口径与线上一致。
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from engine.domain.market.eastmoney import (
    EastmoneyMarketSource,
    to_secid,
    to_symbol,
)

# ---------- secid 映射 ----------


def test_to_secid_sh_and_sz():
    assert to_secid("600000.SH") == "1.600000"
    assert to_secid("000001.SZ") == "0.000001"
    assert to_secid("300308.SZ") == "0.300308"
    assert to_secid("688825.SH") == "1.688825"


def test_to_secid_without_suffix_infers_market():
    assert to_secid("600519") == "1.600519"
    assert to_secid("000001") == "0.000001"


def test_to_symbol_roundtrip():
    assert to_symbol("600000", 1) == "600000.SH"
    assert to_symbol("000001", 0) == "000001.SZ"
    for symbol in ("600000.SH", "000001.SZ", "300308.SZ"):
        secid = to_secid(symbol)
        market, code = secid.split(".")
        assert to_symbol(code, int(market)) == symbol


# ---------- 实时行情解析 ----------

_QUOTE_PAYLOAD = {
    "rc": 0,
    "data": {
        "f43": 9.02,       # 现价
        "f44": 9.06,       # 最高
        "f45": 8.91,       # 最低
        "f46": 9.04,       # 今开
        "f47": 376313,     # 成交量（手）
        "f48": 339085421.0,
        "f57": "600000",
        "f58": "浦发银行",
        "f60": 9.07,       # 昨收
        "f86": 1789960000,
        "f169": -5,
        "f170": -55,
    },
}


def test_parse_quote_fields_and_volume_unit():
    """成交量单位「手」须换算为「股」（x100），与新浪口径一致。"""
    src = EastmoneyMarketSource()
    q = src._parse_quote("600000.SH", _QUOTE_PAYLOAD)
    assert q is not None
    assert q.symbol == "600000.SH"
    assert q.price == Decimal("9.02")
    assert q.prev_close == Decimal("9.07")
    assert q.volume == Decimal("376313") * Decimal("100")
    assert q.source == "eastmoney"


def test_parse_quote_halted_returns_none():
    """停牌/未开盘时现价为 0，视为无有效行情。"""
    src = EastmoneyMarketSource()
    payload = {"data": dict(_QUOTE_PAYLOAD["data"], f43=0)}
    assert src._parse_quote("600000.SH", payload) is None


def test_parse_quote_missing_fields_returns_none():
    src = EastmoneyMarketSource()
    assert src._parse_quote("600000.SH", {"data": {}}) is None
    assert src._parse_quote("600000.SH", {}) is None
    assert src._parse_quote("600000.SH", {"data": None}) is None


def test_parse_quote_dash_placeholder_returns_none():
    """东财缺数据时返回 "-"，不得当成 0 或抛异常。"""
    src = EastmoneyMarketSource()
    payload = {"data": dict(_QUOTE_PAYLOAD["data"], f43="-")}
    assert src._parse_quote("600000.SH", payload) is None


# ---------- K 线解析 ----------

_KLINE_PAYLOAD = {
    "data": {
        "code": "600000",
        "market": 1,
        "name": "浦发银行",
        "klines": [
            "2026-09-17,9.10,9.06,9.14,9.03,456711,414887057.00",
            "2026-09-18,9.05,9.07,9.15,9.00,517593,469969405.00",
            "2026-09-21,9.04,9.01,9.06,8.91,378895,341413976.00",
        ],
    }
}


def test_parse_klines_ohlc_order():
    """东财每行顺序为 日期,开,收,高,低,量 —— 不是 OHLC，易错点。"""
    src = EastmoneyMarketSource()
    bars = src._parse_klines("600000.SH", "1d", _KLINE_PAYLOAD)
    assert len(bars) == 3
    first = bars[0]
    assert first.ts.date() == date(2026, 9, 17)
    assert first.open == Decimal("9.10")
    assert first.close == Decimal("9.06")
    assert first.high == Decimal("9.14")
    assert first.low == Decimal("9.03")
    assert first.volume == Decimal("456711") * Decimal("100")
    assert first.freq == "1d"


def test_parse_klines_date_range_filter():
    src = EastmoneyMarketSource()
    bars = src._parse_klines(
        "600000.SH", "1d", _KLINE_PAYLOAD, date(2026, 9, 18), date(2026, 9, 18)
    )
    assert len(bars) == 1
    assert bars[0].ts.date() == date(2026, 9, 18)


def test_parse_klines_minute_timestamp():
    """分钟线时间戳带 HH:MM。"""
    src = EastmoneyMarketSource()
    payload = {
        "data": {
            "klines": [
                "2026-09-21 11:00,9.00,9.01,9.01,9.00,7175,6458139.00",
                "2026-09-21 11:05,9.01,9.02,9.02,9.00,10249,9237070.00",
            ]
        }
    }
    bars = src._parse_klines("600000.SH", "5m", payload)
    assert len(bars) == 2
    assert bars[-1].ts.hour == 11
    assert bars[-1].ts.minute == 5


def test_parse_klines_malformed_rows_skipped():
    """脏行跳过而非整体失败（数据源偶发截断）。"""
    src = EastmoneyMarketSource()
    payload = {
        "data": {
            "klines": [
                "garbage",
                "2026-09-18,9.05,9.07,9.15,9.00,517593,469969405.00",
                "2026-09-19,bad,bad,bad,bad,0,0",
            ]
        }
    }
    bars = src._parse_klines("600000.SH", "1d", payload)
    assert len(bars) == 1
    assert bars[0].close == Decimal("9.07")


def test_parse_klines_empty_payload():
    src = EastmoneyMarketSource()
    assert src._parse_klines("600000.SH", "1d", {"data": {"klines": []}}) == []
    assert src._parse_klines("600000.SH", "1d", {}) == []


def test_get_kline_unsupported_freq_returns_empty():
    """不支持的周期不打网络、直接返回空。"""
    src = EastmoneyMarketSource()
    assert src.get_kline("600000.SH", "3y", None, None) == []


# ---------- 全市场列表解析 ----------

_CLIST_PAYLOAD = {
    "data": {
        "total": 5560,
        "diff": [
            {
                "f2": 940.32, "f3": 1.5, "f5": 1434567, "f6": 13483118081.14,
                "f8": 1.28, "f12": "300308", "f13": 0, "f14": "中际旭创",
                "f20": 1107611993625, "f21": 1000000000000, "f100": "通信设备",
            },
            {
                "f2": 57.0, "f3": 2.63, "f5": 17868470, "f6": 10187028007.0,
                "f8": 3.93, "f12": "688825", "f13": 1, "f14": "长鑫科技",
                "f20": 3869393647389, "f21": 900000000000, "f100": "半导体",
            },
            {
                "f2": "-", "f3": "-", "f5": 0, "f6": "-",
                "f8": "-", "f12": "000521", "f13": 0, "f14": "ST长虹",
                "f20": "-", "f21": "-", "f100": "-",
            },
        ],
    }
}


def test_parse_market_list_maps_fields():
    rows = EastmoneyMarketSource._parse_market_list(_CLIST_PAYLOAD)
    assert len(rows) == 3
    first = rows[0]
    assert first.symbol == "300308.SZ"
    assert first.name == "中际旭创"
    assert first.price == Decimal("940.32")
    assert first.amount == Decimal("13483118081.14")
    assert first.turnover_rate == Decimal("1.28")
    assert first.industry == "通信设备"
    assert rows[1].symbol == "688825.SH"


def test_parse_market_list_handles_dash_as_none():
    """停牌股各数值字段为 "-"，须解析为 None 而非 0。"""
    st_row = EastmoneyMarketSource._parse_market_list(_CLIST_PAYLOAD)[2]
    assert st_row.price is None
    assert st_row.amount is None
    assert st_row.total_mv is None
    assert st_row.industry is None


def test_parse_market_list_empty():
    assert EastmoneyMarketSource._parse_market_list({}) == []
    assert EastmoneyMarketSource._parse_market_list({"data": {"diff": []}}) == []


# ---------- 搜索解析 ----------

_SUGGEST_PAYLOAD = {
    "QuotationCodeTable": {
        "Data": [
            {
                "Code": "BK0475", "Name": "银行Ⅱ", "Classify": "BK",
                "SecurityTypeName": "板块", "QuoteID": "90.BK0475",
            },
            {
                "Code": "600000", "Name": "浦发银行", "Classify": "AStock",
                "SecurityTypeName": "沪A", "QuoteID": "1.600000",
            },
            {
                "Code": "000001", "Name": "平安银行", "Classify": "AStock",
                "SecurityTypeName": "深A", "QuoteID": "0.000001",
            },
        ],
        "Status": 0,
    }
}


def test_parse_search_filters_non_astock():
    """板块/指数须被过滤，只留个股（否则会把板块加进自选股）。"""
    hits = EastmoneyMarketSource._parse_search(_SUGGEST_PAYLOAD, 10)
    assert [h.symbol for h in hits] == ["600000.SH", "000001.SZ"]
    assert hits[0].name == "浦发银行"
    assert hits[1].market_label == "深A"


def test_parse_search_respects_limit():
    hits = EastmoneyMarketSource._parse_search(_SUGGEST_PAYLOAD, 1)
    assert len(hits) == 1


def test_parse_search_empty_payload():
    assert EastmoneyMarketSource._parse_search({}, 10) == []
    assert EastmoneyMarketSource._parse_search(
        {"QuotationCodeTable": {"Data": []}}, 10
    ) == []


def test_search_blank_keyword_skips_request():
    """空关键词不打网络。"""
    src = EastmoneyMarketSource()
    assert src.search("   ") == []
