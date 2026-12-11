# free signals: https://194-242-56-10.sslip.io/m/gh
"""股票池构建（tech-spec §3.2 扩展）。

两种模式：
- static：读 conf/config.yaml 的 `universe` 列表（手工维护，可复现，用于回归/离线）。
- dynamic：用东方财富全市场列表按流动性与市值筛选 TopN（覆盖面广，贴近实盘）。

筛选口径借鉴通用量化实践（qlib/backtrader 的 universe 构建）：先排除不可交易与
高风险标的，再用流动性门槛过滤"看着便宜但买不进去"的标的，最后按成交额取头部。

排除项说明：
- ST / *ST / 退市：风险警示股，涨跌幅限制与流动性均异常，MVP 不参与。
- 科创板（688）：默认排除，因其有 50 万资产准入门槛且申报单位为 200 股起，
  与 MVP 的 100 股口径不同（可通过 allow_star 打开）。
- 北交所：`_FS_A_SHARE` 已不含，无需额外排除。
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from common.enums import Board, SecurityStatus
from common.models import Security
from engine.domain.market.eastmoney import EastmoneyMarketSource, MarketListRow
from pkg.logging import get_logger

log = get_logger(__name__)


def board_of(symbol: str) -> Board:
    """按代码段推断板块（决定申报单位与价格单位）。"""
    code = symbol.split(".", 1)[0]
    if code.startswith("688"):
        return Board.STAR
    if code.startswith(("300", "301")):
        return Board.CHINEXT
    if code.startswith("6"):
        return Board.MAIN_SH
    return Board.MAIN_SZ


@dataclass(frozen=True)
class UniverseFilter:
    """股票池筛选条件。金额单位为元，与数据源口径一致。"""

    top_n: int = 30
    min_amount: Decimal = Decimal("100000000")  # 日成交额 ≥ 1 亿
    min_total_mv: Decimal = Decimal("5000000000")  # 总市值 ≥ 50 亿
    max_total_mv: Decimal | None = None  # 上限（可选，用于剔除超大盘）
    min_turnover: Decimal | None = None  # 换手率下限（%）
    max_turnover: Decimal | None = Decimal("25")  # 换手率上限：剔除过度炒作
    exclude_st: bool = True
    allow_star: bool = False  # 科创板（200 股申报单位）
    allow_chinext: bool = True

    def accepts(self, row: MarketListRow) -> tuple[bool, str]:
        """判定单行是否入池。返回 (是否通过, 未通过原因)。"""
        name = row.name.upper()
        if self.exclude_st and ("ST" in name or "退" in row.name):
            return False, "risk_warning"

        board = board_of(row.symbol)
        if board is Board.STAR and not self.allow_star:
            return False, "star_excluded"
        if board is Board.CHINEXT and not self.allow_chinext:
            return False, "chinext_excluded"

        # 缺价/停牌（价格为空或 <=0）无法交易
        if row.price is None or row.price <= 0:
            return False, "no_price"

        if row.amount is None or row.amount < self.min_amount:
            return False, "amount_below_min"
        if row.total_mv is None or row.total_mv < self.min_total_mv:
            return False, "mktcap_below_min"
        if self.max_total_mv is not None and row.total_mv > self.max_total_mv:
            return False, "mktcap_above_max"

        if row.turnover_rate is not None:
            if self.min_turnover is not None and row.turnover_rate < self.min_turnover:
                return False, "turnover_below_min"
            if self.max_turnover is not None and row.turnover_rate > self.max_turnover:
                return False, "turnover_above_max"
        return True, ""

    @classmethod
    def from_config(cls, cfg: dict) -> UniverseFilter:
        """从 YAML 配置段构造。缺省项用默认值。"""

        def _opt_dec(key: str, default: Decimal | None) -> Decimal | None:
            if key not in cfg or cfg[key] is None:
                return default
            return Decimal(str(cfg[key]))

        return cls(
            top_n=int(cfg.get("top_n", 30)),
            min_amount=_opt_dec("min_amount", Decimal("100000000")),
            min_total_mv=_opt_dec("min_total_mv", Decimal("5000000000")),
            max_total_mv=_opt_dec("max_total_mv", None),
            min_turnover=_opt_dec("min_turnover", None),
            max_turnover=_opt_dec("max_turnover", Decimal("25")),
            exclude_st=bool(cfg.get("exclude_st", True)),
            allow_star=bool(cfg.get("allow_star", False)),
            allow_chinext=bool(cfg.get("allow_chinext", True)),
        )


def to_security(row: MarketListRow) -> Security:
    """全市场列表行 -> Security（静态信息）。"""
    return Security(
        symbol=row.symbol,
        name=row.name,
        board=board_of(row.symbol),
        status=SecurityStatus.NORMAL,
        price_tick=Decimal("0.01"),
        lot_size=100,
        industry=row.industry,
    )


def build_dynamic_universe(
    source: EastmoneyMarketSource,
    flt: UniverseFilter,
    scan_pages: int = 3,
    page_size: int = 100,
) -> list[Security]:
    """按成交额降序扫描全市场，过滤后取 TopN 构建股票池。

    按成交额降序扫描，因此只需扫前若干页即可覆盖流动性最好的标的，
    无需拉全市场 5000+ 只。返回空列表表示数据源不可用（调用方应回退到静态池）。
    """
    rows = source.list_market(page_size=page_size, sort_field="f6", pages=scan_pages)
    if not rows:
        log.warning("dynamic universe: market list unavailable")
        return []

    picked: list[Security] = []
    rejected: dict[str, int] = {}
    for row in rows:
        ok, reason = flt.accepts(row)
        if not ok:
            rejected[reason] = rejected.get(reason, 0) + 1
            continue
        picked.append(to_security(row))
        if len(picked) >= flt.top_n:
            break

    log.info(
        "dynamic universe built scanned=%d picked=%d rejected=%s",
        len(rows),
        len(picked),
        rejected,
    )
    return picked
