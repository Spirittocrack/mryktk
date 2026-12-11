# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""配置加载：YAML + 环境变量覆盖。凭证一律经环境变量读取，禁止硬编码。"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

# 后端根目录（backend/），conf/ 与本文件的相对定位
_BACKEND_ROOT = Path(__file__).resolve().parent.parent
_CONF_DIR = _BACKEND_ROOT / "conf"


def _load_yaml(name: str) -> dict[str, Any]:
    path = _CONF_DIR / name
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


@lru_cache(maxsize=1)
def app_config() -> dict[str, Any]:
    """主配置（conf/config.yaml）。"""
    return _load_yaml("config.yaml")


@lru_cache(maxsize=1)
def datasource_config() -> dict[str, Any]:
    return _load_yaml("datasources.yaml")


@lru_cache(maxsize=1)
def risk_params_config() -> dict[str, Any]:
    return _load_yaml("risk_params.yaml")


@lru_cache(maxsize=1)
def fee_schedule_config() -> dict[str, Any]:
    return _load_yaml("fee_schedule.yaml")


@lru_cache(maxsize=1)
def trading_calendar_config() -> dict[str, Any]:
    """交易日历配置（显式休市日/特殊开市日）。"""
    return _load_yaml("trading_calendar.yaml")


def database_url() -> str:
    """DB 连接串：仅从环境变量读取，禁止硬编码凭证。

    默认给出本地 sqlite 便于本地起服务；生产必须设置 DATABASE_URL。
    """
    configured = os.getenv("DATABASE_URL")
    if configured:
        return configured
    data_dir = _BACKEND_ROOT / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return f"sqlite+pysqlite:///{data_dir / 'astock_local.db'}"


def redis_url() -> str:
    return os.getenv("REDIS_URL", "redis://localhost:6379/0")


def llm_api_key() -> str | None:
    """LLM 供应商 API Key，仅经环境变量读取。"""
    return os.getenv("ANTHROPIC_API_KEY") or os.getenv("LLM_API_KEY")
