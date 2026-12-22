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
import hashlib
import os
import secrets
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

def _user_dict(row):
    return {"id": row.id, "email": row.email, "display_name": row.display_name,
            "tenant_id": row.tenant_id, "role": row.role,
            "created": row.created.isoformat() if row.created else None,
            "last_login_at": row.last_login_at.isoformat()
            if row.last_login_at else None}


def create_user(store, *, email, password, display_name="", tenant_id=None,
                role="member") -> dict:
    email = (email or "").strip().lower()
    if not email or "@" not in email:
        raise ValueError("a valid email is required")
    if len(password or "") < 8:
        raise ValueError("password must be at least 8 characters")
    if role not in ("admin", "member"):
        raise ValueError("role must be 'admin' or 'member'")
    if role == "member" and not tenant_id:
        raise ValueError("member users require a tenant_id (club)")
    s = _session(store)
    try:
        if s.scalar(select(User).where(User.email == email)) is not None:
            raise ValueError(f"user {email} already exists")
        row = User(id=_id("user"), email=email,
                   password_hash=hash_password(password),
                   display_name=display_name, tenant_id=tenant_id,
                   role=role, created=utcnow())
        s.add(row)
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


def list_users(store):
    s = _session(store)
    try:
        return [_user_dict(r) for r in
                s.scalars(select(User).order_by(User.created)).all()]
    finally:
        s.close()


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
