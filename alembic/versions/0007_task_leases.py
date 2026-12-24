"""task_leases table: authoritative per-task worker leases with fencing tokens

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-24
"""
import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    tables = sa.inspect(bind).get_table_names()
    if "task_leases" not in tables:
        op.create_table(
            "task_leases",
            sa.Column("task_id", sa.String(),
                      sa.ForeignKey("tasks.id"), primary_key=True),
            sa.Column("programme_id", sa.String(), nullable=True),
            sa.Column("owner", sa.String(), nullable=False),
            sa.Column("attempt_id", sa.String(), nullable=False),
            sa.Column("fencing_token", sa.Integer(), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_task_leases_programme_id", "task_leases",
                        ["programme_id"])


def downgrade() -> None:
    op.drop_index("ix_task_leases_programme_id", table_name="task_leases")
    op.drop_table("task_leases")
