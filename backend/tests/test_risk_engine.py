"""风控测试：越权/超限拦截、并发不超仓、日内-2%、回撤8%/10%。"""

from __future__ import annotations

from decimal import Decimal

from common.enums import OrderSide, RiskState
from common.models import AccountSnapshot, TradeIntent
from engine.domain.risk.engine import RiskEngine
from tests.conftest import BASE_TS, make_security


def _snapshot(net="100000", cash="100000", total_pos="0", by_symbol=None, by_ind=None,
              daily=Decimal("0"), dd=Decimal("0")) -> AccountSnapshot:
    return AccountSnapshot(
        account_id="test-acc",
        net_asset=Decimal(net),
        available_cash=Decimal(cash),
        frozen_cash=Decimal("0"),
        total_position_value=Decimal(total_pos),
        daily_pnl_ratio=daily,
        drawdown_ratio=dd,
        positions_value_by_symbol=by_symbol or {},
        positions_value_by_industry=by_ind or {},
    )


def _intent(qty=1000, price="10.00") -> TradeIntent:
    return TradeIntent(
        trace_id="t1", symbol="600000.SH", side=OrderSide.BUY,
        target_qty=qty, ref_price=Decimal(price), ts=BASE_TS,
    )


def test_single_stock_limit_downscales():
    """单股 <=10%：净资产 10 万，单股上限 1 万 -> 最多买 1000 股@10。"""
    risk = RiskEngine()
    sec = make_security()
    d = risk.evaluate(_intent(qty=2000), _snapshot(), sec)
    assert d.approved
    assert d.adjusted_qty == 1000  # 被下调到 1 万市值


def test_total_position_limit():
    """总仓位 <=60%：已持 5.5 万，再买最多到 6 万 -> 只能加 5000 元=500 股。"""
    risk = RiskEngine()
    sec = make_security()
    snap = _snapshot(total_pos="55000", by_symbol={"other": Decimal("55000")},
                     by_ind={"other_ind": Decimal("55000")})
    d = risk.evaluate(_intent(qty=1000), snap, sec)
    assert d.approved
    assert d.adjusted_qty == 500


def test_industry_limit():
    """单行业 <=20%：同行业已持 1.8 万 -> 最多再加 2000 元=200 股。"""
    risk = RiskEngine()
    sec = make_security(industry="bank")
    snap = _snapshot(total_pos="18000", by_symbol={"601398.SH": Decimal("18000")},
                     by_ind={"bank": Decimal("18000")})
    d = risk.evaluate(_intent(qty=1000), snap, sec)
    assert d.approved
    assert d.adjusted_qty == 200


def test_daily_loss_halt_blocks_new_open():
    """当日 -2% -> 停新开仓。"""
    risk = RiskEngine()
    sec = make_security()
    d = risk.evaluate(_intent(), _snapshot(daily=Decimal("-0.02")), sec)
    assert not d.approved
    assert "停止新开仓" in (d.reject_reason or "")


def test_drawdown_halt_blocks_new_open():
    """回撤 10% -> 停新开仓。"""
    risk = RiskEngine()
    sec = make_security()
    d = risk.evaluate(_intent(), _snapshot(dd=Decimal("0.10")), sec)
    assert not d.approved


def test_drawdown_warn_still_allows():
    """回撤 8% 预警但不停开仓。"""
    risk = RiskEngine()
    sec = make_security()
    snap = _snapshot(dd=Decimal("0.08"))
    assert risk.runtime_state(snap) == RiskState.DRAWDOWN_WARN
    d = risk.evaluate(_intent(), snap, sec)
    assert d.approved


def test_market_stale_rejects():
    """行情异常 -> 拒绝依赖该行情的新单。"""
    risk = RiskEngine()
    sec = make_security()
    d = risk.evaluate(_intent(), _snapshot(), sec, market_stale=True)
    assert not d.approved
    assert "行情" in (d.reject_reason or "")


def test_gateway_unhealthy_rejects():
    risk = RiskEngine()
    sec = make_security()
    d = risk.evaluate(_intent(), _snapshot(), sec, gateway_healthy=False)
    assert not d.approved


def test_no_leverage_cash_limit():
    """不加杠杆：现金不足时按现金收敛数量。"""
    risk = RiskEngine()
    sec = make_security()
    # 现金仅 3000 -> 最多买 300 股@10（3000 元），但单股上限 10% of net(100000)=10000 不约束
    snap = _snapshot(cash="3000")
    d = risk.evaluate(_intent(qty=1000), snap, sec)
    assert d.approved
    assert d.adjusted_qty == 300


def test_concurrent_orders_not_oversize():
    """并发不超仓：可用现金已被在途冻结扣减，二单以剩余现金为准。

    模拟第一单通过后冻结 1 万，snapshot.available_cash 反映为 0，
    第二单应被现金限制拒绝（体现"预交易检查计入在途挂单"）。
    """
    risk = RiskEngine()
    sec = make_security()
    # 第二单时可用现金=0（第一单已冻结）
    snap = _snapshot(cash="0", total_pos="10000",
                     by_symbol={"600000.SH": Decimal("10000")},
                     by_ind={"bank": Decimal("10000")})
    d = risk.evaluate(_intent(qty=1000), snap, sec)
    assert not d.approved  # 无可用现金，全额拒绝


def test_sell_always_allowed_within_state():
    """卖出（减仓）不受开仓限额约束。"""
    risk = RiskEngine()
    sec = make_security()
    intent = TradeIntent(
        trace_id="s1", symbol="600000.SH", side=OrderSide.SELL,
        target_qty=500, ref_price=Decimal("10"), ts=BASE_TS,
    )
    d = risk.evaluate(intent, _snapshot(dd=Decimal("0.10")), sec)  # 即使停开仓
    assert d.approved
    assert d.adjusted_qty == 500
