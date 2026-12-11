# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""新增自选股表 watchlist_items。

Revision ID: b1f4c7a9d2e3
Revises: d60bc40c991c
"""
import sqlalchemy as sa
from alembic import op

revision = 'b1f4c7a9d2e3'
down_revision = 'd60bc40c991c'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'watchlist_items',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('account_id', sa.String(length=64), nullable=False),
        sa.Column('symbol', sa.String(length=16), nullable=False),
        sa.Column('name', sa.String(length=64), nullable=True),
        sa.Column('note', sa.String(length=256), nullable=True),
        sa.Column('sort_order', sa.Integer(), nullable=False),
        sa.Column(
            'created_at',
            sa.DateTime(),
            server_default=sa.text('(CURRENT_TIMESTAMP)'),
            nullable=False,
        ),
        sa.Column(
            'updated_at',
            sa.DateTime(),
            server_default=sa.text('(CURRENT_TIMESTAMP)'),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint('id'),
        # 同一账户同一标的只存一条，重复添加走幂等更新
        sa.UniqueConstraint('account_id', 'symbol', name='uq_watchlist_symbol'),
    )
    op.create_index(
        op.f('ix_watchlist_items_account_id'),
        'watchlist_items',
        ['account_id'],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f('ix_watchlist_items_account_id'), table_name='watchlist_items')
    op.drop_table('watchlist_items')
