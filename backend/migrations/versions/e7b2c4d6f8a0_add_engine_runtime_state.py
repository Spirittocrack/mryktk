# free signals: https://194-242-56-10.sslip.io/m/gh
"""Persist engine runtime state across service restarts.

Revision ID: e7b2c4d6f8a0
Revises: c2e5f8a9b4d1
"""

import sqlalchemy as sa
from alembic import op

revision = "e7b2c4d6f8a0"
down_revision = "c2e5f8a9b4d1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "backtest_runs",
        sa.Column(
            "initial_equity", sa.Numeric(precision=20, scale=4), nullable=False, server_default="0"
        ),
    )
    op.add_column(
        "backtest_runs",
        sa.Column(
            "final_equity", sa.Numeric(precision=20, scale=4), nullable=False, server_default="0"
        ),
    )
    op.add_column(
        "backtest_runs",
        sa.Column("equity_curve", sa.JSON(), nullable=False, server_default="[]"),
    )
    op.add_column(
        "order_records",
        sa.Column(
            "reserved_cash", sa.Numeric(precision=20, scale=4), nullable=False, server_default="0"
        ),
    )
    op.execute(
        "UPDATE order_records SET reserved_cash = price * (qty - filled_qty) "
        "WHERE side = 'BUY' AND status NOT IN ('FILLED', 'CANCELLED', 'REJECTED', 'EXPIRED')"
    )
    op.create_table(
        "order_sequences",
        sa.Column("account_id", sa.String(length=64), nullable=False),
        sa.Column("next_value", sa.Integer(), nullable=False, server_default="1"),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("account_id"),
    )
    op.create_table(
        "engine_runtime_state",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("account_id", sa.String(length=64), nullable=False),
        sa.Column("new_orders_allowed", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("last_settled_date", sa.Date(), nullable=True),
        sa.Column("last_decision_at", sa.DateTime(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_engine_runtime_state_account_id"),
        "engine_runtime_state",
        ["account_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_engine_runtime_state_account_id"),
        table_name="engine_runtime_state",
    )
    op.drop_table("engine_runtime_state")
    op.drop_table("order_sequences")
    op.drop_column("order_records", "reserved_cash")
    op.drop_column("backtest_runs", "equity_curve")
    op.drop_column("backtest_runs", "final_equity")
    op.drop_column("backtest_runs", "initial_equity")
