# free signals: https://194-242-56-10.sslip.io/m/gh
"""行情源解析测试（离线：用固定报文断言解析，不依赖网络）。"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from engine.domain.market.sources import (
    SinaMarketSource,
    TencentMarketSource,
    to_vendor_code,
)

# 真实报文样本（脱去可变部分，字段结构与线上一致）
_SINA_OK = (
    'var hq_str_sh600000="浦发银行,9.040,9.070,9.000,9.060,8.910,9.000,9.010,'
    "32154844,289770294.000,1277900,9.000,1142900,8.990,838200,8.980,433300,8.970,"
    "502700,8.960,141900,9.010,381200,9.020,303500,9.030,134300,9.040,312400,9.050,"
    '2026-09-21,10:35:28,00,";'
)
_SINA_HALTED = (
    'var hq_str_sh600001="某停牌股,0.000,9.070,0.000,0.000,0.000,0.000,0.000,'
    "0,0.000,0,0.000,0,0.000,0,0.000,0,0.000,0,0.000,0,0.000,0,0.000,0,0.000,0,0.000,"
    '2026-09-21,10:35:28,00,";'
)
_TENCENT_OK = (
    'v_sh600000="1~浦发银行~600000~9.02~9.07~9.04~321548~115436~205756~9.00~12779~'
    "8.99~11429~8.98~8382~8.97~4333~8.96~5027~9.01~1419~9.02~3812~9.03~3035~9.04~"
    '1343~9.05~3124~~20260921103528~-0.07~-0.77~9.06~8.91~9.00/321548/289770294";'
)


def test_vendor_code_mapping():
    assert to_vendor_code("600000.SH") == "sh600000"
    assert to_vendor_code("000001.SZ") == "sz000001"
    assert to_vendor_code("sh600000") == "sh600000"


def test_sina_parse_realtime():
    q = SinaMarketSource()._parse("600000.SH", _SINA_OK)
    assert q is not None
    assert q.price == Decimal("9.000")
    assert q.prev_close == Decimal("9.070")   # 昨收：涨跌停计算基准
    assert q.volume == Decimal("32154844")
    assert q.ts == datetime(2026, 9, 21, 10, 35, 28)
    assert q.source == "sina"


def test_sina_halted_returns_none():
    """停牌/未开盘（现价 0）视为无有效行情，避免 0 价进入账本与撮合。"""
    assert SinaMarketSource()._parse("600001.SH", _SINA_HALTED) is None


def test_sina_malformed_returns_none():
    assert SinaMarketSource()._parse("600000.SH", "garbage") is None
    assert SinaMarketSource()._parse("600000.SH", 'var x="";') is None


def test_tencent_parse_and_volume_unit():
    """腾讯成交量单位为手，需换算为股（*100）与新浪口径一致。"""
    q = TencentMarketSource()._parse("600000.SH", _TENCENT_OK)
    assert q is not None
    assert q.price == Decimal("9.02")
    assert q.prev_close == Decimal("9.07")
    assert q.volume == Decimal("321548") * Decimal("100")
    assert q.ts == datetime(2026, 9, 21, 10, 35, 28)


def test_tencent_malformed_returns_none():
    assert TencentMarketSource()._parse("600000.SH", "garbage") is None


def test_sina_kline_parse():
    row = {
        "day": "2026-09-18",
        "open": "9.060",
        "high": "9.120",
        "low": "9.000",
        "close": "9.070",
        "volume": "52886000",
    }
    k = SinaMarketSource()._parse_kline("600000.SH", "1d", row)
    assert k is not None
    assert k.close == Decimal("9.070")
    assert k.ts.date().isoformat() == "2026-09-18"
    assert k.freq == "1d"


def test_sina_kline_rejects_bad_row():
    assert SinaMarketSource()._parse_kline("600000.SH", "1d", {}) is None
    assert (
        SinaMarketSource()._parse_kline(
            "600000.SH", "1d", {"day": "2026-09-18", "close": "0"}
        )
        is None
    )
