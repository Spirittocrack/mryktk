# free signals: https://194-242-56-10.sslip.io/m/gh
"""模拟撮合测试：可交易价格口径（涨停买不进/跌停卖不出）、部分成交。"""

from __future__ import annotations

from decimal import Decimal

from common.enums import OrderSide
from common.models import Fill, OrderRequest
from engine.dal.memory import InMemoryOrderRepository
from engine.gateway.sim import SimBrokerAdapter
from tests.conftest import make_quote, make_security


def _broker_with(price, prev_close):
    broker = SimBrokerAdapter("acc")
    sec = make_security()
    quote = make_quote(price=price, prev_close=prev_close)
    broker.set_market({sec.symbol: quote}, {sec.symbol: sec}, {sec.symbol: Decimal(prev_close)})
    return broker, sec, quote


def _req(side=OrderSide.BUY, price="10.00", qty=1000):
    return OrderRequest(
        account_id="acc", client_order_id="CO-1", trace_id="t1", symbol="600000.SH",
        side=side, price=Decimal(price), qty=qty,
    )


def test_normal_full_fill():
    broker, sec, quote = _broker_with("10.00", "10.00")
    ack = broker.place_order(_req())
    fill = broker.match(ack.broker_order_id, Decimal("1"))
    assert fill is not None
    assert fill.qty == 1000
    assert fill.price == Decimal("10.0000")


def test_limit_up_buy_not_filled():
    """涨停价买单撮合不成交（买不进）。"""
    broker, sec, quote = _broker_with("11.00", "10.00")  # 当前价=涨停价
    ack = broker.place_order(_req(price="11.00"))
    fill = broker.match(ack.broker_order_id, Decimal("1"))
    assert fill is None


def test_limit_down_sell_not_filled():
    """跌停价卖单撮合不成交（卖不出）。"""
    broker, sec, quote = _broker_with("9.00", "10.00")  # 当前价=跌停价
    ack = broker.place_order(_req(side=OrderSide.SELL, price="9.00"))
    fill = broker.match(ack.broker_order_id, Decimal("1"))
    assert fill is None


def test_partial_fill_then_complete():
    """部分成交：一笔委托对应多笔成交。"""
    broker, sec, quote = _broker_with("10.00", "10.00")
    ack = broker.place_order(_req(qty=1000))
    f1 = broker.match(ack.broker_order_id, Decimal("0.4"))
    assert f1 is not None and f1.qty == 400
    f2 = broker.match(ack.broker_order_id, Decimal("1"))
    assert f2 is not None and f2.qty == 600
    # 已全部成交，再撮合无结果
    assert broker.match(ack.broker_order_id, Decimal("1")) is None
    # 两笔成交 broker_trade_id 不同（可去重）
    assert f1.broker_trade_id != f2.broker_trade_id


def test_restored_order_continues_matching():
    broker, sec, quote = _broker_with("10.00", "10.00")
    repo = InMemoryOrderRepository()
    repo.save_order(_req(qty=1000), "PARTIALLY_FILLED")
    repo.update_order_status("CO-1", "PARTIALLY_FILLED", "BO-old")
    repo.save_trade(
        Fill(
            account_id="acc",
            broker_order_id="BO-old",
            client_order_id="CO-1",
            broker_trade_id="BT-old-400",
            trade_date=quote.ts.date(),
            symbol=sec.symbol,
            side=OrderSide.BUY,
            price=Decimal("10.00"),
            qty=400,
            ts=quote.ts,
        )
    )

    restarted = SimBrokerAdapter("acc", repo)
    restarted.restore_open_orders()
    restarted.set_market(
        {sec.symbol: quote}, {sec.symbol: sec}, {sec.symbol: Decimal("10.00")}
    )
    fill = restarted.match("BO-old", Decimal("1"))

    assert fill is not None
    assert fill.qty == 600
    assert fill.broker_trade_id == "BT-BO-old-1000"
