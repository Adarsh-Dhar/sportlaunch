"""outbox worker lease columns + leases table for programme scheduling

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-23
"""
import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    cols = {c["name"] for c in sa.inspect(bind).get_columns("email_outbox")}
    for col, typ in (("claimed_by", sa.String()),
                     ("lease_until", sa.DateTime(timezone=True)),
                     ("last_heartbeat", sa.DateTime(timezone=True))):
        if col not in cols:
            op.add_column("email_outbox", sa.Column(col, typ, nullable=True))
    tables = sa.inspect(bind).get_table_names()
    if "leases" not in tables:
        op.create_table(
            "leases",
            sa.Column("name", sa.String(), primary_key=True),
            sa.Column("owner", sa.String(), nullable=False),
            sa.Column("lease_until", sa.DateTime(timezone=True), nullable=False),
            sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created", sa.DateTime(timezone=True), nullable=False),
        )


def downgrade() -> None:
    op.drop_table("leases")
    for col in ("claimed_by", "lease_until", "last_heartbeat"):
        op.drop_column("email_outbox", col)
