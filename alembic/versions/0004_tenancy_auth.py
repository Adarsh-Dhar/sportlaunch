"""tenancy + auth: tenants, users, programmes.tenant_id

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-22
"""
import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tenants",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("created", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "users",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("email", sa.String(), nullable=False),
        sa.Column("password_hash", sa.String(), nullable=False),
        sa.Column("display_name", sa.String(), nullable=False, server_default=""),
        sa.Column("tenant_id", sa.String(),
                  sa.ForeignKey("tenants.id"), nullable=True),
        sa.Column("role", sa.String(), nullable=False, server_default="member"),
        sa.Column("created", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)
    op.create_index("ix_users_tenant_id", "users", ["tenant_id"])
    with op.batch_alter_table("programmes") as batch:
        batch.add_column(sa.Column("tenant_id", sa.String(), nullable=True))
        batch.create_index("ix_programmes_tenant_id", ["tenant_id"])


def downgrade() -> None:
    with op.batch_alter_table("programmes") as batch:
        batch.drop_index("ix_programmes_tenant_id")
        batch.drop_column("tenant_id")
    op.drop_index("ix_users_tenant_id", table_name="users")
    op.drop_index("ix_users_email", table_name="users")
    op.drop_table("users")
    op.drop_table("tenants")
