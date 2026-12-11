# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""自选股仓储（DB）。

与其他 Sql*Repository 同构：account_id + symbol 唯一，重复添加走幂等更新。
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from engine.dao import models as m
from pkg.logging import get_logger

log = get_logger(__name__)


@dataclass(frozen=True)
class WatchItem:
    """自选股条目。"""

    symbol: str
    name: str | None
    note: str | None
    sort_order: int


class SqlWatchlistRepository:
    """自选股仓储。"""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._sf = session_factory

    def list_items(self, account_id: str) -> list[WatchItem]:
        """按 sort_order 再按添加顺序列出。"""
        with self._sf() as s:
            rows = s.scalars(
                select(m.WatchlistItem)
                .where(m.WatchlistItem.account_id == account_id)
                .order_by(m.WatchlistItem.sort_order, m.WatchlistItem.id)
            ).all()
            return [
                WatchItem(
                    symbol=r.symbol,
                    name=r.name,
                    note=r.note,
                    sort_order=r.sort_order or 0,
                )
                for r in rows
            ]

    def add(
        self,
        account_id: str,
        symbol: str,
        name: str | None = None,
        note: str | None = None,
    ) -> bool:
        """新增自选股。已存在则更新名称/备注并返回 False（幂等，不报错）。"""
        try:
            with self._sf() as s, s.begin():
                existing = s.scalar(
                    select(m.WatchlistItem).where(
                        m.WatchlistItem.account_id == account_id,
                        m.WatchlistItem.symbol == symbol,
                    )
                )
                if existing is not None:
                    if name:
                        existing.name = name
                    if note is not None:
                        existing.note = note
                    return False
                # 追加到末尾
                max_order = s.scalar(
                    select(m.WatchlistItem.sort_order)
                    .where(m.WatchlistItem.account_id == account_id)
                    .order_by(m.WatchlistItem.sort_order.desc())
                    .limit(1)
                )
                s.add(
                    m.WatchlistItem(
                        account_id=account_id,
                        symbol=symbol,
                        name=name,
                        note=note,
                        sort_order=(max_order or 0) + 1,
                    )
                )
        except IntegrityError:
            # 并发添加时唯一约束兜底
            log.info("watchlist duplicate symbol=%s", symbol)
            return False
        return True

    def remove(self, account_id: str, symbol: str) -> bool:
        """删除自选股。返回是否实际删除了记录。"""
        with self._sf() as s, s.begin():
            result = s.execute(
                delete(m.WatchlistItem).where(
                    m.WatchlistItem.account_id == account_id,
                    m.WatchlistItem.symbol == symbol,
                )
            )
            return result.rowcount > 0

    def exists(self, account_id: str, symbol: str) -> bool:
        with self._sf() as s:
            row = s.scalar(
                select(m.WatchlistItem).where(
                    m.WatchlistItem.account_id == account_id,
                    m.WatchlistItem.symbol == symbol,
                )
            )
            return row is not None
