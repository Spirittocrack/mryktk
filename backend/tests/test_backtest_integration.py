# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""全链路集成 + 回测测试：验证 signal->风控->委托->成交->账本一致，回测复用同口径。"""

from __future__ import annotations

from decimal import Decimal

from backtest.engine import BacktestEngine
from common.enums import Board, SecurityStatus
from common.models import Security
from engine.domain.strategy.trend_rs import TrendRelativeStrength
from tests.conftest import fee_rules, make_klines


def _securities():
    return {
        "600000.SH": Security(symbol="600000.SH", board=Board.MAIN_SH,
                              status=SecurityStatus.NORMAL, lot_size=100, industry="bank"),
    }


def test_backtest_runs_and_produces_metrics():
    """上升趋势序列应触发买入信号并成交，回测产出指标。"""
    # 20 日均线预热后持续上涨 -> 短均线上穿 + 相对强弱为正
    closes = [str(10 + i * 0.2) for i in range(40)]
    klines = {"600000.SH": make_klines("600000.SH", closes)}
    trading_days = [k.ts.date() for k in klines["600000.SH"]]

    bt = BacktestEngine("bt-acc", TrendRelativeStrength(), _securities(),
                        initial_cash=Decimal("100000"), fee_rules=fee_rules())
    result = bt.run(klines, trading_days, ai_mode="NO_AI")

    assert result.strategy_version == "1.0.0"
    assert len(result.equity_curve) == len(trading_days)
    assert "max_drawdown" in result.metrics
    assert result.metrics["num_trades"] >= 1  # 至少成交一笔（趋势买入）
    # 净资产始终为正
    assert all(v > 0 for v in result.equity_curve)


def test_backtest_no_trades_when_flat():
    """横盘序列不产生金叉买入信号 -> 无成交。"""
    closes = ["10.00"] * 40
    klines = {"600000.SH": make_klines("600000.SH", closes)}
    trading_days = [k.ts.date() for k in klines["600000.SH"]]
    bt = BacktestEngine("bt-acc2", TrendRelativeStrength(), _securities(),
                        initial_cash=Decimal("100000"), fee_rules=fee_rules())
    result = bt.run(klines, trading_days)
    assert result.metrics["num_trades"] == 0
    # 无交易时净资产恒等于初始本金
    assert result.final_equity == Decimal("100000.0000")
