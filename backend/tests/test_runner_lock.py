"""引擎单实例锁恢复测试。"""

import os
from pathlib import Path

import pytest

from common.errors import SingleInstanceError
from engine.runner import FileLock


def test_stale_lock_file_does_not_block_restart(tmp_path):
    lock = FileLock("restart")
    lock._path = tmp_path / "engine.lock"
    lock._path.write_text("99999999")

    lock.acquire()

    assert lock._path.read_text() == str(os.getpid())
    lock.release()


def test_live_lock_still_blocks_second_instance(tmp_path):
    first = FileLock("first")
    first._path = Path(tmp_path) / "engine.lock"
    second = FileLock("second")
    second._path = first._path
    first.acquire()
    try:
        with pytest.raises(SingleInstanceError):
            second.acquire()
    finally:
        first.release()
