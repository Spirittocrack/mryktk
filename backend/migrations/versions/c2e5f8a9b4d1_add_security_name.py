# free signals: https://194-242-56-10.sslip.io/m/gh
"""Add an optional display name to securities.

Revision ID: c2e5f8a9b4d1
Revises: b1f4c7a9d2e3
"""

import sqlalchemy as sa
from alembic import op

revision = "c2e5f8a9b4d1"
down_revision = "b1f4c7a9d2e3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("securities", sa.Column("name", sa.String(length=64), nullable=True))


def downgrade() -> None:
    op.drop_column("securities", "name")
