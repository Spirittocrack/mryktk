# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""交易账户配置解析。

默认账户始终为 T+1，保留旧版 ``account`` 配置兼容；新配置用 ``accounts``
声明多个相互隔离的账户。账户本金、交易制度和可交易资产类型由后端统一下发。
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from common.enums import AccountMode, SecurityType, TradingCycle
from pkg.config import app_config


@dataclass(frozen=True)
class AccountProfile:
    key: TradingCycle
    account_id: str
    display_name: str
    mode: AccountMode
    initial_cash: Decimal
    universe: str
    eligible_security_types: tuple[SecurityType, ...]


_DEFAULT_ELIGIBLE = {
    TradingCycle.T1: (SecurityType.STOCK,),
    TradingCycle.T0: (
        SecurityType.BOND,
        SecurityType.CONVERTIBLE_BOND,
        SecurityType.BOND_ETF,
        SecurityType.MONEY_ETF,
    ),
}


def account_profiles() -> dict[TradingCycle, AccountProfile]:
    """返回 T+1/T+0 账户配置；缺失项按兼容默认值补齐。"""
    cfg = app_config()
    legacy = cfg.get("account", {}) or {}
    raw_accounts = cfg.get("accounts", {}) or {}
    defaults = {
        TradingCycle.T1: {
            "account_id": legacy.get("account_id", "sim-default"),
            "display_name": "T+1 股票账户",
            "mode": legacy.get("mode", "SIM"),
            "initial_cash": legacy.get("initial_cash", "500000.0000"),
            "universe": "equity",
        },
        TradingCycle.T0: {
            "account_id": "sim-t0",
            "display_name": "T+0 灵活交易账户",
            "mode": "SIM",
            "initial_cash": "500000.0000",
            "universe": "t0",
        },
    }
    profiles: dict[TradingCycle, AccountProfile] = {}
    for cycle in (TradingCycle.T1, TradingCycle.T0):
        raw = {**defaults[cycle], **(raw_accounts.get(cycle.value, {}) or {})}
        eligible = tuple(
            SecurityType(value)
            for value in raw.get(
                "eligible_security_types",
                [item.value for item in _DEFAULT_ELIGIBLE[cycle]],
            )
        )
        profiles[cycle] = AccountProfile(
            key=cycle,
            account_id=str(raw["account_id"]),
            display_name=str(raw["display_name"]),
            mode=AccountMode(raw.get("mode", "SIM")),
            initial_cash=Decimal(str(raw.get("initial_cash", "500000.0000"))),
            universe=str(raw.get("universe", cycle.value.lower())),
            eligible_security_types=eligible,
        )
    return profiles


def account_profile(cycle: TradingCycle | str = TradingCycle.T1) -> AccountProfile:
    return account_profiles()[TradingCycle(cycle)]
