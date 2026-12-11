"""Add account-scoped idempotent reconciliation results.

Revision ID: b7d3e5f9a1c4
Revises: a6c9e2f4b7d1
"""

import sqlalchemy as sa
from alembic import op

revision = "b7d3e5f9a1c4"
down_revision = "a6c9e2f4b7d1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("decision_records", sa.Column("trade_intent", sa.JSON(), nullable=True))
    with op.batch_alter_table("recon_results") as batch_op:
        batch_op.add_column(
            sa.Column(
                "account_id",
                sa.String(length=64),
                nullable=False,
                server_default="sim-default",
            )
        )
        batch_op.create_index(op.f("ix_recon_results_account_id"), ["account_id"], unique=False)
    op.execute(
        "DELETE FROM recon_results WHERE id NOT IN ("
        "SELECT MAX(id) FROM recon_results GROUP BY account_id, trade_date)"
    )
    with op.batch_alter_table("recon_results") as batch_op:
        batch_op.create_unique_constraint("uq_recon_account_date", ["account_id", "trade_date"])


def downgrade() -> None:
    with op.batch_alter_table("recon_results") as batch_op:
        batch_op.drop_constraint("uq_recon_account_date", type_="unique")
        batch_op.drop_index(op.f("ix_recon_results_account_id"))
        batch_op.drop_column("account_id")
    op.drop_column("decision_records", "trade_intent")
