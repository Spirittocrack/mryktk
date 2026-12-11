# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""费用参数化：从 conf 加载 FeeRule 列表。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from pkg.astock_rules import FeeRule
from pkg.config import fee_schedule_config


def load_fee_rules() -> list[FeeRule]:
    """从 conf/fee_schedule.yaml 加载费用规则。"""
    cfg = fee_schedule_config()
    rules: list[FeeRule] = []
    for item in cfg.get("fees", []):
        rules.append(
            FeeRule(
                fee_type=item["fee_type"],
                rate=Decimal(str(item["rate"])),
                min_charge=Decimal(str(item["min_charge"])),
                effective_date=date.fromisoformat(item["effective_date"]),
                side=item.get("side", "BOTH"),
            )
        )
    return rules
