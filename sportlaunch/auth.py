"""Tenancy + authentication for the web UI.

Tenants are clubs/workspaces. Users sign in with email + password
(PBKDF2-HMAC-SHA256, stdlib only); sessions are itsdangerous-signed
cookies via Starlette's SessionMiddleware. A user with role "admin" (or
tenant_id NULL) is a platform operator and sees every programme; a
"member" only sees programmes whose tenant_id matches their own — which
transitively scopes mailboxes, campaigns, outbox and inbox traffic,
since those all hang off programme_id.

CLI commands are unaffected: they run as the local operator.
"""
import base64
import hashlib
import hmac
import os
import secrets
import struct
import time
from datetime import datetime, timezone
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy import select

from .models import Tenant, User

_PBKDF2_ITERATIONS = 200_000
_SESSION_KEY_FILE = Path(os.environ.get(
    "SPORTLAUNCH_SESSION_KEY_FILE",
    Path.home() / ".config" / "sportlaunch" / "session.key"))


def utcnow():
    return datetime.now(timezone.utc)


def _id(prefix):
    return f"{prefix}-{secrets.token_hex(4)}"


def _session(store):
    return store._sessions()


# -- passwords ---------------------------------------------------------------

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt,
                                 _PBKDF2_ITERATIONS)
    return f"pbkdf2${_PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, iters, salt_hex, hash_hex = stored.split("$")
        if scheme != "pbkdf2":
            return False
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(),
                                     bytes.fromhex(salt_hex), int(iters))
        return secrets.compare_digest(digest.hex(), hash_hex)
    except Exception:
        return False


# -- tenants -----------------------------------------------------------------

def create_tenant(store, name: str) -> dict:
    s = _session(store)
    try:
        row = Tenant(id=_id("tenant"), name=name, created=utcnow())
        s.add(row)
        s.commit()
        return {"id": row.id, "name": row.name}
    finally:
        s.close()


def list_tenants(store):
    s = _session(store)
    try:
        return [{"id": r.id, "name": r.name,
                 "created": r.created.isoformat() if r.created else None}
                for r in s.scalars(select(Tenant).order_by(Tenant.created)).all()]
    finally:
        s.close()


def get_tenant(store, tenant_id):
    s = _session(store)
    try:
        r = s.get(Tenant, tenant_id)
        return {"id": r.id, "name": r.name} if r else None
    finally:
        s.close()


# -- users -------------------------------------------------------------------

KNOWN_CAPABILITIES = frozenset({
    # Programme administration is implicit for tenant members with programme access.
    "community", "sponsorship", "participants", "safeguarding", "workforce",
    "tournament", "venues", "finance", "finance_approvals", "procurement",
    "safety_evidence", "safety_signoff", "incidents", "communications",
    "operations", "recovery_approvals", "evidence_export", "agents",
    "programme_settings",
})

CAPABILITY_LABELS = {
    "community": "Community and outreach management",
    "sponsorship": "Sponsorship and grant management",
    "participants": "Participant registration management",
    "safeguarding": "Restricted safeguarding data and decisions",
    "workforce": "Workforce and volunteer management",
    "tournament": "Tournament and fixture management",
    "venues": "Venue discovery and booking management",
    "finance": "Budget, obligation and procurement finance operations",
    "finance_approvals": "Financial approvals and payment decisions",
    "procurement": "Supplier, quote, order and delivery management",
    "safety_evidence": "Safety and medical evidence verification",
    "safety_signoff": "Event safety sign-off decisions",
    "incidents": "Incident acknowledgement and resolution",
    "communications": "Mailbox routing and delivery administration",
    "operations": "Matchday operations, check-ins and broadcasts",
    "recovery_approvals": "Disruption recovery approval decisions",
    "evidence_export": "Evidence pack and public-result export",
    "agents": "Pause and resume programme agents",
    "programme_settings": "Edit programme objective, budget and mode",
}


def _user_dict(row):
    caps = row.capabilities
    if isinstance(caps, str):                      # defensive: some drivers return text
        import json
        try:
            caps = json.loads(caps)
        except ValueError:
            caps = []
    return {"id": row.id, "email": row.email, "display_name": row.display_name,
            "tenant_id": row.tenant_id, "role": row.role,
            "capabilities": list(caps or []),
            "mfa_enabled": bool(getattr(row, "mfa_secret", None)),
            "created": row.created.isoformat() if row.created else None,
            "last_login_at": row.last_login_at.isoformat()
            if row.last_login_at else None}


def create_user(store, *, email, password, display_name="", tenant_id=None,
                role="member", capabilities=None) -> dict:
    email = (email or "").strip().lower()
    if not email or "@" not in email:
        raise ValueError("a valid email is required")
    if len(password or "") < 8:
        raise ValueError("password must be at least 8 characters")
    if role not in ("admin", "member"):
        raise ValueError("role must be 'admin' or 'member'")
    if role == "member" and not tenant_id:
        raise ValueError("member users require a tenant_id (club)")
    caps = _clean_capabilities(capabilities)
    s = _session(store)
    try:
        if tenant_id is not None and s.get(Tenant, tenant_id) is None:
            raise ValueError("unknown tenant")
        if s.scalar(select(User).where(User.email == email)) is not None:
            raise ValueError(f"user {email} already exists")
        row = User(id=_id("user"), email=email,
                   password_hash=hash_password(password),
                   display_name=display_name, tenant_id=tenant_id,
                   role=role, capabilities=caps, created=utcnow())
        s.add(row)
        s.commit()
        return _user_dict(row)
    finally:
        s.close()


_UNSET = object()


def update_user(store, user_id, *, display_name=_UNSET, tenant_id=_UNSET,
                password=_UNSET, role=_UNSET, capabilities=_UNSET) -> dict:
    """Update a user's profile fields. Platform-admin operation only —
    callers must enforce that.

    Guards:
    - tenant_id, when set, must reference an existing tenant.
    - a member can never end up with a null tenant_id (that would grant
      platform-wide programme access); only admins may have tenant_id NULL.
    - role must be 'admin' or 'member'.
    - capabilities, when set, are validated against KNOWN_CAPABILITIES and
      committed in the same transaction as every other field, so a profile
      update can never leave permissions half-applied.
    """
    new_caps = (_clean_capabilities(capabilities)
                if capabilities is not _UNSET else _UNSET)
    s = _session(store)
    try:
        row = s.get(User, user_id)
        if row is None:
            raise ValueError("unknown user")
        new_role = row.role if role is _UNSET else role
        if new_role not in ("admin", "member"):
            raise ValueError("role must be 'admin' or 'member'")
        new_tenant = row.tenant_id if tenant_id is _UNSET else tenant_id
        if new_tenant is not None and s.get(Tenant, new_tenant) is None:
            raise ValueError("unknown tenant")
        if new_role == "member" and not new_tenant:
            raise ValueError("member users require a tenant_id (club)")
        if display_name is not _UNSET:
            row.display_name = display_name
        if tenant_id is not _UNSET:
            row.tenant_id = tenant_id
        if role is not _UNSET:
            row.role = role
        if password is not _UNSET:
            if len(password or "") < 8:
                raise ValueError("password must be at least 8 characters")
            row.password_hash = hash_password(password)
        if capabilities is not _UNSET:
            row.capabilities = new_caps
        s.commit()
        return _user_dict(row)
    finally:
        s.close()


def get_user(store, user_id):
    s = _session(store)
    try:
        r = s.get(User, user_id)
        return _user_dict(r) if r else None
    finally:
        s.close()


def get_user_by_email(store, email):
    s = _session(store)
    try:
        r = s.scalar(select(User).where(
            User.email == (email or "").strip().lower()))
        return _user_dict(r) if r else None
    finally:
        s.close()


def verify_login(store, email, password):
    """Returns the user dict on success (and stamps last_login_at), else None."""
    s = _session(store)
    try:
        row = s.scalar(select(User).where(
            User.email == (email or "").strip().lower()))
        if row is None or not verify_password(password or "", row.password_hash):
            return None
        row.last_login_at = utcnow()
        s.commit()
        return _user_dict(row)
    finally:
        s.close()


def _clean_capabilities(caps):
    caps = list(caps or [])
    unknown = [c for c in caps if c not in KNOWN_CAPABILITIES]
    if unknown:
        raise ValueError(f"unknown capabilities: {', '.join(unknown)}")
    return caps


def set_user_capabilities(store, user_id, capabilities) -> dict:
    """Replace a user's capability list. Platform-admin operation only —
    callers must enforce that."""
    caps = _clean_capabilities(capabilities)
    s = _session(store)
    try:
        row = s.get(User, user_id)
        if row is None:
            raise ValueError("unknown user")
        row.capabilities = caps
        s.commit()
        return _user_dict(row)
    finally:
        s.close()


def has_capability(user, capability) -> bool:
    """Admins implicitly hold every capability."""
    if not user:
        return False
    if is_admin(user):
        return True
    return capability in (user.get("capabilities") or [])


def can_view_sensitive(user) -> bool:
    """May see restricted safeguarding data: guardian contact details, DOB,
    consent evidence and safeguarding flags."""
    return has_capability(user, "safeguarding")


def list_users(store):
    s = _session(store)
    try:
        return [_user_dict(r) for r in
                s.scalars(select(User).order_by(User.created)).all()]
    finally:
        s.close()


# -- TOTP MFA (RFC 6238, stdlib only) ------------------------------------------

def generate_totp_secret() -> str:
    """New base32 TOTP seed (20 bytes -> 32 chars)."""
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _totp_at(secret_b32: str, counter: int, digits: int = 6) -> str:
    key = base64.b32decode(secret_b32 + "=" * (-len(secret_b32) % 8))
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(code % (10 ** digits)).zfill(digits)


def verify_totp(secret_b32: str, code: str, window: int = 1,
                at: float | None = None) -> bool:
    """Constant-time-ish check of a 6-digit TOTP within +/- `window` steps."""
    code = (code or "").strip().replace(" ", "")
    if not secret_b32 or not code.isdigit():
        return False
    counter = int((at if at is not None else time.time()) // 30)
    for c in range(counter - window, counter + window + 1):
        if secrets.compare_digest(_totp_at(secret_b32, c), code):
            return True
    return False


def totp_uri(email: str, secret_b32: str) -> str:
    label = f"SportLaunch:{email}"
    return ("otpauth://totp/" + label.replace("@", "%40") +
            f"?secret={secret_b32}&issuer=SportLaunch&digits=6&period=30")


def get_mfa_secret(store, user_id) -> str | None:
    s = _session(store)
    try:
        row = s.get(User, user_id)
        return row.mfa_secret if row else None
    finally:
        s.close()


def set_mfa_secret(store, user_id, secret) -> None:
    s = _session(store)
    try:
        row = s.get(User, user_id)
        if row is not None:
            row.mfa_secret = secret
            s.commit()
    finally:
        s.close()


def clear_mfa_secret(store, user_id) -> None:
    set_mfa_secret(store, user_id, None)


# -- tenancy helpers ---------------------------------------------------------

def is_admin(user):
    return bool(user) and (user.get("role") == "admin"
                           or user.get("tenant_id") is None)


def user_programmes(store, user):
    """Programmes the user may see: all for admins, own tenant's for members."""
    progs = store.find("programme")
    if is_admin(user):
        return progs
    tid = user.get("tenant_id")
    return [p for p in progs if p.get("tenant_id") == tid]


def can_access_programme(store, user, programme_id):
    if is_admin(user):
        return True
    prog = store.get(programme_id) if programme_id else None
    return bool(prog) and prog.get("tenant_id") == user.get("tenant_id")


# -- session secret ------------------------------------------------------------

def session_secret():
    """Stable signing key for session cookies: env override, else a generated
    0600 file under ~/.config/sportlaunch (never in the repo)."""
    env = os.environ.get("SPORTLAUNCH_SECRET_KEY", "")
    if env:
        return env
    if _SESSION_KEY_FILE.exists():
        return _SESSION_KEY_FILE.read_text().strip()
    _SESSION_KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_urlsafe(48)
    _SESSION_KEY_FILE.write_text(key)
    os.chmod(_SESSION_KEY_FILE, 0o600)
    return key


def bootstrap_admin(store):
    """First-run convenience: SPORTLAUNCH_ADMIN_EMAIL + _PASSWORD create a
    platform admin when no users exist yet. Idempotent."""
    email = os.environ.get("SPORTLAUNCH_ADMIN_EMAIL", "").strip().lower()
    password = os.environ.get("SPORTLAUNCH_ADMIN_PASSWORD", "")
    if not email or not password:
        return None
    s = _session(store)
    try:
        if s.scalar(select(User.id).limit(1)) is not None:
            return None                      # users already exist; don't clobber
    finally:
        s.close()
    return create_user(store, email=email, password=password,
                       display_name="Platform admin", role="admin")
