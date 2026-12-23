"""tenancy + auth: tenants, users, programmes.tenant_id

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-22

Idempotent: fresh databases already have these tables/columns from 0001's
metadata.create_all, while databases upgraded only through 0003 still need
them created here.
"""
import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def _tables(bind):
    return set(sa.inspect(bind).get_table_names())


def _columns(bind, table):
    return {c["name"] for c in sa.inspect(bind).get_columns(table)}


def _indexes(bind, table):
    return {i["name"] for i in sa.inspect(bind).get_indexes(table)}


def upgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)

    if "tenants" not in tables:
        op.create_table(
            "tenants",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("name", sa.String(), nullable=False),
            sa.Column("created", sa.DateTime(timezone=True), nullable=False),
        )

    if "users" not in tables:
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

    user_indexes = _indexes(bind, "users")
    if "ix_users_email" not in user_indexes:
        op.create_index("ix_users_email", "users", ["email"], unique=True)
    if "ix_users_tenant_id" not in user_indexes:
        op.create_index("ix_users_tenant_id", "users", ["tenant_id"])

    prog_cols = _columns(bind, "programmes")
    if "tenant_id" not in prog_cols:
        with op.batch_alter_table("programmes") as batch:
            batch.add_column(sa.Column("tenant_id", sa.String(), nullable=True))
    if "ix_programmes_tenant_id" not in _indexes(bind, "programmes"):
        op.create_index("ix_programmes_tenant_id", "programmes", ["tenant_id"])


def downgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)

    if "ix_programmes_tenant_id" in _indexes(bind, "programmes"):
        op.drop_index("ix_programmes_tenant_id", table_name="programmes")
    if "tenant_id" in _columns(bind, "programmes"):
        with op.batch_alter_table("programmes") as batch:
            batch.drop_column("tenant_id")

    if "users" in tables:
        user_indexes = _indexes(bind, "users")
        if "ix_users_tenant_id" in user_indexes:
            op.drop_index("ix_users_tenant_id", table_name="users")
        if "ix_users_email" in user_indexes:
            op.drop_index("ix_users_email", table_name="users")
        op.drop_table("users")
    if "tenants" in tables:
        op.drop_table("tenants")
