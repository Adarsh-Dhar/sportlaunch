"""users.capabilities for granular permissions (e.g. safeguarding officer)

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-24
"""
import sqlalchemy as sa
from alembic import op

from sportlaunch.models import JSONType

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    cols = {c["name"] for c in sa.inspect(bind).get_columns("users")}
    if "capabilities" not in cols:
        op.add_column("users", sa.Column("capabilities", JSONType, nullable=True))


def downgrade() -> None:
    op.drop_column("users", "capabilities")
