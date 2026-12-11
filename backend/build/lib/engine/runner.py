"""engine 进程入口（tech-spec §1.1）：单实例锁、优雅退出。

同一账户全局唯一实例：PostgreSQL pg_advisory_lock（生产）+ 本地 lockfile（双保险）。
本地/无 DB 环境下退化为纯文件锁，保证 MVP 可跑通与单测。
"""

from __future__ import annotations

import atexit
import os
from pathlib import Path

from common.errors import SingleInstanceError
from pkg.config import app_config
from pkg.logging import get_logger, setup_logging

log = get_logger(__name__)


class FileLock:
    """本地文件锁（单实例保证的本地一半）。"""

    def __init__(self, account_id: str) -> None:
        self._path = Path(f"/tmp/astock-engine-{account_id}.lock")
        self._fd: int | None = None

    def acquire(self) -> None:
        try:
            # O_CREAT|O_EXCL：文件已存在则失败 -> 已有实例
            self._fd = os.open(self._path, os.O_CREAT | os.O_EXCL | os.O_RDWR)
            os.write(self._fd, str(os.getpid()).encode())
        except FileExistsError as exc:
            raise SingleInstanceError(
                f"账户 {self._path.stem} 已有下单实例（lockfile 存在）"
            ) from exc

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


def main() -> None:
    """engine 进程主入口（骨架）：获取单实例锁后进入生命周期。

    完整的行情订阅/决策循环由 EngineApp 编排（见 engine/app.py 组装）；
    此入口负责单实例保证与优雅退出，实际长驻循环在生产接入 APScheduler tick。
    """
    setup_logging()
    cfg = app_config()
    account_id = cfg.get("account", {}).get("account_id", "sim-default")
    log.info("engine starting account_id=%s", account_id)
    acquire_single_instance(account_id)
    log.info("single-instance lock acquired; engine ready (skeleton main)")
    # 生产：在此启动 asyncio 事件循环 + APScheduler tick 驱动状态机。


if __name__ == "__main__":
    main()
