# free signals: https://194-242-56-10.sslip.io/m/gh
"""风控参数（参数化 + 带生效日期管理）。

从 conf/risk_params.yaml 加载默认值；实盘前按风险承受度重定。
AI 无权写入这些参数（Hard 边界，代码硬隔离）。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from pkg.config import risk_params_config


@dataclass(frozen=True)
class RiskParams:
    """风控阈值集合。全部 Decimal，禁用 float。"""

    max_total_position_ratio: Decimal = Decimal("0.60")
    max_single_stock_ratio: Decimal = Decimal("0.10")
    max_single_industry_ratio: Decimal = Decimal("0.20")
    allow_leverage: bool = False
    daily_loss_halt_ratio: Decimal = Decimal("0.02")
    drawdown_warn_ratio: Decimal = Decimal("0.08")
    drawdown_halt_ratio: Decimal = Decimal("0.10")
    effective_date: date = date(2026, 1, 1)


def load_risk_params() -> RiskParams:
    """从配置加载风控参数。"""
    cfg = risk_params_config()
    p = cfg.get("params", {})
    eff = cfg.get("effective_date", "2026-01-01")
    return RiskParams(
        max_total_position_ratio=Decimal(str(p.get("max_total_position_ratio", "0.60"))),
        max_single_stock_ratio=Decimal(str(p.get("max_single_stock_ratio", "0.10"))),
        max_single_industry_ratio=Decimal(str(p.get("max_single_industry_ratio", "0.20"))),
        allow_leverage=bool(p.get("allow_leverage", False)),
        daily_loss_halt_ratio=Decimal(str(p.get("daily_loss_halt_ratio", "0.02"))),
        drawdown_warn_ratio=Decimal(str(p.get("drawdown_warn_ratio", "0.08"))),
        drawdown_halt_ratio=Decimal(str(p.get("drawdown_halt_ratio", "0.10"))),
        effective_date=date.fromisoformat(str(eff)),
    )
