"""Relational schema for SportLaunch.

One PostgreSQL database holds every programme. Each domain area is a real
table with a foreign key to ``programmes``; flexible agent-written payloads
live in the ``data`` JSONB column. ``record_locator`` maps every record id to
its table so the generic Store API can resolve ids without scanning tables.
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

JSONType = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


class Base(DeclarativeBase):
    pass


def _record_model(name, table, kind, extras=()):
    """Build a record table: id/kind/programme_id/data/created + optional
    real columns (used by programmes for goal/budget/mode/status)."""
    attrs = {
        "__tablename__": table,
        "id": mapped_column(sa.String, primary_key=True),
        "kind": mapped_column(sa.String, nullable=False),
        "programme_id": mapped_column(sa.String, sa.ForeignKey("programmes.id"),
                                      nullable=True, index=True),
        "data": mapped_column(JSONType, nullable=False, default=dict),
        "created": mapped_column(sa.String, nullable=False),
        "__table_args__": (sa.Index(f"ix_{table}_kind_created", "kind", "created"),),
    }
    for col, typ in extras:
        attrs[col] = mapped_column(typ, nullable=True)
    return type(name, (Base,), attrs)


# (class name, table, primary kind, extra real columns)
_SPECS = [
    ("Programme", "programmes", "programme",
     [("goal", sa.Text), ("budget", sa.Float), ("mode", sa.String),
      ("status", sa.String), ("tenant_id", sa.String)]),
    ("Task", "tasks", "task", []),
    ("Approval", "approvals", "approval", []),
    ("Question", "questions", "question", []),
    ("Organisation", "organisations", "organisation", []),
    ("Contact", "contacts", "contact", []),
    ("Tournament", "tournaments", "tournament", []),
    ("Team", "teams", "team", []),
    ("Match", "matches", "match", []),
    ("Participant", "participants", "participant", []),
    ("GuardianConsent", "guardian_consents", "guardian_consent", []),
    ("Venue", "venues", "venue", []),
    ("Booking", "bookings", "booking", []),
    ("Staff", "staff", "staff", []),
    ("StaffCredential", "staff_credentials", "staff_credential", []),
    ("ShiftAssignment", "shift_assignments", "assignment", []),
    ("SponsorProspect", "sponsor_prospects", "sponsor", []),
    ("OutreachCampaign", "outreach_campaigns", "outreach_campaign", []),
    ("Interaction", "interactions", "interaction", []),
    ("MedicalBooking", "medical_bookings", "medical_booking", []),
    ("MedicalCredential", "medical_credentials", "medical_credential", []),
    ("SafetyAssessment", "safety_assessments", "risk_assessment", []),
    ("SafetyCheck", "safety_checks", "signoff", []),
    ("WeatherCheck", "weather_checks", "weather_check", []),
    ("EmergencyContact", "emergency_contacts", "emergency_contacts", []),
    ("Incident", "incidents", "incident", []),
    ("RunSheet", "run_sheets", "run_sheet", []),
    ("BudgetLine", "budget_lines", "budget", []),
    ("FinancialObligation", "financial_obligations", "obligation", []),
    ("Commitment", "commitments", "commitment", []),
    ("PurchaseOrder", "purchase_orders", "order", []),
    ("Invoice", "invoices", "invoice", []),
    ("ImpactReport", "impact_reports", "report", []),
    ("AuditEvent", "audit_events", "audit", []),
    ("Event", "events", "event", []),
    ("Notification", "notifications", "notification", []),
    ("SystemRecord", "records", "record", []),
]

MODELS = {}
for _name, _table, _kind, _extras in _SPECS:
    MODELS[_table] = _record_model(_name, _table, _kind, _extras)
    globals()[_name] = MODELS[_table]


# ---------------------------------------------------------------------------
# Tenancy + authentication: tenants are clubs/workspaces; users sign in with a
# password and only see programmes (and therefore mailboxes, campaigns and
# inbox traffic) belonging to their tenant. tenant_id NULL = platform admin.
# ---------------------------------------------------------------------------


class Tenant(Base):
    """A club/workspace — the top-level isolation boundary."""
    __tablename__ = "tenants"
    id = mapped_column(sa.String, primary_key=True)
    name = mapped_column(sa.String, nullable=False)
    created = mapped_column(sa.DateTime(timezone=True), nullable=False)


class User(Base):
    __tablename__ = "users"
    id = mapped_column(sa.String, primary_key=True)
    email = mapped_column(sa.String, nullable=False, unique=True, index=True)
    password_hash = mapped_column(sa.String, nullable=False)
    display_name = mapped_column(sa.String, nullable=False, default="")
    tenant_id = mapped_column(sa.String, sa.ForeignKey("tenants.id"),
                              nullable=True, index=True)   # NULL = platform admin
    role = mapped_column(sa.String, nullable=False, default="member")  # admin / member
    mfa_secret = mapped_column(sa.String, nullable=True)   # base32 TOTP seed; NULL = not enrolled
    capabilities = mapped_column(JSONType, nullable=True)  # e.g. ["safeguarding"]; NULL/[] = none
    created = mapped_column(sa.DateTime(timezone=True), nullable=False)
    last_login_at = mapped_column(sa.DateTime(timezone=True), nullable=True)


# ---------------------------------------------------------------------------
# Communications infrastructure: real relational tables (not JSONB record
# payloads) for mailboxes, campaigns, the transactional outbox, inbound
# ingestion, delivery events, suppressions and per-account sync cursors.
# ---------------------------------------------------------------------------


class MailAccount(Base):
    """One connected sender mailbox (Gmail initially)."""
    __tablename__ = "mail_accounts"
    id = mapped_column(sa.String, primary_key=True)
    provider = mapped_column(sa.String, nullable=False, default="gmail")
    email = mapped_column(sa.String, nullable=False, unique=True, index=True)
    display_name = mapped_column(sa.String, nullable=False, default="")
    status = mapped_column(sa.String, nullable=False, default="connected",
                           index=True)  # connected / expired / revoked / error
    programme_id = mapped_column(sa.String, sa.ForeignKey("programmes.id"),
                                 nullable=True, index=True)
    credential_path = mapped_column(sa.String, nullable=True)
    granted_scopes = mapped_column(JSONType, nullable=False, default=list)
    daily_limit = mapped_column(sa.Integer, nullable=False, default=200)
    # Optional per-account recipient allowlist: exact addresses or @domains.
    # Empty = unrestricted (campaign approval remains the real gate).
    recipient_allowlist = mapped_column(JSONType, nullable=False, default=list)
    watch_topic = mapped_column(sa.String, nullable=True)
    watch_expiration = mapped_column(sa.DateTime(timezone=True), nullable=True)
    connected_at = mapped_column(sa.DateTime(timezone=True), nullable=True)
    last_sync_at = mapped_column(sa.DateTime(timezone=True), nullable=True)
    created = mapped_column(sa.DateTime(timezone=True), nullable=False)


class AgentMailboxRoute(Base):
    """Which mailbox an agent (or the programme default, agent='default')
    sends from. programme_id NULL = global route."""
    __tablename__ = "agent_mailbox_routes"
    id = mapped_column(sa.String, primary_key=True)
    programme_id = mapped_column(sa.String, sa.ForeignKey("programmes.id"),
                                 nullable=True, index=True)
    agent = mapped_column(sa.String, nullable=False)
    mail_account_id = mapped_column(sa.String, sa.ForeignKey("mail_accounts.id"),
                                    nullable=False)
    created = mapped_column(sa.DateTime(timezone=True), nullable=False)
    __table_args__ = (sa.Index("ix_mail_routes_scope_agent", "programme_id", "agent"),)


class EmailCampaign(Base):
    """A human-approved outbound campaign: exact recipients, template and
    content version, plus the sender mailbox it is bound to."""
    __tablename__ = "email_campaigns"
    id = mapped_column(sa.String, primary_key=True)   # campaign digest
    programme_id = mapped_column(sa.String, sa.ForeignKey("programmes.id"),
                                 nullable=True, index=True)
    task_id = mapped_column(sa.String, nullable=True)
    agent = mapped_column(sa.String, nullable=True)
    tool = mapped_column(sa.String, nullable=True)
    subject = mapped_column(sa.Text, nullable=True)
    body_digest = mapped_column(sa.String, nullable=True)
    content_digest = mapped_column(sa.String, nullable=True)
    recipients = mapped_column(JSONType, nullable=False, default=list)
    mail_account_id = mapped_column(sa.String, sa.ForeignKey("mail_accounts.id"),
                                    nullable=True)
    sender_email = mapped_column(sa.String, nullable=True)
    status = mapped_column(sa.String, nullable=False, default="approved")
    max_messages = mapped_column(sa.Integer, nullable=False, default=25)
    expires_at = mapped_column(sa.DateTime(timezone=True), nullable=True)
    approved_by = mapped_column(sa.String, nullable=True)
    approved_at = mapped_column(sa.DateTime(timezone=True), nullable=True)
    created = mapped_column(sa.DateTime(timezone=True), nullable=False)


class EmailRecipient(Base):
    __tablename__ = "email_recipients"
    id = mapped_column(sa.String, primary_key=True)
    campaign_id = mapped_column(sa.String, sa.ForeignKey("email_campaigns.id"),
                                nullable=False, index=True)
    outbox_id = mapped_column(sa.String, nullable=True, index=True)
    contact_id = mapped_column(sa.String, nullable=True)
    address = mapped_column(sa.String, nullable=False)
    kind = mapped_column(sa.String, nullable=False, default="to")
    created = mapped_column(sa.DateTime(timezone=True), nullable=False)
    __table_args__ = (sa.Index("ix_email_recipients_campaign_addr",
                               "campaign_id", "address", "kind"),)


class EmailOutbox(Base):
    """Transactional outbox. One row per approved message; the worker claims
    'queued' rows atomically so two workers can never send the same message."""
    __tablename__ = "email_outbox"
    id = mapped_column(sa.String, primary_key=True)
    programme_id = mapped_column(sa.String, sa.ForeignKey("programmes.id"),
                                 nullable=True, index=True)
    task_id = mapped_column(sa.String, nullable=True)
    campaign_id = mapped_column(sa.String, sa.ForeignKey("email_campaigns.id"),
                                nullable=True, index=True)
    mail_account_id = mapped_column(sa.String, sa.ForeignKey("mail_accounts.id"),
                                    nullable=True, index=True)
    contact_id = mapped_column(sa.String, nullable=True)
    recipient = mapped_column(sa.String, nullable=False)
    cc = mapped_column(JSONType, nullable=False, default=list)
    bcc = mapped_column(JSONType, nullable=False, default=list)
    subject = mapped_column(sa.Text, nullable=False, default="")
    body = mapped_column(sa.Text, nullable=False, default="")
    content_hash = mapped_column(sa.String, nullable=False)
    idempotency_key = mapped_column(sa.String, nullable=False, unique=True)
    status = mapped_column(sa.String, nullable=False, default="queued", index=True)
    # queued / sending / sent / delivery_failed / unknown
    # (draft, pending_approval, approved are campaign-stage states)
    attempts = mapped_column(sa.Integer, nullable=False, default=0)
    max_attempts = mapped_column(sa.Integer, nullable=False, default=5)
    provider_message_id = mapped_column(sa.String, nullable=True)
    gmail_thread_id = mapped_column(sa.String, nullable=True)
    rfc_message_id = mapped_column(sa.String, nullable=True)
    interaction_id = mapped_column(sa.String, nullable=True)
    context = mapped_column(JSONType, nullable=False, default=dict)
    approved_by = mapped_column(sa.String, nullable=True)
    approved_at = mapped_column(sa.DateTime(timezone=True), nullable=True)
    next_attempt_at = mapped_column(sa.DateTime(timezone=True), nullable=True)
    last_attempt_at = mapped_column(sa.DateTime(timezone=True), nullable=True)
    # Worker lease: a crashed sender is recovered through reconciliation,
    # never blindly resent.
    claimed_by = mapped_column(sa.String, nullable=True)
    lease_until = mapped_column(sa.DateTime(timezone=True), nullable=True)
    last_heartbeat = mapped_column(sa.DateTime(timezone=True), nullable=True)
    sent_at = mapped_column(sa.DateTime(timezone=True), nullable=True)
    last_error = mapped_column(sa.Text, nullable=True)
    created = mapped_column(sa.DateTime(timezone=True), nullable=False)
    __table_args__ = (
        sa.Index("ix_outbox_claim", "status", "next_attempt_at"),
        sa.Index("ix_outbox_campaign", "campaign_id", "status"),
    )


class EmailInboxMessage(Base):
    """Durable inbound ingestion: received -> persisted -> parsed ->
    correlated -> processed. Each stage is recoverable; dedupe is per
    (mail_account_id, provider_message_id)."""
    __tablename__ = "email_inbox_messages"
    id = mapped_column(sa.String, primary_key=True)
    mail_account_id = mapped_column(sa.String, sa.ForeignKey("mail_accounts.id"),
                                    nullable=True, index=True)
    programme_id = mapped_column(sa.String, sa.ForeignKey("programmes.id"),
                                 nullable=True, index=True)
    provider_message_id = mapped_column(sa.String, nullable=False, default="")
    gmail_thread_id = mapped_column(sa.String, nullable=True)
    rfc_message_id = mapped_column(sa.String, nullable=True)
    in_reply_to = mapped_column(sa.Text, nullable=True)
    references = mapped_column(sa.Text, nullable=True)
    sender = mapped_column(sa.String, nullable=True)
    recipients = mapped_column(JSONType, nullable=False, default=list)
    subject = mapped_column(sa.Text, nullable=True)
    body_text = mapped_column(sa.Text, nullable=True)
    classification = mapped_column(sa.String, nullable=False, default="human")
    # human / auto / bounce / auto_reply
    status = mapped_column(sa.String, nullable=False, default="received",
                           index=True)
    # received / parsed / correlated / processed / quarantined / failed
    correlation = mapped_column(sa.String, nullable=True)
    event_id = mapped_column(sa.String, nullable=True)
    quarantine_id = mapped_column(sa.String, nullable=True)
    attempts = mapped_column(sa.Integer, nullable=False, default=0)
    last_error = mapped_column(sa.Text, nullable=True)
    received_at = mapped_column(sa.DateTime(timezone=True), nullable=True)
    processed_at = mapped_column(sa.DateTime(timezone=True), nullable=True)
    created = mapped_column(sa.DateTime(timezone=True), nullable=False)
    __table_args__ = (
        sa.UniqueConstraint("mail_account_id", "provider_message_id",
                            name="uq_inbox_account_msg"),
    )


class EmailEvent(Base):
    """Append-only delivery/audit events for outbound and inbound mail."""
    __tablename__ = "email_events"
    id = mapped_column(sa.String, primary_key=True)
    outbox_id = mapped_column(sa.String, sa.ForeignKey("email_outbox.id"),
                              nullable=True, index=True)
    inbox_message_id = mapped_column(sa.String,
                                     sa.ForeignKey("email_inbox_messages.id"),
                                     nullable=True, index=True)
    programme_id = mapped_column(sa.String, sa.ForeignKey("programmes.id"),
                                 nullable=True, index=True)
    kind = mapped_column(sa.String, nullable=False)   # queued/sent/failed/bounce/...
    detail = mapped_column(JSONType, nullable=False, default=dict)
    created = mapped_column(sa.DateTime(timezone=True), nullable=False)


class EmailSuppression(Base):
    """Addresses that must never be contacted (opt-out, hard bounce, complaint).
    programme_id NULL = global suppression."""
    __tablename__ = "email_suppressions"
    id = mapped_column(sa.String, primary_key=True)
    programme_id = mapped_column(sa.String, sa.ForeignKey("programmes.id"),
                                 nullable=True, index=True)
    email = mapped_column(sa.String, nullable=False, index=True)
    reason = mapped_column(sa.String, nullable=False, default="opt_out")
    source = mapped_column(sa.String, nullable=True)
    created = mapped_column(sa.DateTime(timezone=True), nullable=False)
    __table_args__ = (sa.Index("ix_suppressions_email_prog", "email", "programme_id"),)


class MailSyncState(Base):
    """One Gmail history cursor per connected account."""
    __tablename__ = "mail_sync_states"
    mail_account_id = mapped_column(sa.String,
                                    sa.ForeignKey("mail_accounts.id"),
                                    primary_key=True)
    history_id = mapped_column(sa.String, nullable=True)
    status = mapped_column(sa.String, nullable=False, default="ok")
    last_sync_at = mapped_column(sa.DateTime(timezone=True), nullable=True)
    last_error = mapped_column(sa.Text, nullable=True)
    next_attempt_at = mapped_column(sa.DateTime(timezone=True), nullable=True)
    consecutive_failures = mapped_column(sa.Integer, nullable=False, default=0)


class Lease(Base):
    """Named mutual-exclusion leases (programme scheduler, workers).

    claim = conditional UPDATE on lease_until; an expired lease can be taken
    over by any worker. ``name`` is the lease key, e.g. ``programme:<id>``.
    """
    __tablename__ = "leases"
    name = mapped_column(sa.String, primary_key=True)
    owner = mapped_column(sa.String, nullable=False)
    lease_until = mapped_column(sa.DateTime(timezone=True), nullable=False)
    heartbeat_at = mapped_column(sa.DateTime(timezone=True), nullable=True)
    created = mapped_column(sa.DateTime(timezone=True), nullable=False)


class TaskLease(Base):
    """Authoritative per-task worker lease.

    One row per task, created on first claim and never deleted: ``expires_at``
    moving into the past makes the lease claimable again while
    ``fencing_token`` keeps increasing monotonically so a stale worker can
    never heartbeat, update or release a lease a newer worker now owns.
    """
    __tablename__ = "task_leases"
    task_id = mapped_column(sa.String, sa.ForeignKey("tasks.id"), primary_key=True)
    programme_id = mapped_column(sa.String, nullable=True, index=True)
    owner = mapped_column(sa.String, nullable=False, default="")
    attempt_id = mapped_column(sa.String, nullable=False, default="")
    fencing_token = mapped_column(sa.Integer, nullable=False, default=0)
    expires_at = mapped_column(sa.DateTime(timezone=True), nullable=False)
    heartbeat_at = mapped_column(sa.DateTime(timezone=True), nullable=True)
    created_at = mapped_column(sa.DateTime(timezone=True), nullable=False)


class IdempotencyKey(Base):
    """Database-level dedupe for add_unique / action idempotency, scoped per programme."""
    __tablename__ = "idempotency_keys"
    programme_id = mapped_column(sa.String, nullable=False, default="")
    scope = mapped_column(sa.String, nullable=False)
    key = mapped_column(sa.String, nullable=False)
    record_id = mapped_column(sa.String, nullable=False)
    created = mapped_column(sa.String, nullable=False)
    __table_args__ = (
        sa.PrimaryKeyConstraint("programme_id", "scope", "key"),
        sa.Index("ix_idem_record", "record_id"),
    )


class RecordLocator(Base):
    """id -> table lookup so Store.get/update work across all record tables."""
    __tablename__ = "record_locator"
    id = mapped_column(sa.String, primary_key=True)
    table_name = mapped_column(sa.String, nullable=False)
    programme_id = mapped_column(sa.String, nullable=True, index=True)


# record kind -> table name. Anything not listed lands in the generic
# ``records`` table (gmail markers, drafts, notes, alerts, ...).
KIND_TABLE = {
    "programme": "programmes",
    "task": "tasks",
    "approval": "approvals",
    "question": "questions",
    "organisation": "organisations",
    "contact": "contacts",
    "tournament": "tournaments",
    "team": "teams",
    "match": "matches",
    "participant": "participants",
    "guardian_consent": "guardian_consents",
    "venue": "venues",
    "booking": "bookings",
    "staff": "staff",
    "staff_credential": "staff_credentials",
    "assignment": "shift_assignments",
    "sponsor": "sponsor_prospects",
    "outreach_campaign": "outreach_campaigns",
    "interaction": "interactions",
    "medical_booking": "medical_bookings",
    "medical_credential": "medical_credentials",
    "risk_assessment": "safety_assessments",
    "signoff": "safety_checks",
    "safety": "safety_checks",
    "weather_check": "weather_checks",
    "emergency_contacts": "emergency_contacts",
    "incident": "incidents",
    "run_sheet": "run_sheets",
    "budget": "budget_lines",
    "obligation": "financial_obligations",
    "commitment": "commitments",
    "order": "purchase_orders",
    "po": "purchase_orders",
    "invoice": "invoices",
    "report": "impact_reports",
    "audit": "audit_events",
    "event": "events",
    "notification": "notifications",
}

# Kinds that are global system state, never programme-scoped.
GLOBAL_KINDS = {"gmail-sync", "gmail_msg", "login_throttle", "worker_health"}

# Real columns mirrored from data for the programmes table.
PROGRAMME_COLUMNS = ("goal", "budget", "mode", "status", "tenant_id")
