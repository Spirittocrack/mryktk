# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Add isolated T+0/T+1 accounts and security trading metadata.

Revision ID: a6c9e2f4b7d1
Revises: f4a8d1c7e2b9
"""

import sqlalchemy as sa
from alembic import op

revision = "a6c9e2f4b7d1"
down_revision = "f4a8d1c7e2b9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("accounts", sa.Column("display_name", sa.String(length=64), nullable=False, server_default=""))
    op.add_column("accounts", sa.Column("trading_cycle", sa.String(length=4), nullable=False, server_default="T1"))
    op.add_column("securities", sa.Column("security_type", sa.String(length=32), nullable=False, server_default="STOCK"))
    op.add_column("securities", sa.Column("trading_cycle", sa.String(length=4), nullable=False, server_default="T1"))
    op.add_column("securities", sa.Column("quantity_unit", sa.String(length=8), nullable=False, server_default="股"))
    op.add_column("securities", sa.Column("daily_limit_ratio", sa.Numeric(precision=8, scale=4), nullable=True))
    op.add_column("decision_records", sa.Column("account_id", sa.String(length=64), nullable=False, server_default="sim-default"))
    op.create_index(op.f("ix_decision_records_account_id"), "decision_records", ["account_id"], unique=False)
    op.add_column("risk_records", sa.Column("account_id", sa.String(length=64), nullable=False, server_default="sim-default"))
    op.create_index(op.f("ix_risk_records_account_id"), "risk_records", ["account_id"], unique=False)
    op.add_column("backtest_runs", sa.Column("account_id", sa.String(length=64), nullable=False, server_default="sim-default"))
    op.create_index(op.f("ix_backtest_runs_account_id"), "backtest_runs", ["account_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_backtest_runs_account_id"), table_name="backtest_runs")
    op.drop_column("backtest_runs", "account_id")
    op.drop_index(op.f("ix_risk_records_account_id"), table_name="risk_records")
    op.drop_column("risk_records", "account_id")
    op.drop_index(op.f("ix_decision_records_account_id"), table_name="decision_records")
    op.drop_column("decision_records", "account_id")
    op.drop_column("securities", "daily_limit_ratio")
    op.drop_column("securities", "quantity_unit")
    op.drop_column("securities", "trading_cycle")
    op.drop_column("securities", "security_type")
    op.drop_column("accounts", "trading_cycle")
    op.drop_column("accounts", "display_name")
