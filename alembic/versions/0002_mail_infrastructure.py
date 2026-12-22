"""communications infrastructure: mailboxes, campaigns, outbox, inbox

Creates the mail-domain tables added to sportlaunch/models.py. Idempotent:
skips tables that already exist (fresh databases get them from 0001's
metadata.create_all).

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-22
"""
import sqlalchemy as sa
from alembic import op

from sportlaunch.models import (AgentMailboxRoute, EmailCampaign, EmailEvent,
                                EmailInboxMessage, EmailOutbox, EmailRecipient,
                                EmailSuppression, MailAccount, MailSyncState)

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

_TABLES = [MailAccount, AgentMailboxRoute, EmailCampaign, EmailRecipient,
           EmailOutbox, EmailInboxMessage, EmailEvent, EmailSuppression,
           MailSyncState]


def upgrade() -> None:
    bind = op.get_bind()
    existing = set(sa.inspect(bind).get_table_names())
    for model in _TABLES:
        if model.__tablename__ not in existing:
            model.__table__.create(bind)


def downgrade() -> None:
    bind = op.get_bind()
    for model in reversed(_TABLES):
        model.__table__.drop(bind, checkfirst=True)
