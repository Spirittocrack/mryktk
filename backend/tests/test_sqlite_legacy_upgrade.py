# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""无 Alembic 记录的旧 SQLite 数据库兼容升级。"""

from sqlalchemy import create_engine, inspect

from engine.dao import session as dao_session
from engine.dao.models import Base


def test_create_all_upgrades_legacy_sqlite_without_losing_rows(tmp_path, monkeypatch):
    db_path = tmp_path / "legacy.db"
    legacy_engine = create_engine(f"sqlite+pysqlite:///{db_path}")
    tables = [
        table
        for table in Base.metadata.sorted_tables
        if table.name not in {"engine_runtime_state", "order_sequences"}
    ]
    Base.metadata.create_all(legacy_engine, tables=tables)
    with legacy_engine.begin() as connection:
        connection.exec_driver_sql("ALTER TABLE accounts RENAME TO accounts_current")
        connection.exec_driver_sql(
            "CREATE TABLE accounts AS SELECT id, account_id, mode, initial_cash, available_cash, "
            "frozen_cash, realized_pnl, deposit_total, created_at, updated_at FROM accounts_current"
        )
        connection.exec_driver_sql("DROP TABLE accounts_current")
        connection.exec_driver_sql(
            "ALTER TABLE decision_records RENAME TO decision_records_current"
        )
        connection.exec_driver_sql(
            "CREATE TABLE decision_records AS SELECT id, trace_id, symbol, signal, basis, "
            "data_version, ai_output, strategy_version, created_at, updated_at FROM decision_records_current"
        )
        connection.exec_driver_sql("DROP TABLE decision_records_current")
        connection.exec_driver_sql("ALTER TABLE risk_records RENAME TO risk_records_current")
        connection.exec_driver_sql(
            "CREATE TABLE risk_records AS SELECT id, trace_id, checks, result, reject_reason, "
            "asset_snapshot, created_at, updated_at FROM risk_records_current"
        )
        connection.exec_driver_sql("DROP TABLE risk_records_current")
        connection.exec_driver_sql("ALTER TABLE securities RENAME TO securities_current")
        connection.exec_driver_sql(
            "CREATE TABLE securities AS SELECT symbol, board, status, price_tick, lot_size, "
            "industry, created_at, updated_at FROM securities_current"
        )
        connection.exec_driver_sql("DROP TABLE securities_current")
        connection.exec_driver_sql("ALTER TABLE order_records RENAME TO order_records_current")
        connection.exec_driver_sql(
            "CREATE TABLE order_records AS SELECT id, account_id, client_order_id, "
            "broker_order_id, trace_id, symbol, side, price, qty, filled_qty, status, "
            "created_at, updated_at FROM order_records_current"
        )
        connection.exec_driver_sql("DROP TABLE order_records_current")
        connection.exec_driver_sql("ALTER TABLE backtest_runs RENAME TO backtest_runs_current")
        connection.exec_driver_sql(
            "CREATE TABLE backtest_runs AS SELECT id, strategy_version, ai_mode, metrics, "
            "created_at, updated_at FROM backtest_runs_current"
        )
        connection.exec_driver_sql("DROP TABLE backtest_runs_current")
        connection.exec_driver_sql("ALTER TABLE recon_results RENAME TO recon_results_current")
        connection.exec_driver_sql(
            "CREATE TABLE recon_results AS SELECT id, trade_date, diffs, "
            "unexplained_diff_count, created_at, updated_at FROM recon_results_current"
        )
        connection.exec_driver_sql("DROP TABLE recon_results_current")
        connection.exec_driver_sql(
            "INSERT INTO accounts "
            "(account_id, mode, initial_cash, available_cash, frozen_cash, realized_pnl, deposit_total) "
            "VALUES ('legacy', 'SIM', 100000, 90000, 10000, 0, 0)"
        )
        connection.exec_driver_sql(
            "INSERT INTO order_records "
            "(account_id, client_order_id, broker_order_id, trace_id, symbol, side, price, qty, "
            "filled_qty, status) VALUES "
            "('legacy', 'CO-legacy-1', 'BO-legacy-1', 'trace-legacy', '600000.SH', 'BUY', "
            "10, 1000, 200, 'PARTIALLY_FILLED')"
        )
        connection.exec_driver_sql(
            "INSERT INTO order_records "
            "(account_id, client_order_id, broker_order_id, trace_id, symbol, side, price, qty, "
            "filled_qty, status) VALUES "
            "('legacy', 'CO-legacy-full', 'BO-legacy-full', 'trace-full', '600000.SH', 'BUY', "
            "10, 1000, 1000, 'CREATED')"
        )
        connection.exec_driver_sql(
            "INSERT INTO order_records "
            "(account_id, client_order_id, broker_order_id, trace_id, symbol, side, price, qty, "
            "filled_qty, status) VALUES "
            "('legacy', 'CO-legacy-acked', 'BO-legacy-acked', 'trace-acked', '600000.SH', 'BUY', "
            "10, 1000, 0, 'CREATED')"
        )
    legacy_engine.dispose()

    monkeypatch.setenv("DATABASE_URL", f"sqlite+pysqlite:///{db_path}")
    dao_session._engine = None
    dao_session._SessionLocal = None
    dao_session.create_all()

    upgraded = dao_session.get_engine()
    inspector = inspect(upgraded)
    assert {"engine_runtime_state", "order_sequences"} <= set(inspector.get_table_names())
    security_columns = {c["name"] for c in inspector.get_columns("securities")}
    account_columns = {c["name"] for c in inspector.get_columns("accounts")}
    decision_columns = {c["name"] for c in inspector.get_columns("decision_records")}
    risk_columns = {c["name"] for c in inspector.get_columns("risk_records")}
    backtest_columns = {c["name"] for c in inspector.get_columns("backtest_runs")}
    recon_columns = {c["name"] for c in inspector.get_columns("recon_results")}
    assert {"display_name", "trading_cycle"} <= account_columns
    assert {
        "name",
        "security_type",
        "trading_cycle",
        "quantity_unit",
        "daily_limit_ratio",
    } <= security_columns
    assert {"account_id", "trade_intent"} <= decision_columns
    assert "account_id" in risk_columns
    assert "reserved_cash" in {c["name"] for c in inspector.get_columns("order_records")}
    assert {"account_id", "initial_equity", "final_equity", "equity_curve"} <= backtest_columns
    assert "account_id" in recon_columns
    assert any(
        index["name"] == "uq_recon_account_date" and index["unique"]
        for index in inspector.get_indexes("recon_results")
    )
    with upgraded.connect() as connection:
        assert (
            connection.exec_driver_sql(
                "SELECT available_cash FROM accounts WHERE account_id = 'legacy'"
            ).scalar_one()
            == 90000
        )
        assert (
            connection.exec_driver_sql(
                "SELECT reserved_cash FROM order_records WHERE client_order_id = 'CO-legacy-1'"
            ).scalar_one()
            == 8000
        )
        statuses = dict(
            connection.exec_driver_sql(
                "SELECT client_order_id, status FROM order_records "
                "WHERE client_order_id IN ('CO-legacy-1', 'CO-legacy-full', 'CO-legacy-acked')"
            ).all()
        )
        assert statuses == {
            "CO-legacy-1": "PARTIALLY_FILLED",
            "CO-legacy-full": "FILLED",
            "CO-legacy-acked": "ACKED",
        }
