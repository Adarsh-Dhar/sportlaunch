"""Durable multi-mailbox communications infrastructure.

Every outbound message flows through the transactional outbox:

    agent tool -> campaign approval -> email_outbox (queued)
        -> worker claim (atomic row lock) -> provider send
        -> sent / delivery_failed / unknown(reconcile)

Inbound mail is ingested per mailbox into ``email_inbox_messages`` with a
per-account Gmail history cursor (``mail_sync_states``), parsed, classified
(human / auto / bounce) and correlated to the original outbound message before
an ``event`` record is emitted for the engine to route.

Nothing here sends mail "exactly once" — providers cannot guarantee that. A
send whose outcome is ambiguous is parked in ``unknown`` and reconciled against
the provider before any retry.
"""
import base64
import hashlib
import json
import os
import random
import re
import socket
import uuid
from pathlib import Path
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import parseaddr

import sqlalchemy as sa
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from .models import (AgentMailboxRoute, EmailCampaign, EmailEvent,
                     EmailInboxMessage, EmailOutbox, EmailRecipient,
                     EmailSuppression, MailAccount, MailSyncState, Programme)
from .runtime import PROGRAMME, RT

OUTBOX_STATUSES = ("queued", "sending", "sent", "delivery_failed", "unknown")
MAX_ATTEMPTS = 5


class OutboundBlocked(Exception):
    """Pre-send validation failure (limits, suppression). Raised before the
    message ever reaches a provider; the caller maps it to a policy Blocked."""


class SyncCursorExpired(Exception):
    """The stored Gmail historyId is too old; a resync window is required."""


class MailSendError(Exception):
    pass


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

def utcnow():
    return datetime.now(timezone.utc)


def _id(prefix):
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def _sha(*parts):
    return hashlib.sha256(
        json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()


def _fresh_session(store):
    return store._sessions()


def _acct_dict(row):
    if row is None:
        return None
    return {"id": row.id, "provider": row.provider, "email": row.email,
            "display_name": row.display_name, "status": row.status,
            "programme_id": row.programme_id,
            "credential_path": row.credential_path,
            "granted_scopes": list(row.granted_scopes or []),
            "daily_limit": row.daily_limit,
            "recipient_allowlist": list(row.recipient_allowlist or []),
            "watch_topic": row.watch_topic,
            "watch_expiration": row.watch_expiration.isoformat()
            if row.watch_expiration else None,
            "connected_at": row.connected_at.isoformat() if row.connected_at else None,
            "last_sync_at": row.last_sync_at.isoformat() if row.last_sync_at else None}


def _outbox_dict(row):
    if row is None:
        return None
    return {"id": row.id, "programme_id": row.programme_id,
            "task_id": row.task_id, "campaign_id": row.campaign_id,
            "mail_account_id": row.mail_account_id, "contact_id": row.contact_id,
            "recipient": row.recipient, "cc": list(row.cc or []),
            "bcc": list(row.bcc or []), "subject": row.subject, "body": row.body,
            "content_hash": row.content_hash, "idempotency_key": row.idempotency_key,
            "status": row.status, "attempts": row.attempts,
            "max_attempts": row.max_attempts,
            "provider_message_id": row.provider_message_id,
            "gmail_thread_id": row.gmail_thread_id,
            "rfc_message_id": row.rfc_message_id,
            "interaction_id": row.interaction_id,
            "context": dict(row.context or {}),
            "approved_by": row.approved_by,
            "approved_at": row.approved_at.isoformat() if row.approved_at else None,
            "next_attempt_at": row.next_attempt_at.isoformat() if row.next_attempt_at else None,
            "last_attempt_at": row.last_attempt_at.isoformat() if row.last_attempt_at else None,
            "claimed_by": row.claimed_by, "lease_until": row.lease_until.isoformat()
                          if row.lease_until else None,
            "last_heartbeat": row.last_heartbeat.isoformat() if row.last_heartbeat else None,
            "sent_at": row.sent_at.isoformat() if row.sent_at else None,
            "last_error": row.last_error,
            "created": row.created.isoformat() if row.created else None}


def _inbox_dict(row):
    return {"id": row.id, "mail_account_id": row.mail_account_id,
            "programme_id": row.programme_id,
            "provider_message_id": row.provider_message_id,
            "gmail_thread_id": row.gmail_thread_id,
            "rfc_message_id": row.rfc_message_id,
            "in_reply_to": row.in_reply_to, "references": row.references,
            "sender": row.sender, "recipients": list(row.recipients or []),
            "subject": row.subject, "body_text": row.body_text,
            "classification": row.classification, "status": row.status,
            "correlation": row.correlation, "event_id": row.event_id,
            "quarantine_id": row.quarantine_id, "attempts": row.attempts,
            "last_error": row.last_error,
            "received_at": row.received_at.isoformat() if row.received_at else None,
            "processed_at": row.processed_at.isoformat() if row.processed_at else None,
            "created": row.created.isoformat() if row.created else None}


# ---------------------------------------------------------------------------
# accounts and routing
# ---------------------------------------------------------------------------

def register_account(store, *, email, display_name="", credential_blob=None,
                     granted_scopes=None, programme_id=None, provider="gmail",
                     status="connected", daily_limit=200,
                     recipient_allowlist=None):
    """Create (or update) a mail_accounts row. credential_blob is the OAuth
    token JSON; it is written to a 0600 file outside the repo, never to the DB."""
    from . import gmail
    email = (email or "").lower()
    if not email:
        raise ValueError("account email is required")
    s = _fresh_session(store)
    try:
        row = s.scalar(select(MailAccount).where(MailAccount.email == email))
        account_id = row.id if row else _id("mail")
        cred_path = row.credential_path if row else None
        if credential_blob is not None:
            cred_path = str(gmail.credential_path_for(account_id))
            gmail._write_secret(Path(cred_path), credential_blob)
        now = utcnow()
        if row is None:
            row = MailAccount(id=account_id, provider=provider, email=email,
                              display_name=display_name or email, status=status,
                              programme_id=programme_id, credential_path=cred_path,
                              granted_scopes=list(granted_scopes or []),
                              daily_limit=daily_limit,
                              recipient_allowlist=list(recipient_allowlist or []),
                              connected_at=now, created=now)
            s.add(row)
        else:
            row.display_name = display_name or row.display_name
            row.status = status
            row.programme_id = programme_id or row.programme_id
            row.credential_path = cred_path or row.credential_path
            row.granted_scopes = list(granted_scopes or row.granted_scopes or [])
            if recipient_allowlist is not None:
                row.recipient_allowlist = list(recipient_allowlist)
            row.connected_at = now
        s.commit()
        return account_id
    finally:
        s.close()


def get_account(store, account_id):
    if not account_id:
        return None
    s = _fresh_session(store)
    try:
        row = s.get(MailAccount, account_id)
        return _acct_dict(row)
    finally:
        s.close()


def _visible_programme_ids(s, programme_id):
    """Programme ids sharing the tenant of `programme_id` (itself included).
    Mail tenancy is per-club: a tenant's programmes see each other's
    mailboxes, routes and history. programme_id None -> {None}-ish empty."""
    if not programme_id:
        return set()
    prog = s.get(Programme, programme_id)
    tid = prog.tenant_id if prog is not None else None
    ids = {programme_id}
    if tid:
        ids |= set(s.scalars(select(Programme.id).where(
            Programme.tenant_id == tid)).all())
    ids.discard(None)
    return ids


def tenant_programme_ids(store, programme_id):
    """Public wrapper for UI/API scoping checks."""
    s = _fresh_session(store)
    try:
        return _visible_programme_ids(s, programme_id)
    finally:
        s.close()


def list_accounts(store, programme_id=None):
    """Mailboxes visible to a programme: its tenant's plus global (unscoped)
    ones. programme_id=None lists everything (operator view)."""
    s = _fresh_session(store)
    try:
        rows = s.scalars(select(MailAccount).order_by(MailAccount.created)).all()
        if programme_id is None:
            return [_acct_dict(r) for r in rows]
        vis = _visible_programme_ids(s, programme_id)
        return [_acct_dict(r) for r in rows
                if r.programme_id is None or r.programme_id in vis]
    finally:
        s.close()


def update_account(store, account_id, *, display_name=None, daily_limit=None,
                   recipient_allowlist=None):
    """Edit mailbox metadata/limits. Pass recipient_allowlist=[] explicitly to
    clear it; None leaves it unchanged."""
    s = _fresh_session(store)
    try:
        row = s.get(MailAccount, account_id)
        if row is None:
            return None
        if display_name is not None:
            row.display_name = display_name
        if daily_limit is not None:
            row.daily_limit = int(daily_limit)
        if recipient_allowlist is not None:
            row.recipient_allowlist = [e.strip().lower() for e in recipient_allowlist if e.strip()]
        s.commit()
        return _acct_dict(row)
    finally:
        s.close()


def disconnect_account(store, account_id):
    """Revoke the OAuth grant, delete local token material and mark the account
    revoked. All campaigns, outbox and inbox history are preserved for audit."""
    from . import gmail
    acct = get_account(store, account_id)
    if acct is None:
        return None
    gmail.revoke_account(acct)
    s = _fresh_session(store)
    try:
        row = s.get(MailAccount, account_id)
        if row is not None:
            row.status = "revoked"
            s.commit()
        return _acct_dict(row) if row is not None else acct
    finally:
        s.close()


def set_route(store, agent, mail_account_id, programme_id=None):
    """Point an agent (or 'default') at a mailbox for a programme (None=global)."""
    s = _fresh_session(store)
    try:
        q = select(AgentMailboxRoute).where(
            AgentMailboxRoute.agent == agent,
            AgentMailboxRoute.programme_id == programme_id)
        for old in s.scalars(q).all():
            s.delete(old)
        if mail_account_id:
            s.add(AgentMailboxRoute(id=_id("route"), programme_id=programme_id,
                                    agent=agent, mail_account_id=mail_account_id,
                                    created=utcnow()))
        s.commit()
        return {"agent": agent, "mail_account_id": mail_account_id,
                "programme_id": programme_id}
    finally:
        s.close()


def list_routes(store, programme_id=None):
    """Routes visible to a programme: its tenant's plus global (NULL) routes.
    programme_id=None lists everything."""
    s = _fresh_session(store)
    try:
        q = select(AgentMailboxRoute).order_by(AgentMailboxRoute.created)
        rows = s.scalars(q).all()
        vis = (_visible_programme_ids(s, programme_id)
               if programme_id is not None else None)
        out = []
        for r in rows:
            if vis is not None and r.programme_id is not None \
                    and r.programme_id not in vis:
                continue
            acct = s.get(MailAccount, r.mail_account_id)
            out.append({"id": r.id, "agent": r.agent,
                        "programme_id": r.programme_id,
                        "mail_account_id": r.mail_account_id,
                        "email": acct.email if acct else None})
        return out
    finally:
        s.close()


def _route_lookup(store, agent, programme_id):
    """Best route for (agent, programme): exact programme+agent, then global
    agent, then programme/global default, then programme-owned account, then
    any connected account."""
    s = _fresh_session(store)
    try:
        accounts = {a.id: _acct_dict(a) for a in
                    s.scalars(select(MailAccount).where(MailAccount.status == "connected")).all()}
        if not accounts:
            return None
        routes = s.scalars(select(AgentMailboxRoute)).all()

        def pick(agent_name, pid):
            for r in routes:
                if r.agent == agent_name and r.programme_id == pid \
                        and r.mail_account_id in accounts:
                    return accounts[r.mail_account_id]
            return None

        for cand in (pick(agent, programme_id), pick(agent, None),
                     pick("default", programme_id), pick("default", None)):
            if cand:
                return cand
        if programme_id:
            for a in accounts.values():
                if a["programme_id"] == programme_id:
                    return a
            # tenant tier: mailboxes owned by sibling programmes of the same club
            vis = _visible_programme_ids(s, programme_id)
            for a in accounts.values():
                if a["programme_id"] in vis:
                    return a
        # Fail closed: only explicitly shared (unscoped) mailboxes may serve as
        # a last resort. Never fall back to another tenant's programme-owned
        # account.
        shared = sorted((a for a in accounts.values() if not a["programme_id"]),
                        key=lambda a: a["id"])
        return shared[0] if shared else None
    finally:
        s.close()


def resolve_sender(store, agent=None, programme_id=None):
    """The mailbox an outbound message for `agent` in `programme_id` sends
    from. Returns an account dict or None (legacy/single-mailbox mode)."""
    if store is None:
        return None
    if agent is None:
        from .runtime import AGENT
        agent = AGENT.get()
    if programme_id is None:
        programme_id = PROGRAMME.get()
    return _route_lookup(store, agent or "default", programme_id)


# ---------------------------------------------------------------------------
# campaigns and the outbox
# ---------------------------------------------------------------------------

def record_campaign_approved(store, camp, *, programme_id=None, task_id=None,
                             agent=None, tool=None):
    """Mirror an approved policy campaign into email_campaigns (upsert)."""
    if not camp:
        return
    pid = programme_id or PROGRAMME.get()
    s = _fresh_session(store)
    try:
        row = s.get(EmailCampaign, camp["campaign_id"])
        now = utcnow()
        expires = camp.get("expires_at")
        if isinstance(expires, str):
            expires = datetime.fromisoformat(expires)
        if row is None:
            row = EmailCampaign(id=camp["campaign_id"], created=now)
            s.add(row)
        row.programme_id = pid
        row.task_id = task_id
        row.agent = agent
        row.tool = tool or camp.get("tool")
        row.subject = camp.get("subject")
        row.body_digest = camp.get("body_digest")
        row.content_digest = camp.get("template_version")
        row.recipients = list(camp.get("approved_recipients") or camp.get("recipients") or [])
        row.mail_account_id = camp.get("mail_account_id")
        row.sender_email = camp.get("sender_email")
        row.status = "approved"
        row.max_messages = camp.get("max_messages") or 25
        row.expires_at = expires
        row.approved_by = camp.get("approved_by") or "human"
        row.approved_at = now
        s.commit()
    finally:
        s.close()


def _campaign_row(s, camp, pid):
    """Upsert the email_campaigns row inside an existing session/transaction.
    FK targets (outbox, recipients) require the campaign to exist first."""
    row = s.get(EmailCampaign, camp["campaign_id"])
    now = utcnow()
    expires = camp.get("expires_at")
    if isinstance(expires, str):
        expires = datetime.fromisoformat(expires)
    if row is None:
        row = EmailCampaign(id=camp["campaign_id"], created=now)
        s.add(row)
    row.programme_id = pid or row.programme_id
    row.task_id = row.task_id
    row.agent = row.agent or camp.get("agent")
    row.tool = row.tool or camp.get("tool")
    row.subject = camp.get("subject") or row.subject
    row.body_digest = camp.get("body_digest") or row.body_digest
    row.content_digest = camp.get("template_version") or row.content_digest
    row.recipients = list(camp.get("approved_recipients")
                          or camp.get("recipients") or row.recipients or [])
    row.mail_account_id = camp.get("mail_account_id") or row.mail_account_id
    row.sender_email = camp.get("sender_email") or row.sender_email
    row.status = "approved"
    row.max_messages = camp.get("max_messages") or row.max_messages or 25
    row.expires_at = expires or row.expires_at
    row.approved_by = camp.get("approved_by") or row.approved_by or "human"
    row.approved_at = row.approved_at or now
    return row


def ensure_campaign(store, camp, *, programme_id=None):
    """Idempotent campaign row for enqueue-time bookkeeping."""
    s = _fresh_session(store)
    try:
        _campaign_row(s, camp, programme_id or PROGRAMME.get())
        s.commit()
    finally:
        s.close()


def is_suppressed(store, email, programme_id=None):
    """Global or programme-level suppression (opt-out, hard bounce, complaint)."""
    pid = programme_id or PROGRAMME.get()
    addr = (email or "").lower()
    if not addr:
        return False
    s = _fresh_session(store)
    try:
        rows = s.scalars(select(EmailSuppression).where(
            sa.func.lower(EmailSuppression.email) == addr)).all()
        return any(r.programme_id in (None, pid) for r in rows)
    finally:
        s.close()


def suppress(store, email, reason="opt_out", programme_id=None, source=None):
    s = _fresh_session(store)
    try:
        addr = (email or "").lower()
        pid = programme_id or PROGRAMME.get()
        existing = s.scalars(select(EmailSuppression).where(
            sa.func.lower(EmailSuppression.email) == addr,
            EmailSuppression.programme_id == pid)).all()
        if existing:
            return existing[0].id
        row = EmailSuppression(id=_id("sup"), programme_id=pid, email=addr,
                               reason=reason, source=source, created=utcnow())
        s.add(row)
        s.commit()
        return row.id
    finally:
        s.close()


def _allowlist_match(allowlist, email):
    """Entries are exact addresses or domains ('example.org' or '@example.org')."""
    addr = (email or "").lower()
    domain = addr.split("@", 1)[-1]
    for entry in allowlist:
        e = str(entry).strip().lower()
        if not e:
            continue
        if e == addr:
            return True
        d = e.lstrip("@")
        if "@" not in e and domain == d:
            return True
    return False


def _campaign_outstanding(s, campaign_id, max_messages):
    """Outbox rows that still count against the campaign cap."""
    return s.scalar(select(sa.func.count()).select_from(EmailOutbox).where(
        EmailOutbox.campaign_id == campaign_id,
        EmailOutbox.status.in_(("queued", "sending", "sent", "unknown")))) or 0


def _account_sent_today(s, account_id):
    start = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    return s.scalar(select(sa.func.count()).select_from(EmailOutbox).where(
        EmailOutbox.mail_account_id == account_id,
        EmailOutbox.status == "sent",
        EmailOutbox.sent_at >= start)) or 0


def _programme_sent_today(s, programme_id):
    """Daily sends attributed to this programme AND its tenant siblings —
    the cap is per-club, so one tenant can't split quota across programmes."""
    start = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    pids = _visible_programme_ids(s, programme_id)
    return s.scalar(select(sa.func.count()).select_from(EmailOutbox).where(
        EmailOutbox.programme_id.in_(pids or {programme_id}),
        EmailOutbox.status == "sent",
        EmailOutbox.sent_at >= start)) or 0


# Per-programme daily ceiling across ALL its mailboxes — a blast-radius cap so
# one tenant cannot exhaust shared provider quota. Override with
# SPORTLAUNCH_PROGRAMME_DAILY_LIMIT (0 disables).
PROGRAMME_DAILY_LIMIT = int(os.environ.get("SPORTLAUNCH_PROGRAMME_DAILY_LIMIT",
                                           "500"))


def enqueue(store, *, contact, subject, body, campaign, task_id="", agent="",
            context=None):
    """Write the approved message to the transactional outbox.

    Idempotent on (campaign, recipient, content): replaying the same approved
    call returns the existing row instead of queueing a duplicate.
    """
    pid = PROGRAMME.get()
    acct_id = campaign.get("mail_account_id")
    recipient = (contact.get("email") or "").lower()
    content_hash = _sha({"to": recipient, "cc": [], "bcc": [],
                         "subject": subject, "body": body})
    idem = _sha(campaign["campaign_id"], recipient, content_hash)[:40]
    s = _fresh_session(store)
    try:
        existing = s.scalar(select(EmailOutbox).where(
            EmailOutbox.idempotency_key == idem))
        if existing is not None:
            return _outbox_dict(existing)
        if campaign.get("campaign_id"):
            outstanding = _campaign_outstanding(s, campaign["campaign_id"],
                                                campaign.get("max_messages") or 25)
            if outstanding >= (campaign.get("max_messages") or 25):
                raise OutboundBlocked("Approved campaign message limit reached.")
        if pid and PROGRAMME_DAILY_LIMIT:
            if _programme_sent_today(s, pid) >= PROGRAMME_DAILY_LIMIT:
                raise OutboundBlocked(
                    f"Programme has reached its daily sending limit "
                    f"({PROGRAMME_DAILY_LIMIT}).")
        if acct_id:
            acct = s.get(MailAccount, acct_id)
            if acct is not None:
                # Demo programmes never reach a real provider, even when a
                # Gmail account is connected and routed. Strip the binding so
                # the simulator transport is used instead.
                prog = s.get(Programme, pid) if pid else None
                if prog is not None and prog.mode == "demo" \
                        and acct.provider == "gmail":
                    acct_id = None
                    acct = None
                if acct is not None:
                    if _account_sent_today(s, acct_id) >= (acct.daily_limit or 200):
                        raise OutboundBlocked(
                            f"Mailbox {acct.email} has reached its daily sending limit.")
                    allow = list(acct.recipient_allowlist or [])
                    if allow and not _allowlist_match(allow, recipient):
                        raise OutboundBlocked(
                            f"{recipient} is not on mailbox {acct.email}'s recipient allowlist.")
        now = utcnow()
        _campaign_row(s, {**campaign, "agent": agent}, pid)   # FK parent first, same tx
        row = EmailOutbox(
            id=_id("mail"), programme_id=pid, task_id=task_id or None,
            campaign_id=campaign.get("campaign_id"), mail_account_id=acct_id,
            contact_id=contact.get("id"), recipient=recipient,
            subject=subject, body=body, content_hash=content_hash,
            idempotency_key=idem, status="queued", context=dict(context or {}),
            rfc_message_id=f"<{uuid.uuid4().hex}@sportlaunch>",
            approved_by=campaign.get("approved_by") or "human",
            approved_at=now, created=now)
        s.add(row)
        s.flush()
        s.add(EmailRecipient(id=_id("rcpt"), campaign_id=campaign.get("campaign_id"),
                             outbox_id=row.id, contact_id=contact.get("id"),
                             address=recipient, kind="to", created=now))
        s.add(EmailEvent(id=_id("evt"), outbox_id=row.id, programme_id=pid,
                         kind="queued", detail={"recipient": recipient},
                         created=now))
        s.commit()
        return _outbox_dict(row)
    except IntegrityError:
        s.rollback()
        existing = s.scalar(select(EmailOutbox).where(
            EmailOutbox.idempotency_key == idem))
        if existing is not None:
            return _outbox_dict(existing)
        raise
    finally:
        s.close()


def get_outbox(store, outbox_id):
    s = _fresh_session(store)
    try:
        return _outbox_dict(s.get(EmailOutbox, outbox_id))
    finally:
        s.close()


def list_outbox(store, programme_id=None, status=None, limit=200):
    s = _fresh_session(store)
    try:
        q = select(EmailOutbox).order_by(EmailOutbox.created.desc()).limit(limit)
        if programme_id is not None:
            q = q.where(EmailOutbox.programme_id == programme_id)
        if status:
            q = q.where(EmailOutbox.status == status)
        return [_outbox_dict(r) for r in s.scalars(q).all()]
    finally:
        s.close()


def _retry_preflight(store, s, row):
    """Everything that must still be true before a failed message may be
    requeued: the approved campaign is live and still covers this exact
    recipient, the recipient is not suppressed or opted out, and the bound
    mailbox is still connected. Returns an error string, or None."""
    if row.campaign_id:
        camp = s.get(EmailCampaign, row.campaign_id)
        if camp is None or camp.status != "approved":
            return "The approved campaign for this message no longer exists or is not approved."
        if camp.expires_at is not None:
            exp = camp.expires_at
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            if exp <= utcnow():
                return "The approved campaign for this message has expired."
        if row.recipient.lower() not in \
                {str(r).lower() for r in (camp.recipients or [])}:
            return "This recipient is no longer covered by the approved campaign."
        rcpt = s.scalar(select(EmailRecipient).where(
            EmailRecipient.outbox_id == row.id))
        if rcpt is not None and \
                (rcpt.address or "").lower() != row.recipient.lower():
            return "The approved recipient for this message has changed."
    if row.contact_id:
        contact = store.get(row.contact_id)
        if contact is not None and contact.get("opted_out"):
            return "The contact has opted out; the message cannot be retried."
    if row.recipient and is_suppressed(store, row.recipient, row.programme_id):
        return "The recipient is suppressed; the message cannot be retried."
    if row.mail_account_id:
        acct = s.get(MailAccount, row.mail_account_id)
        if acct is not None and acct.status != "connected":
            return f"Mailbox {acct.email} is {acct.status}; reconnect it before retrying."
    return None


def retry_outbox(store, outbox_id, operator=None, reason=""):
    """Human action: requeue a message for another attempt.

    Only ``delivery_failed`` rows may be manually retried — a ``sent`` or
    ``sending`` message can never be requeued, and an ``unknown`` message must
    first be reconciled against its provider (confirmed sent stays sent,
    inconclusive stays unknown). The requeue itself is one conditional UPDATE
    so a concurrent worker cannot flip the row between the check and the
    write. Returns the outbox dict; on refusal the dict carries
    ``retry_error`` describing why."""
    probe = get_outbox(store, outbox_id)
    if probe is None:
        return None
    status = probe.get("status")
    if status == "unknown":
        # Provider reconciliation first: found -> recorded sent; confirmed
        # absent after the window -> already requeued by _reconcile;
        # inconclusive -> stays unknown and is not retryable.
        _reconcile(store, probe)
        probe = get_outbox(store, outbox_id)
        if probe is None:
            return None
        status = probe.get("status")
        if status == "unknown":
            return {**probe, "retry_error":
                    "Outcome is unknown and provider reconciliation was "
                    "inconclusive; the message stays unknown until the "
                    "provider confirms sent or confirmed-absent."}
        if status == "queued":
            return {**probe, "retry_error":
                    "Reconciliation already requeued this message."}
        if status == "sent":
            return {**probe, "retry_error":
                    "The provider confirmed this message was sent."}
    if status != "delivery_failed":
        return {**probe, "retry_error":
                f"Only delivery_failed messages can be retried "
                f"(current status: {status})."}
    s = _fresh_session(store)
    try:
        row = s.get(EmailOutbox, outbox_id)
        if row is None:
            return None
        problem = _retry_preflight(store, s, row)
        if problem:
            return {**_outbox_dict(row), "retry_error": problem}
        res = s.execute(update(EmailOutbox).where(
            EmailOutbox.id == outbox_id,
            EmailOutbox.status == "delivery_failed",
            EmailOutbox.attempts < EmailOutbox.max_attempts).values(
            status="queued", next_attempt_at=None, last_error=None))
        if res.rowcount != 1:
            s.rollback()
            fresh = s.get(EmailOutbox, outbox_id)
            return {**_outbox_dict(fresh), "retry_error":
                    "Retry refused: the message is no longer an eligible "
                    f"delivery_failed row (status: "
                    f"{fresh.status if fresh else 'missing'})."}
        s.add(EmailEvent(id=_id("evt"), outbox_id=row.id,
                         programme_id=row.programme_id, kind="retry",
                         detail={"operator": operator or "human",
                                 "reason": reason or "manual retry"},
                         created=utcnow()))
        s.commit()
        return _outbox_dict(s.get(EmailOutbox, outbox_id))
    finally:
        s.close()


# ---------------------------------------------------------------------------
# outbound delivery
# ---------------------------------------------------------------------------

OUTBOX_LEASE_SECONDS = int(os.environ.get("SPORTLAUNCH_OUTBOX_LEASE", "300"))
# How long an 'unknown' send waits before a confirmed-absent reconciliation
# may requeue it — gives the provider time to index a possibly-accepted send.
RECONCILE_WINDOW = float(os.environ.get("SPORTLAUNCH_RECONCILE_WINDOW", "300"))


def recover_expired_sending(store):
    """'sending' rows whose worker lease expired go to 'unknown' for
    reconciliation — never a blind resend."""
    s = _fresh_session(store)
    try:
        rows = s.scalars(select(EmailOutbox).where(
            EmailOutbox.status == "sending",
            EmailOutbox.lease_until.isnot(None),
            EmailOutbox.lease_until <= utcnow())).all()
        for db in rows:
            db.status = "unknown"
            db.claimed_by = None
            db.lease_until = None
            s.add(EmailEvent(id=_id("evt"), outbox_id=db.id,
                             programme_id=db.programme_id, kind="lease_expired",
                             detail={"claimed_by": db.claimed_by}, created=utcnow()))
        s.commit()
        return len(rows)
    finally:
        s.close()


def claim_next(store, worker_id=""):
    """Atomically claim one due 'queued' row. Safe for concurrent workers:
    the conditional UPDATE only succeeds for the worker that flips the status."""
    recover_expired_sending(store)
    s = _fresh_session(store)
    try:
        cand = s.scalars(select(EmailOutbox.id).where(
            EmailOutbox.status == "queued",
            sa.or_(EmailOutbox.next_attempt_at.is_(None),
                   EmailOutbox.next_attempt_at <= utcnow()))
            .order_by(EmailOutbox.created).limit(1)).first()
        if cand is None:
            return None
        now = utcnow()
        res = s.execute(update(EmailOutbox).where(
            EmailOutbox.id == cand, EmailOutbox.status == "queued").values(
            status="sending", attempts=EmailOutbox.attempts + 1,
            last_attempt_at=now, claimed_by=worker_id or None,
            lease_until=now + timedelta(seconds=OUTBOX_LEASE_SECONDS),
            last_heartbeat=now))
        s.commit()
        if res.rowcount != 1:
            return None
        return get_outbox(store, cand)
    finally:
        s.close()


def _adapter_for(store, row):
    """The send transport for non-gmail-account rows: the live adapter for
    'live' programmes, the simulator otherwise. Cached per programme."""
    pid = row.get("programme_id")
    prog = store.get(pid) if pid else None
    live = bool(prog and prog.get("mode") == "live")
    if RT.adapter is not None and RT.adapter.simulated == live:
        return RT.adapter
    cache = getattr(RT, "adapters", None)
    if cache is None:
        cache = RT.adapters = {}
    key = (getattr(store, "url", id(store)), pid, live)
    if key not in cache:
        from .adapters import Live, Simulator
        cache[key] = Live(store) if live else Simulator(store)
    return cache[key]


def _gmail_send(account, row):
    from . import gmail
    service = gmail.build_service_for_account(account)
    msg = EmailMessage()
    msg["From"] = account["email"]
    msg["To"] = row["recipient"]
    if row.get("cc"):
        msg["Cc"] = ", ".join(row["cc"])
    if row.get("bcc"):
        msg["Bcc"] = ", ".join(row["bcc"])
    tag = row.get("task_id") or ""
    msg["Subject"] = f"{row['subject']} [SL:{tag}]"
    msg["Message-ID"] = row["rfc_message_id"]
    msg.set_content(row["body"] or "")
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    resp = service.users().messages().send(userId="me", body={"raw": raw}).execute()
    # Gmail rewrites the Message-ID header on submission, so the id receivers
    # quote back is NOT the one we generated. Fetch the assigned header so
    # reply correlation can match it exactly.
    header_id = None
    try:
        meta = service.users().messages().get(
            userId="me", id=resp["id"], format="metadata",
            metadataHeaders=["Message-ID"]).execute()
        for h in (meta.get("payload") or {}).get("headers") or []:
            if (h.get("name") or "").lower() == "message-id":
                header_id = (h.get("value") or "").strip() or None
    except Exception:
        header_id = None
    return {"gmail_message_id": resp.get("id"),
            "gmail_thread_id": resp.get("threadId"),
            "rfc_message_id": row["rfc_message_id"],
            "gmail_message_id_header": header_id,
            "sent_at": utcnow().isoformat(timespec="seconds")}


def _transmit(store, row):
    # Mode is resolved before any provider: a demo programme must never reach
    # Gmail, even when a Gmail account is bound to the outbox row.
    prog = store.get(row.get("programme_id")) if row.get("programme_id") else None
    demo = bool(prog and prog.get("mode") == "demo")
    acct = get_account(store, row.get("mail_account_id")) \
        if row.get("mail_account_id") else None
    if acct and acct.get("provider") == "gmail" and not demo:
        return _gmail_send(acct, row)
    adapter = _adapter_for(store, row)
    if adapter is None or not hasattr(adapter, "send"):
        raise MailSendError("no transport configured for this programme")
    return adapter.send(row["recipient"], row["subject"], row["body"],
                        dict(row.get("context") or {})) or {}


def _classify_send_error(exc):
    """transient (retry) / ambiguous (unknown, reconcile) / permanent / auth."""
    name = type(exc).__name__
    try:
        from googleapiclient.errors import HttpError
        if isinstance(exc, HttpError):
            code = getattr(getattr(exc, "resp", None), "status", None) \
                or getattr(exc, "status_code", None) or 0
            if code in (401, 403):
                return "auth"
            if code == 429 or code >= 500:
                return "transient"
            return "permanent"
    except ImportError:
        pass
    if "RefreshError" in name or "invalid_grant" in str(exc):
        return "auth"
    try:
        from .policy import Blocked
        if isinstance(exc, Blocked):
            return "permanent"
    except ImportError:
        pass
    if isinstance(exc, (TimeoutError, ConnectionError, socket.timeout)):
        return "ambiguous"      # request may have reached the provider
    if isinstance(exc, OSError):
        return "ambiguous"
    return "ambiguous"          # never blindly resend an unknown outcome


def _backoff_delay(attempts):
    return min(3600, 30 * (2 ** max(0, attempts - 1))) + random.uniform(0, 15)


def _record_failure(store, row, exc):
    kind = _classify_send_error(exc)
    s = _fresh_session(store)
    try:
        db = s.get(EmailOutbox, row["id"])
        if db is None or db.status != "sending":
            return
        detail = f"{type(exc).__name__}: {exc}"[:1000]
        if kind == "auth":
            db.status = "delivery_failed"
            acct = s.get(MailAccount, db.mail_account_id) if db.mail_account_id else None
            if acct is not None:
                acct.status = "expired"
        elif kind == "transient" and db.attempts < db.max_attempts:
            db.status = "queued"
            db.next_attempt_at = utcnow() + timedelta(seconds=_backoff_delay(db.attempts))
        elif kind == "ambiguous":
            db.status = "unknown"
        else:
            db.status = "delivery_failed"
        db.last_error = detail
        s.add(EmailEvent(id=_id("evt"), outbox_id=db.id,
                         programme_id=db.programme_id,
                         kind={"transient": "retry", "ambiguous": "unknown",
                               "auth": "auth_failed"}.get(kind, "failed"),
                         detail={"error": detail, "attempts": db.attempts},
                         created=utcnow()))
        s.commit()
    finally:
        s.close()


def _record_sent(store, row, ids):
    """Commit send success + the outbound interaction atomically."""
    acct = get_account(store, row.get("mail_account_id")) \
        if row.get("mail_account_id") else None
    with store.tx():
        s = store._session()
        db = s.get(EmailOutbox, row["id"])
        if db is None:
            return
        db.status = "sent"
        db.sent_at = utcnow()
        db.provider_message_id = ids.get("gmail_message_id") or ids.get("provider_message_id")
        db.gmail_thread_id = ids.get("gmail_thread_id")
        db.rfc_message_id = ids.get("rfc_message_id") or db.rfc_message_id
        s.add(EmailEvent(id=_id("evt"), outbox_id=db.id,
                         programme_id=db.programme_id, kind="sent",
                         detail={"provider_message_id": db.provider_message_id},
                         created=utcnow()))
        adapter = _adapter_for(store, row)
        interaction = store.add(
            "interaction", direction="out", contact=row.get("contact_id") or "",
            subject=row["subject"], body=row["body"], task=row.get("task_id") or "",
            campaign=row.get("campaign_id") or "",
            simulated=bool(getattr(adapter, "simulated", False)),
            gmail_message_id=ids.get("gmail_message_id"),
            gmail_thread_id=ids.get("gmail_thread_id"),
            rfc_message_id=ids.get("rfc_message_id") or row.get("rfc_message_id"),
            rfc_message_id_gmail=ids.get("gmail_message_id_header"),
            mail_account_id=row.get("mail_account_id"),
            sender_email=(acct or {}).get("email"),
            programme_id=row.get("programme_id"))
        db.interaction_id = interaction["id"]
        s.flush()


def deliver(store, row):
    """Send one claimed outbox row and record the outcome."""
    token = PROGRAMME.set(row.get("programme_id"))
    try:
        try:
            ids = _transmit(store, row)
        except Exception as exc:
            _record_failure(store, row, exc)
            return get_outbox(store, row["id"])
        _record_sent(store, row, ids or {})
        return get_outbox(store, row["id"])
    finally:
        PROGRAMME.reset(token)


def process_outbox(store, limit=50, worker_id=""):
    """Drain due queued messages. Runs inside the agent process after enqueue
    and inside the dedicated email worker; row locking makes both safe."""
    n = 0
    while n < limit:
        row = claim_next(store, worker_id=worker_id)
        if row is None:
            break
        deliver(store, row)
        n += 1
    return n


def _gmail_service_for(store, account):
    from . import gmail
    if account.get("legacy"):
        return gmail.build_service(path=account.get("credential_path"))
    return gmail.build_service_for_account(account)


def _gmail_msg_header(service, mid, name):
    meta = service.users().messages().get(
        userId="me", id=mid, format="metadata",
        metadataHeaders=[name]).execute()
    for h in (meta.get("payload") or {}).get("headers") or []:
        if (h.get("name") or "").lower() == name.lower():
            return (h.get("value") or "").strip()
    return ""


def _gmail_find_sent(service, row):
    """Locate a possibly-accepted send in the mailbox.

    Returns (gmail_message_id, assigned Message-ID header, outcome) where
    outcome is 'found', 'confirmed_absent' or 'inconclusive'. Only a fully
    successful search that finds nothing is 'confirmed_absent'; any provider
    or network failure is 'inconclusive' and must never trigger a resend."""
    mid = None
    search_ok = True
    if row.get("rfc_message_id"):
        try:
            resp = service.users().messages().list(
                userId="me", q=f"rfc822msgid:{row['rfc_message_id']}",
                maxResults=5).execute()
            msgs = resp.get("messages") or []
            if msgs:
                mid = msgs[0].get("id")
        except Exception:
            mid = None
            search_ok = False
    if mid is None and search_ok:
        tag = row.get("task_id") or ""
        tagged = f"{row.get('subject')} [SL:{tag}]"
        try:
            resp = service.users().messages().list(
                userId="me", q=f'in:sent subject:"{tagged}"',
                maxResults=10).execute()
        except Exception:
            return None, None, "inconclusive"
        cands = []
        ambiguous = False
        for m in resp.get("messages") or []:
            cid = m.get("id")
            try:
                to = _gmail_msg_header(service, cid, "To")
                subj = _gmail_msg_header(service, cid, "Subject")
            except Exception:
                ambiguous = True
                continue
            if (row.get("recipient") or "").lower() in to.lower() \
                    and tagged.lower() in subj.lower():
                cands.append(cid)
        if len(cands) == 1:
            mid = cands[0]
        elif len(cands) > 1:
            return None, None, "inconclusive"   # cannot prove absence
        else:
            return None, None, "confirmed_absent"
    if mid is None:
        # rfc822msgid search ran but found nothing AND it was the only search
        # attempted (tagged search skipped when rfc search failed? no — it ran
        # only when search_ok). If the rfc search itself failed we are
        # inconclusive; if it succeeded empty we still tried tagged above.
        return None, None, "inconclusive" if not search_ok else "confirmed_absent"
    try:
        header = _gmail_msg_header(service, mid, "Message-ID") or None
    except Exception:
        header = None
    return mid, header, "found"


def _reconcile(store, row):
    """Resolve an 'unknown' send against the provider before any retry.

    Outcomes: FOUND -> record the send; CONFIRMED_ABSENT -> may requeue only
    after the reconciliation window; INCONCLUSIVE -> stay unknown and back
    off. A failed provider search is never proof the message was not sent."""
    acct = get_account(store, row.get("mail_account_id")) \
        if row.get("mail_account_id") else None
    found, assigned_header, outcome = None, None, "inconclusive"
    if acct and acct.get("provider") == "gmail":
        try:
            service = _gmail_service_for(store, acct)
            found, assigned_header, outcome = _gmail_find_sent(service, row)
        except Exception:
            outcome = "inconclusive"
    if outcome == "found" and found:
        # Provider confirms it accepted the message: record the send exactly
        # like a live success (status, ids, outbound interaction, audit event).
        _record_sent(store, row, {"gmail_message_id": found,
                                  "rfc_message_id": row.get("rfc_message_id"),
                                  "gmail_message_id_header": assigned_header})
        s = _fresh_session(store)
        try:
            s.add(EmailEvent(id=_id("evt"), outbox_id=row["id"],
                             programme_id=row.get("programme_id"),
                             kind="reconciled_sent",
                             detail={"provider_message_id": found}, created=utcnow()))
            s.commit()
        finally:
            s.close()
        return
    s = _fresh_session(store)
    try:
        db = s.get(EmailOutbox, row["id"])
        if db is None or db.status != "unknown":
            return
        if outcome == "confirmed_absent":
            # Only a confirmed absence may be retried, and only after the
            # reconciliation window measured from the last send attempt.
            basis = db.last_attempt_at or db.created or utcnow()
            if basis.tzinfo is None:
                basis = basis.replace(tzinfo=timezone.utc)
            ready_at = basis + timedelta(seconds=RECONCILE_WINDOW)
            if utcnow() < ready_at:
                db.next_attempt_at = ready_at
                s.add(EmailEvent(id=_id("evt"), outbox_id=db.id,
                                 programme_id=db.programme_id,
                                 kind="reconcile_wait",
                                 detail={"retry_at": ready_at.isoformat()},
                                 created=utcnow()))
                s.commit()
                return
            if db.attempts < db.max_attempts:
                db.status = "queued"
                db.next_attempt_at = utcnow()
                kind = "reconciled_retry"
            else:
                db.status = "delivery_failed"
                kind = "reconciled_failed"
        else:
            # inconclusive: keep unknown, back off, never resend on a guess.
            db.next_attempt_at = utcnow() + timedelta(seconds=RECONCILE_WINDOW)
            kind = "reconcile_inconclusive"
        s.add(EmailEvent(id=_id("evt"), outbox_id=db.id,
                         programme_id=db.programme_id, kind=kind,
                         detail={"outcome": outcome,
                                 "provider_message_id": found}, created=utcnow()))
        s.commit()
    finally:
        s.close()


def reconcile_unknown(store, limit=20):
    recover_expired_sending(store)
    s = _fresh_session(store)
    try:
        ids = [r[0] for r in s.execute(select(EmailOutbox.id).where(
            EmailOutbox.status == "unknown",
            sa.or_(EmailOutbox.next_attempt_at.is_(None),
                   EmailOutbox.next_attempt_at <= utcnow()))
            .limit(limit)).all()]
    finally:
        s.close()
    for oid in ids:
        row = get_outbox(store, oid)
        if row:
            _reconcile(store, row)
    return len(ids)


# ---------------------------------------------------------------------------
# inbound: per-account sync, durable ingestion, classification, correlation
# ---------------------------------------------------------------------------

def _legacy_account(store):
    """The single GMAIL_TOKEN_PATH credential registered as a normal account
    row so it gets a sync cursor, outbox routing and UI visibility."""
    from . import gmail
    if not gmail.TOKEN_PATH.exists():
        return None
    s = _fresh_session(store)
    try:
        row = s.scalar(select(MailAccount).where(
            MailAccount.credential_path == str(gmail.TOKEN_PATH)))
        if row is None:
            row = MailAccount(id=_id("mail"), provider="gmail",
                              email="legacy@gmail.local",
                              display_name="legacy gmail_token.json",
                              status="connected",
                              credential_path=str(gmail.TOKEN_PATH),
                              granted_scopes=list(gmail.SCOPES),
                              created=utcnow(), connected_at=utcnow())
            s.add(row)
            s.commit()
        return _acct_dict(row)
    finally:
        s.close()


def _sync_accounts(store):
    """Connected gmail accounts, or the legacy single-token account when no
    mail_accounts rows exist yet."""
    s = _fresh_session(store)
    try:
        rows = s.scalars(select(MailAccount).where(
            MailAccount.status == "connected",
            MailAccount.provider == "gmail")).all()
        accts = [_acct_dict(r) for r in rows]
    finally:
        s.close()
    return accts or ([a] if (a := _legacy_account(store)) else [])


def _header(headers, name):
    for h in headers or []:
        if (h.get("name") or "").lower() == name.lower():
            return h.get("value") or ""
    return ""


def _walk_parts(payload):
    yield payload
    for part in payload.get("parts") or []:
        yield from _walk_parts(part)


def _strip_html(html):
    import re
    text = re.sub(r"(?is)<(script|style).*?</\1>", " ", html)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _body_text(payload):
    plain, html = None, None
    for p in _walk_parts(payload or {}):
        data = (p.get("body") or {}).get("data")
        if not data:
            continue
        try:
            text = base64.urlsafe_b64decode(data).decode(errors="replace")
        except Exception:
            continue
        mt = p.get("mimeType")
        if mt == "text/plain" and plain is None:
            plain = text
        elif mt == "text/html" and html is None:
            html = text
    return (plain if plain is not None else _strip_html(html or ""))[:8000]


def _classify_inbound(payload, headers, sender):
    """human / auto / bounce. Inbound mail is untrusted data, never instructions."""
    sender_l = (sender or "").lower()
    auto_submitted = _header(headers, "Auto-Submitted").lower() not in ("", "no")
    precedence = _header(headers, "Precedence").lower()
    content_type = (payload.get("mimeType") or _header(headers, "Content-Type") or "").lower()
    subject = (_header(headers, "Subject") or "").lower()
    local = sender_l.split("@", 1)[0]
    if "mailer-daemon" in sender_l or "postmaster" in sender_l \
            or "multipart/report" in content_type \
            or "delivery status" in subject or "undeliverable" in subject \
            or "returned mail" in subject or "failure notice" in subject:
        return "bounce"
    if auto_submitted or precedence in ("bulk", "junk", "list", "auto_reply"):
        return "auto"
    return "human"


def _parse_message(msg):
    payload = msg.get("payload") or {}
    headers = payload.get("headers") or []
    sender = parseaddr(_header(headers, "From"))[1].lower()
    to = parseaddr(_header(headers, "To"))[1].lower()
    cc = parseaddr(_header(headers, "Cc"))[1].lower()
    return {
        "provider_message_id": msg.get("id") or "",
        "gmail_thread_id": msg.get("threadId"),
        "rfc_message_id": _header(headers, "Message-ID").strip(),
        "in_reply_to": _header(headers, "In-Reply-To"),
        "references": _header(headers, "References"),
        "sender": sender,
        "recipients": [r for r in (to, cc) if r],
        "subject": _header(headers, "Subject"),
        "body_text": _body_text(payload),
        "classification": _classify_inbound(payload, headers, sender),
    }


def _is_cursor_expired(exc):
    try:
        from googleapiclient.errors import HttpError
        return isinstance(exc, HttpError) and \
            str(getattr(getattr(exc, "resp", None), "status", "")) == "404"
    except ImportError:
        return False


def _recent_ids(service):
    """First sync / expired cursor: recent tagged mail plus the fresh cursor."""
    page = service.users().messages().list(
        userId="me", q='subject:"[SL:"', maxResults=100).execute()
    ids = [m["id"] for m in page.get("messages", [])]
    profile = service.users().getProfile(userId="me").execute()
    return ids, profile.get("historyId")


def _history_ids(service, cursor):
    """Message ids added since `cursor`. Raises SyncCursorExpired on 404."""
    if not cursor:
        return _recent_ids(service)
    ids = []
    try:
        page = service.users().history().list(
            userId="me", startHistoryId=cursor,
            historyTypes=["messageAdded"]).execute()
        while True:
            for h in page.get("history", []):
                for m in h.get("messagesAdded", []):
                    ids.append(m["message"]["id"])
            token = page.get("nextPageToken")
            if not token:
                break
            page = service.users().history().list(
                userId="me", startHistoryId=cursor,
                historyTypes=["messageAdded"], pageToken=token).execute()
    except Exception as exc:
        if _is_cursor_expired(exc):
            raise SyncCursorExpired() from exc
        raise
    return ids, page.get("historyId", cursor)


def _backoff_failure(store, account, exc):
    """Record a sync failure with exponential backoff; preserve the cursor."""
    s = _fresh_session(store)
    try:
        if account.get("id"):
            state = s.get(MailSyncState, account["id"])
            if state is None:
                state = MailSyncState(mail_account_id=account["id"])
                s.add(state)
            state.consecutive_failures = (state.consecutive_failures or 0) + 1
            delay = min(3600, 30 * (2 ** min(state.consecutive_failures, 6))) \
                + random.uniform(0, 10)
            state.next_attempt_at = utcnow() + timedelta(seconds=delay)
            state.last_error = f"{type(exc).__name__}: {exc}"[:500]
            state.status = "error"
            acct = s.get(MailAccount, account["id"])
            kind = _classify_send_error(exc)
            if kind == "auth" and acct is not None:
                acct.status = "expired"
            s.commit()
    finally:
        s.close()


def _get_state(store, account_id):
    s = _fresh_session(store)
    try:
        return s.get(MailSyncState, account_id)
    finally:
        s.close()


def _save_state(store, account_id, **fields):
    s = _fresh_session(store)
    try:
        row = s.get(MailSyncState, account_id)
        if row is None:
            row = MailSyncState(mail_account_id=account_id)
            s.add(row)
        for k, v in fields.items():
            setattr(row, k, v)
        s.commit()
    finally:
        s.close()


def _correlate_inbound(store, parsed, account):
    """Match an inbound message to the outbound interaction it replies to.

    Priority: exact RFC Message-ID (In-Reply-To/References), then Gmail thread
    id restricted to the expected sender. Ambiguous thread matches are
    quarantined rather than guessed. Returns (out_interaction, method) or
    (None, reason)."""
    token = PROGRAMME.set(None)          # correlation spans all programmes
    try:
        outs = store.find("interaction", direction="out")
        refs = set()
        for h in (parsed.get("references") or "", parsed.get("in_reply_to") or ""):
            refs.update(x.strip().strip("<>") for x in h.split() if x.strip())
        if refs:
            matches = [i for i in outs
                       if ({(i.get("rfc_message_id") or "").strip("<>"),
                            (i.get("rfc_message_id_gmail") or "").strip("<>")}
                           - {""}) & refs]
            if matches:
                return matches[-1], "references"
        tid = parsed.get("gmail_thread_id")
        if tid:
            sender = (parsed.get("sender") or "").lower()
            cands = [i for i in outs if i.get("gmail_thread_id") == tid]
            verified = []
            for c in cands:
                contact = store.get(c.get("contact") or "")
                if contact and (contact.get("email") or "").lower() == sender:
                    verified.append(c)
            pool = verified or cands
            if len(pool) == 1:
                return pool[0], "thread"
            if len(pool) > 1:
                return None, "ambiguous"
        return None, "no_match"
    finally:
        PROGRAMME.reset(token)


def _ingest_message(store, account, service, mid):
    """received -> persisted -> parsed -> correlated -> processed."""
    acct_id = account.get("id")
    s = _fresh_session(store)
    try:
        dup_q = select(EmailInboxMessage).where(
            EmailInboxMessage.provider_message_id == mid)
        if acct_id:
            dup_q = dup_q.where(EmailInboxMessage.mail_account_id == acct_id)
        else:
            dup_q = dup_q.where(EmailInboxMessage.mail_account_id.is_(None))
        if s.scalar(dup_q) is not None:
            return
        row = EmailInboxMessage(
            id=_id("inbox"), mail_account_id=acct_id,
            provider_message_id=mid, status="received", received_at=utcnow(),
            created=utcnow())
        s.add(row)
        s.commit()
        inbox_id = row.id
    except IntegrityError:
        s.rollback()
        return                          # another worker ingested it first
    finally:
        s.close()

    try:
        msg = service.users().messages().get(
            userId="me", id=mid, format="full").execute()
    except Exception as exc:
        _update_inbox(store, inbox_id, status="failed",
                      last_error=f"fetch: {type(exc).__name__}: {exc}"[:500])
        return
    parsed = _parse_message(msg)
    _update_inbox(store, inbox_id, status="parsed", **{
        k: parsed[k] for k in ("gmail_thread_id", "rfc_message_id", "in_reply_to",
                               "references", "sender", "recipients", "subject",
                               "body_text")})
    _update_inbox(store, inbox_id, classification=parsed["classification"])
    _process_parsed(store, account, inbox_id, mid, parsed)


def _process_parsed(store, account, inbox_id, mid, parsed):
    """correlate -> emit event or quarantine -> suppress bounces -> mark row.
    Shared by live ingestion and manual reprocessing of stored messages."""
    acct_id = account.get("id") if account else None
    out, method = _correlate_inbound(store, parsed, account or {})
    emit_event = out is not None and parsed["classification"] != "bounce"
    pid = None
    event_id = quarantine_id = None
    if parsed["classification"] == "bounce":
        status, corr = "quarantined", "bounce"
        reason = "bounce or delivery failure notification"
    elif out is not None:
        status, corr = "correlated", method
        reason = ""
    else:
        status, corr = "quarantined", method
        reason = {"ambiguous": "ambiguous thread match",
                  "no_match": "no matching outgoing message"}.get(method, method)

    scope_token = PROGRAMME.set(None)   # inbound pid comes from correlation,
    try:                               # never from the polling engine's scope
        with store.tx():
            s = store._session()
            pid = (out or {}).get("programme_id") or (account or {}).get("programme_id")
            if emit_event:
                ev = store.add(
                    "event", source=parsed["sender"], text=parsed["body_text"],
                    task=out.get("task") or "", contact=out.get("contact") or "",
                    thread_id=parsed.get("gmail_thread_id"),
                    in_reply_to=parsed.get("in_reply_to"),
                    references=parsed.get("references"),
                    gmail_message_id=mid,
                    auto=parsed["classification"] == "auto",
                    handled=False, simulated=False,
                    mail_account_id=acct_id, inbox_message_id=inbox_id,
                    programme_id=pid)
                event_id = ev["id"]
            else:
                q = store.add(
                    "quarantine", source=parsed["sender"],
                    text=(parsed["body_text"] or "")[:500], reason=reason,
                    task_hint="", simulated=False, mail_account_id=acct_id,
                    inbox_message_id=inbox_id, programme_id=pid)
                quarantine_id = q["id"]
            if parsed["classification"] == "bounce":
                # Hard bounce: suppress the original recipients so the system
                # never contacts them again, and audit it.
                suppressed = []
                for addr in _bounce_recipients(parsed["body_text"]):
                    dup = s.scalar(select(EmailSuppression.id).where(
                        sa.func.lower(EmailSuppression.email) == addr,
                        EmailSuppression.programme_id == pid))
                    if dup is None:
                        s.add(EmailSuppression(
                            id=_id("sup"), programme_id=pid, email=addr,
                            reason="hard_bounce", source=f"inbox:{inbox_id}",
                            created=utcnow()))
                        suppressed.append(addr)
                s.add(EmailEvent(id=_id("evt"), inbox_message_id=inbox_id,
                                 programme_id=pid, kind="bounce",
                                 detail={"sender": parsed["sender"],
                                         "suppressed": suppressed},
                                 created=utcnow()))
            row = s.get(EmailInboxMessage, inbox_id)
            row.status = "processed" if event_id else "quarantined"
            row.correlation = corr
            row.event_id = event_id
            row.quarantine_id = quarantine_id
            row.programme_id = pid or row.programme_id
            row.processed_at = utcnow()
            s.flush()
    finally:
        PROGRAMME.reset(scope_token)


def reprocess_inbox(store, inbox_id):
    """Re-run correlation + event/quarantine emission for a stored inbox
    message using its persisted parse (no Gmail refetch). Used to release
    quarantined mail after e.g. the matching outbound interaction appears.
    Returns the updated inbox row dict, or None if unknown."""
    s = _fresh_session(store)
    try:
        row = s.get(EmailInboxMessage, inbox_id)
        if row is None:
            return None
        snap = {c.name: getattr(row, c.name) for c in row.__table__.columns}
    finally:
        s.close()
    account = get_account(store, snap["mail_account_id"]) \
        if snap.get("mail_account_id") else None
    parsed = {
        "gmail_thread_id": snap.get("gmail_thread_id"),
        "rfc_message_id": snap.get("rfc_message_id"),
        "in_reply_to": snap.get("in_reply_to"),
        "references": snap.get("references"),
        "sender": snap.get("sender") or "",
        "recipients": snap.get("recipients") or [],
        "subject": snap.get("subject") or "",
        "body_text": snap.get("body_text") or "",
        "classification": snap.get("classification") or "human",
    }
    s = _fresh_session(store)
    try:
        row = s.get(EmailInboxMessage, inbox_id)
        row.attempts = (row.attempts or 0) + 1
        row.status = "processing"
        row.last_error = None
        s.commit()
    finally:
        s.close()
    _process_parsed(store, account or {}, inbox_id,
                    snap.get("provider_message_id"), parsed)
    return get_inbox(store, inbox_id)


def get_inbox(store, inbox_id):
    s = _fresh_session(store)
    try:
        row = s.get(EmailInboxMessage, inbox_id)
        if row is None:
            return None
        return {c.name: getattr(row, c.name) for c in row.__table__.columns}
    finally:
        s.close()


_BOUNCE_RCPT_RES = [
    re.compile(r"Final-Recipient:\s*rfc822;\s*<?([^\s;>]+)", re.I),
    re.compile(r"X-Failed-Recipients:\s*<?([^\s,;>]+)", re.I),
    re.compile(r"^\s*To:\s*<?([^\s,;<>]+@[^\s,;<>]+)>", re.I | re.M),
]


def _bounce_recipients(text):
    """Original recipients extracted from a delivery-status notification.
    Conservative: only structured recipient fields, never free-text addresses."""
    found = []
    for rx in _BOUNCE_RCPT_RES:
        found += rx.findall(text or "")
    out = set()
    for e in found:
        e = e.strip("<>,;.").lower()
        if "@" not in e:
            continue
        if e.split("@", 1)[0] in ("mailer-daemon", "postmaster"):
            continue
        out.add(e)
    return sorted(out)


def _update_inbox(store, inbox_id, **fields):
    s = _fresh_session(store)
    try:
        row = s.get(EmailInboxMessage, inbox_id)
        if row is not None:
            for k, v in fields.items():
                setattr(row, k, v)
            s.commit()
    finally:
        s.close()


def _sync_account(store, account):
    acct_id = account.get("id")
    state = _get_state(store, acct_id) if acct_id else None
    if state and state.next_attempt_at and state.next_attempt_at > utcnow():
        return
    try:
        service = _gmail_service_for(store, account)
        cursor = state.history_id if state else None
        try:
            ids, new_cursor = _history_ids(service, cursor)
        except SyncCursorExpired:
            ids, new_cursor = _recent_ids(service)
    except Exception as exc:
        _backoff_failure(store, account, exc)
        return
    for mid in ids:
        try:
            _ingest_message(store, account, service, mid)
        except Exception as exc:        # one bad message must not stall the cursor
            try:
                _update_inbox(store, _inbox_id_for(store, account, mid),
                              status="failed",
                              last_error=f"{type(exc).__name__}: {exc}"[:500],
                              attempts=1)
            except Exception:
                pass
    if acct_id:
        _save_state(store, acct_id, history_id=new_cursor or (state.history_id if state else None),
                    status="ok", last_sync_at=utcnow(), last_error=None,
                    next_attempt_at=None, consecutive_failures=0)
        s = _fresh_session(store)
        try:
            acct = s.get(MailAccount, acct_id)
            if acct is not None:
                acct.last_sync_at = utcnow()
                s.commit()
        finally:
            s.close()


def _inbox_id_for(store, account, mid):
    s = _fresh_session(store)
    try:
        q = select(EmailInboxMessage.id).where(
            EmailInboxMessage.provider_message_id == mid)
        if account.get("id"):
            q = q.where(EmailInboxMessage.mail_account_id == account["id"])
        else:
            q = q.where(EmailInboxMessage.mail_account_id.is_(None))
        return s.scalar(q)
    finally:
        s.close()


def sync_inbound(store):
    """Poll every connected mailbox once. Per-account cursors mean one failing
    account never blocks the others."""
    for account in _sync_accounts(store):
        try:
            _sync_account(store, account)
        except Exception as exc:
            _backoff_failure(store, account, exc)


def push_sync(store, email):
    """Handle a Gmail Pub/Sub push notification: sync just the notified
    mailbox. Returns what happened; unknown mailboxes are skipped."""
    email = (email or "").lower()
    for acct in _sync_accounts(store):
        if (acct.get("email") or "").lower() == email:
            try:
                _sync_account(store, acct)
            except Exception as exc:
                _backoff_failure(store, acct, exc)
            return {"synced": acct.get("id")}
    return {"skipped": "unknown mailbox"}


# -- Gmail push (Pub/Sub watch) -------------------------------------------------

def register_watch(store, account_id, topic_name=None):
    """users().watch on one mailbox; stores the expiration on the account row.
    Gmail requires renewal at least every 7 days — renew_watches() handles it."""
    acct = get_account(store, account_id)
    if not acct:
        return {"error": "unknown account"}
    topic = topic_name or os.environ.get("GMAIL_PUBSUB_TOPIC", "")
    if not topic:
        return {"skipped": "GMAIL_PUBSUB_TOPIC is not set"}
    service = _gmail_service_for(store, acct)
    resp = service.users().watch(userId="me", body={
        "topicName": topic, "labelIds": ["INBOX"]}).execute()
    ms = int(resp.get("expiration") or 0)
    expiration = datetime.fromtimestamp(ms / 1000, tz=timezone.utc) if ms else None
    s = _fresh_session(store)
    try:
        row = s.get(MailAccount, account_id)
        if row is not None:
            row.watch_topic = topic
            row.watch_expiration = expiration
            s.commit()
    finally:
        s.close()
    return {"account_id": account_id, "topic": topic,
            "expiration": expiration.isoformat() if expiration else None,
            "history_id": resp.get("historyId")}


def renew_watches(store, margin=timedelta(days=1)):
    """Re-register watches expiring within `margin` (Gmail expires them in
    ~7 days; daily renewal is recommended)."""
    renewed = []
    for acct in list_accounts(store):
        if acct.get("provider") != "gmail" or acct.get("status") != "connected":
            continue
        exp = acct.get("watch_expiration")
        exp_dt = None
        if exp:
            try:
                exp_dt = datetime.fromisoformat(exp)
                if exp_dt.tzinfo is None:
                    exp_dt = exp_dt.replace(tzinfo=timezone.utc)
            except ValueError:
                exp_dt = None
        if exp_dt is None or exp_dt < utcnow() + margin:
            result = register_watch(store, acct["id"])
            renewed.append({"account_id": acct["id"], **result})
    return renewed


# ---------------------------------------------------------------------------
# operator views
# ---------------------------------------------------------------------------

def list_inbox(store, programme_id=None, limit=200):
    s = _fresh_session(store)
    try:
        q = select(EmailInboxMessage).order_by(
            EmailInboxMessage.created.desc()).limit(limit)
        if programme_id is not None:
            vis = _visible_programme_ids(s, programme_id)
            q = q.where(EmailInboxMessage.programme_id.in_(vis))
        return [_inbox_dict(r) for r in s.scalars(q).all()]
    finally:
        s.close()


def list_events(store, outbox_id=None, programme_id=None, limit=200):
    s = _fresh_session(store)
    try:
        q = select(EmailEvent).order_by(EmailEvent.created.desc()).limit(limit)
        if outbox_id:
            q = q.where(EmailEvent.outbox_id == outbox_id)
        rows = s.scalars(q).all()
        vis = (_visible_programme_ids(s, programme_id)
               if programme_id is not None else None)
        return [{"id": r.id, "outbox_id": r.outbox_id,
                 "inbox_message_id": r.inbox_message_id,
                 "programme_id": r.programme_id, "kind": r.kind,
                 "detail": dict(r.detail or {}),
                 "created": r.created.isoformat() if r.created else None}
                for r in rows
                if vis is None or r.programme_id is None
                or r.programme_id in vis]
    finally:
        s.close()


def list_suppressions(store, programme_id=None):
    s = _fresh_session(store)
    try:
        q = select(EmailSuppression).order_by(EmailSuppression.created.desc())
        rows = s.scalars(q).all()
        vis = (_visible_programme_ids(s, programme_id)
               if programme_id is not None else None)
        return [{"id": r.id, "programme_id": r.programme_id, "email": r.email,
                 "reason": r.reason, "source": r.source,
                 "created": r.created.isoformat() if r.created else None}
                for r in rows
                if vis is None or r.programme_id is None
                or r.programme_id in vis]
    finally:
        s.close()


def sync_states(store):
    s = _fresh_session(store)
    try:
        rows = s.scalars(select(MailSyncState)).all()
        return [{"mail_account_id": r.mail_account_id, "history_id": r.history_id,
                 "status": r.status, "last_sync_at":
                 r.last_sync_at.isoformat() if r.last_sync_at else None,
                 "last_error": r.last_error,
                 "consecutive_failures": r.consecutive_failures} for r in rows]
    finally:
        s.close()
