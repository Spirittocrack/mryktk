# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""数据库会话工厂。"""

from __future__ import annotations

from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import Session, sessionmaker

from engine.dao.models import Base
from pkg.config import database_url

_engine = None
_SessionLocal: sessionmaker[Session] | None = None


def get_engine():
    """惰性创建 SQLAlchemy engine（连接串仅来自环境变量）。"""
    global _engine
    if _engine is None:
        url = database_url()
        connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
        _engine = create_engine(url, future=True, connect_args=connect_args)
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    global _SessionLocal
    if _SessionLocal is None:
        _SessionLocal = sessionmaker(bind=get_engine(), expire_on_commit=False, future=True)
    return _SessionLocal


def create_all() -> None:
    """建表（本地/测试便捷用；生产走 Alembic 迁移）。"""
    engine = get_engine()
    Base.metadata.create_all(engine)
    # 老版本本地 SQLite 由 create_all 建表，没有 Alembic 版本记录；补齐新增可选列。
    if engine.dialect.name == "sqlite":
        inspector = inspect(engine)
        account_columns = {column["name"] for column in inspector.get_columns("accounts")}
        security_columns = {column["name"] for column in inspector.get_columns("securities")}
        decision_columns = {column["name"] for column in inspector.get_columns("decision_records")}
        risk_columns = {column["name"] for column in inspector.get_columns("risk_records")}
        order_columns = {column["name"] for column in inspector.get_columns("order_records")}
        backtest_columns = {column["name"] for column in inspector.get_columns("backtest_runs")}
        recon_columns = {column["name"] for column in inspector.get_columns("recon_results")}
        with engine.begin() as connection:
            if "display_name" not in account_columns:
                connection.exec_driver_sql(
                    "ALTER TABLE accounts ADD COLUMN display_name VARCHAR(64) DEFAULT '' NOT NULL"
                )
            if "trading_cycle" not in account_columns:
                connection.exec_driver_sql(
                    "ALTER TABLE accounts ADD COLUMN trading_cycle VARCHAR(4) DEFAULT 'T1' NOT NULL"
                )
            if "name" not in security_columns:
                connection.exec_driver_sql("ALTER TABLE securities ADD COLUMN name VARCHAR(64)")
            if "security_type" not in security_columns:
                connection.exec_driver_sql(
                    "ALTER TABLE securities ADD COLUMN security_type VARCHAR(32) DEFAULT 'STOCK' NOT NULL"
                )
            if "trading_cycle" not in security_columns:
                connection.exec_driver_sql(
                    "ALTER TABLE securities ADD COLUMN trading_cycle VARCHAR(4) DEFAULT 'T1' NOT NULL"
                )
            if "quantity_unit" not in security_columns:
                connection.exec_driver_sql(
                    "ALTER TABLE securities ADD COLUMN quantity_unit VARCHAR(8) DEFAULT '股' NOT NULL"
                )
            if "daily_limit_ratio" not in security_columns:
                connection.exec_driver_sql(
                    "ALTER TABLE securities ADD COLUMN daily_limit_ratio NUMERIC(8, 4)"
                )
            if "account_id" not in decision_columns:
                connection.exec_driver_sql(
                    "ALTER TABLE decision_records ADD COLUMN account_id VARCHAR(64) DEFAULT 'sim-default' NOT NULL"
                )
                connection.exec_driver_sql(
                    "CREATE INDEX ix_decision_records_account_id ON decision_records (account_id)"
                )
            if "trade_intent" not in decision_columns:
                connection.exec_driver_sql(
                    "ALTER TABLE decision_records ADD COLUMN trade_intent JSON"
                )
            if "account_id" not in risk_columns:
                connection.exec_driver_sql(
                    "ALTER TABLE risk_records ADD COLUMN account_id VARCHAR(64) DEFAULT 'sim-default' NOT NULL"
                )
                connection.exec_driver_sql(
                    "CREATE INDEX ix_risk_records_account_id ON risk_records (account_id)"
                )
            if "account_id" not in backtest_columns:
                connection.exec_driver_sql(
                    "ALTER TABLE backtest_runs ADD COLUMN account_id VARCHAR(64) DEFAULT 'sim-default' NOT NULL"
                )
                connection.exec_driver_sql(
                    "CREATE INDEX ix_backtest_runs_account_id ON backtest_runs (account_id)"
                )
            if "reserved_cash" not in order_columns:
                connection.exec_driver_sql(
                    "ALTER TABLE order_records ADD COLUMN reserved_cash NUMERIC(20, 4) DEFAULT 0 NOT NULL"
                )
                connection.exec_driver_sql(
                    "UPDATE order_records SET reserved_cash = price * (qty - filled_qty) "
                    "WHERE side = 'BUY' "
                    "AND status NOT IN ('FILLED', 'CANCELLED', 'REJECTED', 'EXPIRED')"
                )
            if "initial_equity" not in backtest_columns:
                connection.exec_driver_sql(
                    "ALTER TABLE backtest_runs ADD COLUMN initial_equity NUMERIC(20, 4) DEFAULT 0 NOT NULL"
                )
            if "final_equity" not in backtest_columns:
                connection.exec_driver_sql(
                    "ALTER TABLE backtest_runs ADD COLUMN final_equity NUMERIC(20, 4) DEFAULT 0 NOT NULL"
                )
            if "equity_curve" not in backtest_columns:
                connection.exec_driver_sql(
                    "ALTER TABLE backtest_runs ADD COLUMN equity_curve JSON DEFAULT '[]' NOT NULL"
                )
            if "account_id" not in recon_columns:
                connection.exec_driver_sql(
                    "ALTER TABLE recon_results ADD COLUMN account_id VARCHAR(64) "
                    "DEFAULT 'sim-default' NOT NULL"
                )
                connection.exec_driver_sql(
                    "CREATE INDEX ix_recon_results_account_id ON recon_results (account_id)"
                )
            connection.exec_driver_sql(
                "DELETE FROM recon_results WHERE id NOT IN ("
                "SELECT MAX(id) FROM recon_results GROUP BY account_id, trade_date)"
            )
            connection.exec_driver_sql(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_recon_account_date "
                "ON recon_results (account_id, trade_date)"
            )
            # 修正旧版本已产生成交但状态仍停留在 CREATED/ACKED 的存量记录。
            connection.exec_driver_sql(
                "UPDATE order_records SET status = 'FILLED' "
                "WHERE qty > 0 AND filled_qty >= qty "
                "AND status IN ('CREATED', 'SUBMITTED', 'ACKED', 'PARTIALLY_FILLED')"
            )
            connection.exec_driver_sql(
                "UPDATE order_records SET status = 'PARTIALLY_FILLED' "
                "WHERE filled_qty > 0 AND filled_qty < qty "
                "AND status IN ('CREATED', 'SUBMITTED', 'ACKED')"
            )
            connection.exec_driver_sql(
                "UPDATE order_records SET status = 'ACKED' "
                "WHERE filled_qty = 0 AND status = 'CREATED' AND broker_order_id IS NOT NULL"
            )
