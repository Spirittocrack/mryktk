# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""共享测试夹具与构造器。"""

from __future__ import annotations

import os
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from common.enums import Board, SecurityStatus
from common.models import Kline, Quote, Security
from engine.dal.memory import InMemoryLedgerRepository, InMemoryOrderRepository
from engine.domain.ledger.book import Ledger
from pkg.astock_rules import FeeRule

# 固定基准时间，避免依赖 wall-clock
BASE_TS = datetime(2026, 1, 5, 10, 0, 0)


@pytest.fixture(autouse=True, scope="session")
def _isolate_test_db(tmp_path_factory):
    """把测试用 DB 指向临时目录，避免在仓库内生成 astock_local.db 污染工作区。

    api 层已改为 DB-backed（engine 写、api 读），TestClient 会触发建表；
    此处在 session 级设置 DATABASE_URL 并重置模块级缓存的 engine/单例。
    """
    db_path = tmp_path_factory.mktemp("db") / "test.db"
    os.environ["DATABASE_URL"] = f"sqlite+pysqlite:///{db_path}"

    # 重置 pkg.config 的 lru_cache 与 dao.session 的模块级 engine，确保读到新 URL
    from engine.dao import session as dao_session

    dao_session._engine = None
    dao_session._SessionLocal = None
    yield
    dao_session._engine = None
    dao_session._SessionLocal = None


def make_security(
    symbol: str = "600000.SH", industry: str = "bank", name: str | None = "浦发银行"
) -> Security:
    return Security(
        symbol=symbol,
        name=name,
        board=Board.MAIN_SH,
        status=SecurityStatus.NORMAL,
        price_tick=Decimal("0.01"),
        lot_size=100,
        industry=industry,
    )


def make_quote(
    symbol: str = "600000.SH",
    price: str = "10.00",
    prev_close: str = "10.00",
    ts: datetime = BASE_TS,
    stale: bool = False,
) -> Quote:
    p = Decimal(price)
    pc = Decimal(prev_close)
    return Quote(
        symbol=symbol,
        ts=ts,
        price=p,
        prev_close=pc,
        limit_up=(pc * Decimal("1.1")).quantize(Decimal("0.01")),
        limit_down=(pc * Decimal("0.9")).quantize(Decimal("0.01")),
        stale=stale,
    )


def fee_rules() -> list[FeeRule]:
    d = date(2026, 1, 1)
    return [
        FeeRule("COMMISSION", Decimal("0.00025"), Decimal("5.0000"), d, "BOTH"),
        FeeRule("STAMP_TAX", Decimal("0.0005"), Decimal("0"), d, "SELL"),
        FeeRule("TRANSFER_FEE", Decimal("0.00001"), Decimal("0"), d, "BOTH"),
    ]


@pytest.fixture
def ledger() -> Ledger:
    lg = Ledger("test-acc", InMemoryLedgerRepository(), fee_rules=fee_rules())
    lg.init_account(Decimal("100000"))
    return lg


@pytest.fixture
def order_repo() -> InMemoryOrderRepository:
    return InMemoryOrderRepository()


def make_klines(symbol: str, closes: list[str], start: date = date(2026, 1, 1)) -> list[Kline]:
    """生成日线序列，用于策略/回测。"""
    out: list[Kline] = []
    d = start
    for i, c in enumerate(closes):
        price = Decimal(c)
        out.append(
            Kline(
                symbol=symbol,
                ts=datetime(d.year, d.month, d.day, 15, 0, 0) + timedelta(days=i),
                freq="1d",
                open=price,
                high=price,
                low=price,
                close=price,
                volume=Decimal("1000000"),
                data_version=f"v{i}",
            )
        )
    return out
