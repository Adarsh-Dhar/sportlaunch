"""mail_accounts: per-account recipient allowlist + Gmail watch fields

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-22
"""
import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    cols = {c["name"] for c in sa.inspect(bind).get_columns("mail_accounts")}
    if "recipient_allowlist" not in cols:
        op.add_column("mail_accounts",
                      sa.Column("recipient_allowlist", sa.JSON(), nullable=False,
                                server_default="[]"))
    if "watch_topic" not in cols:
        op.add_column("mail_accounts", sa.Column("watch_topic", sa.String(),
                                                 nullable=True))
    if "watch_expiration" not in cols:
        op.add_column("mail_accounts",
                      sa.Column("watch_expiration", sa.DateTime(timezone=True),
                                nullable=True))


def downgrade() -> None:
    op.drop_column("mail_accounts", "watch_expiration")
    op.drop_column("mail_accounts", "watch_topic")
    op.drop_column("mail_accounts", "recipient_allowlist")
