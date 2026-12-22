"""users.mfa_secret for TOTP enrolment

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-22
"""
import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    cols = {c["name"] for c in sa.inspect(bind).get_columns("users")}
    if "mfa_secret" not in cols:
        op.add_column("users", sa.Column("mfa_secret", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "mfa_secret")
