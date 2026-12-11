# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Normalize legacy order status from execution facts.

Revision ID: f4a8d1c7e2b9
Revises: e7b2c4d6f8a0
"""

from alembic import op

revision = "f4a8d1c7e2b9"
down_revision = "e7b2c4d6f8a0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "UPDATE order_records SET status = 'FILLED' "
        "WHERE qty > 0 AND filled_qty >= qty "
        "AND status IN ('CREATED', 'SUBMITTED', 'ACKED', 'PARTIALLY_FILLED')"
    )
    op.execute(
        "UPDATE order_records SET status = 'PARTIALLY_FILLED' "
        "WHERE filled_qty > 0 AND filled_qty < qty "
        "AND status IN ('CREATED', 'SUBMITTED', 'ACKED')"
    )
    op.execute(
        "UPDATE order_records SET status = 'ACKED' "
        "WHERE filled_qty = 0 AND status = 'CREATED' AND broker_order_id IS NOT NULL"
    )


def downgrade() -> None:
    # 数据修正不可逆；回退版本不恢复已知错误状态。
    pass
