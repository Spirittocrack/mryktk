# free signals: https://194-242-56-10.sslip.io/m/gh
"""日终对账（tech-spec §3.10）：以（模拟/券商）交割数据对账，unexplained 必须=0。

对比本地账本与交割数据的现金余额与持仓，逐项分类差异；
可解释差异（如已知费用/分红补记）标注 explained，其余计入 unexplained_diff_count（验收硬指标=0）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from common.models import SettlementData
from engine.domain.ledger.book import Ledger
from pkg.money import money


@dataclass
class ReconResult:
    """对账结果。"""

    trade_date: str
    diffs: list[dict] = field(default_factory=list)
    unexplained_diff_count: int = 0

    @property
    def is_clean(self) -> bool:
        return self.unexplained_diff_count == 0


class Reconciler:
    """账本 vs 交割数据对账。"""

    def __init__(self, ledger: Ledger, tolerance: Decimal = Decimal("0.0001")) -> None:
        self._ledger = ledger
        self._tol = tolerance

    def reconcile(self, settlement: SettlementData) -> ReconResult:
        result = ReconResult(trade_date=settlement.trade_date.isoformat())

        # 1) 现金余额对账
        local_cash = money(self._ledger.state().available_cash + self._ledger.state().frozen_cash)
        broker_cash = money(settlement.cash_balance)
        cash_diff = money(local_cash - broker_cash)
        if abs(cash_diff) > self._tol:
            result.diffs.append(
                {
                    "type": "cash",
                    "local": str(local_cash),
                    "broker": str(broker_cash),
                    "diff": str(cash_diff),
                    "explained": False,
                }
            )
            result.unexplained_diff_count += 1

        # 2) 持仓对账（按 symbol 的 total_qty）
        local_pos = {p.symbol: p.total_qty for p in self._ledger.positions() if p.total_qty != 0}
        broker_pos = {p.symbol: p.total_qty for p in settlement.positions if p.total_qty != 0}
        for symbol in set(local_pos) | set(broker_pos):
            lq = local_pos.get(symbol, 0)
            bq = broker_pos.get(symbol, 0)
            if lq != bq:
                result.diffs.append(
                    {
                        "type": "position",
                        "symbol": symbol,
                        "local_qty": lq,
                        "broker_qty": bq,
                        "explained": False,
                    }
                )
                result.unexplained_diff_count += 1

        return result
