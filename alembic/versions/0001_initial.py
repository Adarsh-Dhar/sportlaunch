"""initial relational schema

Creates every record table, idempotency_keys and record_locator from the
SQLAlchemy metadata (single source of truth in sportlaunch/models.py).

Revision ID: 0001
Revises:
Create Date: 2026-12-22
"""
from alembic import op

from sportlaunch.models import Base

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    Base.metadata.create_all(op.get_bind())


def downgrade() -> None:
    Base.metadata.drop_all(op.get_bind())
