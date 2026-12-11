# free signals: https://194-242-56-10.sslip.io/m/gh
"""engine 进程入口（tech-spec §1.1）：单实例锁 + 真实长驻交易循环。

同一账户全局唯一实例：PostgreSQL pg_advisory_lock（生产）+ 本地 lockfile（双保险）。
启动流程（§3.8 闸门）：单实例锁 -> 建账 -> 盘前恢复未完成订单并对账 -> 放行下单 -> tick 循环。
"""

from __future__ import annotations

import atexit
import os
import signal
import time
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from common.enums import Board, SecurityStatus, SecurityType, TradingCycle
from common.errors import SingleInstanceError
from common.models import Security
from engine.dal.sql import (
    SqlAuditRepository,
    SqlLedgerRepository,
    SqlMarketRepository,
    SqlOrderRepository,
    SqlReconciliationRepository,
    SqlRuntimeStateRepository,
    SqlTransactionManager,
)
from engine.dao.session import create_all, get_session_factory
from engine.domain.intent.builder import IntentBuilder
from engine.domain.ledger.book import Ledger
from engine.domain.market.eastmoney import EastmoneyMarketSource
from engine.domain.market.sources import build_realtime_feed
from engine.domain.market.universe import UniverseFilter, build_dynamic_universe
from engine.domain.order.manager import OrderManager
from engine.domain.risk.engine import RiskEngine
from engine.domain.strategy.registry import get_registry
from engine.engine_app import TradingEngine
from engine.gateway.sim import SimBrokerAdapter
from engine.orchestration.calendar_loader import build_calendar_for_year
from engine.orchestration.calendar_state_machine import CalendarStateMachine
from engine.orchestration.control import ControlHandler
from engine.orchestration.lifecycle import Lifecycle
from engine.orchestration.trading_loop import TradingLoop
from pkg.accounts import AccountProfile, account_profiles
from pkg.config import app_config
from pkg.logging import get_logger, setup_logging

log = get_logger(__name__)

# 交易时间以北京时间为准
_TZ = ZoneInfo("Asia/Shanghai")


class FileLock:
    """本地文件锁（单实例保证的本地一半）。"""

    def __init__(self, account_id: str) -> None:
        self._path = Path(f"/tmp/astock-engine-{account_id}.lock")
        self._fd: int | None = None

    def acquire(self) -> None:
        for _ in range(2):
            try:
                self._fd = os.open(self._path, os.O_CREAT | os.O_EXCL | os.O_RDWR)
                os.write(self._fd, str(os.getpid()).encode())
                return
            except FileExistsError as exc:
                if self._remove_stale_lock():
                    continue
                raise SingleInstanceError(
                    f"账户 {self._path.stem} 已有下单实例（lockfile 存在）"
                ) from exc
        raise SingleInstanceError(f"账户 {self._path.stem} 无法获取单实例锁")

    def _remove_stale_lock(self) -> bool:
        """进程异常退出后清理残留锁文件，避免服务永久无法重启。"""
        try:
            pid = int(self._path.read_text().strip())
            os.kill(pid, 0)
            return False
        except ProcessLookupError:
            self._path.unlink(missing_ok=True)
            return True
        except PermissionError:
            return False
        except (OSError, ValueError):
            self._path.unlink(missing_ok=True)
            return True

    def release(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None
        try:
            self._path.unlink(missing_ok=True)
        except OSError:
            pass


def acquire_single_instance(account_id: str) -> FileLock:
    """获取单实例锁；获取失败即拒绝启动。"""
    lock = FileLock(account_id)
    lock.acquire()
    atexit.register(lock.release)
    return lock


def load_static_universe(config_key: str = "universe") -> list[Security]:
    """从配置读取固定交易池。"""
    cfg = app_config()
    out: list[Security] = []
    for item in cfg.get(config_key, []) or []:
        out.append(
            Security(
                symbol=item["symbol"],
                name=item.get("name"),
                board=Board(item.get("board", "MAIN_SH")),
                status=SecurityStatus.NORMAL,
                price_tick=Decimal(str(item.get("price_tick", "0.01"))),
                lot_size=int(item.get("lot_size", 100)),
                industry=item.get("industry"),
                security_type=SecurityType(item.get("security_type", "STOCK")),
                trading_cycle=TradingCycle(item.get("trading_cycle", "T1")),
                quantity_unit=str(item.get("quantity_unit", "股")),
                daily_limit_ratio=(
                    Decimal(str(item["daily_limit_ratio"]))
                    if item.get("daily_limit_ratio") is not None
                    else None
                ),
            )
        )
    return out


def load_universe(
    market_repo: SqlMarketRepository | None = None,
    profile: AccountProfile | None = None,
) -> list[Security]:
    """构建股票池。

    mode=dynamic 时按流动性/市值从全市场筛 TopN。取数失败按两级兜底，
    保证引擎不会因数据源抖动而空跑（股票池为空 = 不产生任何信号）：
      1) 上一次成功落库的股票池（免费源限频是常态，不应让池子骤缩到 6 只）
      2) conf/config.yaml 的静态列表
    """
    cfg = app_config()
    if profile is not None and profile.key == TradingCycle.T0:
        configured = load_static_universe("t0_universe")
        persisted = (
            [
                security
                for security in market_repo.list_securities()
                if security.trading_cycle == TradingCycle.T0
            ]
            if market_repo is not None
            else []
        )
        by_symbol = {security.symbol: security for security in [*configured, *persisted]}
        return list(by_symbol.values())
    builder_cfg = cfg.get("universe_builder", {}) or {}
    if str(builder_cfg.get("mode", "static")).lower() != "dynamic":
        return load_static_universe()

    flt = UniverseFilter.from_config(builder_cfg)
    source = EastmoneyMarketSource()
    try:
        dynamic = build_dynamic_universe(
            source, flt, scan_pages=int(builder_cfg.get("scan_pages", 3))
        )
        if dynamic:
            return dynamic

        if market_repo is not None:
            persisted = [
                security
                for security in market_repo.list_securities()
                if security.trading_cycle == TradingCycle.T1
            ]
            if persisted:
                log.warning(
                    "dynamic universe unavailable, reusing persisted universe size=%d",
                    len(persisted),
                )
                return _enrich_security_names(persisted, source)

        log.warning("dynamic universe empty, falling back to static universe")
        return load_static_universe()
    finally:
        source.close()


def _enrich_security_names(
    securities: list[Security], source: EastmoneyMarketSource
) -> list[Security]:
    """为历史证券主数据补名称；单个查询失败不影响引擎启动。"""
    enriched: list[Security] = []
    for security in securities:
        if security.name:
            enriched.append(security)
            continue
        try:
            hits = source.search(security.symbol.split(".", 1)[0], limit=3)
            match = next((hit for hit in hits if hit.symbol == security.symbol), None)
        except Exception as exc:
            log.warning("security name lookup failed symbol=%s err=%s", security.symbol, exc)
            match = None
        enriched.append(security.model_copy(update={"name": match.name}) if match else security)
    return enriched


def backfill_security_names(market_repo: SqlMarketRepository) -> int:
    """为升级前已落库的证券补名称，返回本次补全数量。"""
    missing = [security for security in market_repo.list_securities() if not security.name]
    if not missing:
        return 0
    source = EastmoneyMarketSource()
    try:
        enriched = _enrich_security_names(missing, source)
    finally:
        source.close()
    count = 0
    for security in enriched:
        if security.name:
            market_repo.upsert_security(security)
            count += 1
    return count


def build_loop(profile: AccountProfile | None = None) -> TradingLoop:
    """组装单个账户交易循环；两个账户共享 DB，但运行态和账本完全隔离。"""
    cfg = app_config()
    profile = profile or account_profiles()[TradingCycle.T1]
    account_id = profile.account_id

    create_all()
    sf = get_session_factory()
    fill_transaction = SqlTransactionManager(sf)
    order_repo = SqlOrderRepository(sf, fill_transaction)
    ledger_repo = SqlLedgerRepository(sf, fill_transaction)
    market_repo = SqlMarketRepository(sf)
    audit_repo = SqlAuditRepository(sf)
    runtime_repo = SqlRuntimeStateRepository(sf)
    reconciliation_repo = SqlReconciliationRepository(sf)

    universe = load_universe(market_repo, profile)
    allowed = set(profile.eligible_security_types)
    universe = [
        security
        for security in universe
        if security.trading_cycle == profile.key and security.security_type in allowed
    ]
    for security in universe:
        market_repo.upsert_security(security)
    if profile.key == TradingCycle.T1:
        backfilled = backfill_security_names(market_repo)
        if backfilled:
            log.info("security names backfilled count=%d", backfilled)

    ledger = Ledger(
        account_id,
        ledger_repo,
        trading_cycle=profile.key,
        display_name=profile.display_name,
    )
    ledger.init_account(profile.initial_cash)
    broker = SimBrokerAdapter(account_id, order_repo, ledger)
    order_mgr = OrderManager(
        account_id, order_repo, ledger, broker, transaction_manager=fill_transaction
    )
    control = ControlHandler(account_id, runtime_repo, order_repo, order_mgr)
    engine = TradingEngine(
        account_id,
        ledger,
        RiskEngine(),
        order_mgr,
        order_repo,
        IntentBuilder(),
        audit_repo=audit_repo,
    )

    lifecycle = Lifecycle(account_id, order_repo, broker, ledger)
    recovered = lifecycle.recover()
    recovered_controls = control.consume_pending()
    lifecycle.enable_trading()
    log.info(
        "recovery done account=%s restored_orders=%d controls=%d gate=%s",
        profile.key.value,
        len(recovered),
        recovered_controls,
        lifecycle.gate.value,
    )

    now = datetime.now(_TZ)
    calendar = build_calendar_for_year(now.year)
    state_machine = CalendarStateMachine(
        calendar,
        on_change=lambda a, b: (
            audit_repo.log_state_change(a.value, b.value),
            log.info("state change account=%s %s -> %s", profile.key.value, a.value, b.value),
        ),
    )
    market_cfg = cfg.get("market", {})
    engine_cfg = cfg.get("engine", {})
    strategy_name = str(engine_cfg.get("strategy", "trend_rs"))
    strategy = get_registry().get(strategy_name) or get_registry().get("trend_rs")
    log.info(
        "strategy selected account=%s name=%s version=%s universe=%d",
        profile.key.value,
        strategy.name,
        strategy.version,
        len(universe),
    )
    return TradingLoop(
        account_id=account_id,
        engine=engine,
        broker=broker,
        feed=build_realtime_feed(),
        state_machine=state_machine,
        strategy=strategy,
        universe=universe,
        order_repo=order_repo,
        ledger=ledger,
        runtime_repo=runtime_repo,
        reconciliation_repo=reconciliation_repo,
        control=control,
        stale_threshold_sec=int(market_cfg.get("stale_threshold_sec", 60)),
        decision_interval_sec=int(engine_cfg.get("decision_interval_sec", 300)),
    )


_running = True


def _handle_signal(signum, frame) -> None:
    """优雅退出：收到信号后跳出主循环（不杀进程中断记账）。"""
    global _running
    log.info("signal %s received, shutting down gracefully", signum)
    _running = False


def main() -> None:
    """engine 主入口：为 T+1/T+0 各建立一个隔离循环。"""
    setup_logging()
    profiles = list(account_profiles().values())
    locks: list[FileLock] = []
    try:
        for profile in profiles:
            locks.append(acquire_single_instance(profile.account_id))
    except Exception:
        for lock in locks:
            lock.release()
        raise
    log.info(
        "engine starting accounts=%s",
        ",".join(profile.key.value for profile in profiles),
    )

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)
    loops = [build_loop(profile) for profile in profiles]
    cfg = app_config()
    tick_interval = int(cfg.get("engine", {}).get("tick_interval_sec", 1))
    poll_interval = int(cfg.get("engine", {}).get("quote_poll_sec", 15))
    log.info(
        "trading loops started accounts=%d tick=%ss poll=%ss",
        len(loops),
        tick_interval,
        poll_interval,
    )

    last_poll = 0.0
    while _running:
        now = datetime.now(_TZ)
        try:
            if time.monotonic() - last_poll >= poll_interval:
                for loop in loops:
                    summary = loop.tick(now.replace(tzinfo=None))
                    if summary.get("signals") or summary.get("orders"):
                        log.info("tick summary account_id=%s summary=%s", loop.account_id, summary)
                last_poll = time.monotonic()
            else:
                for loop in loops:
                    loop.consume_control_commands()
                    loop._sm.tick(now.replace(tzinfo=None))
        except Exception as exc:
            log.exception("tick failed err=%s", exc)
        time.sleep(tick_interval)

    for lock in locks:
        lock.release()
    log.info("engine stopped")


if __name__ == "__main__":
    main()
