"""Minimal web UI over the same store/engine/policy the CLI uses.

Run:  DATABASE_URL=postgresql+psycopg://... python -m sportlaunch.ui --port 8000
Then open http://127.0.0.1:8000
"""
import argparse, asyncio, base64, hmac, json, os, threading, time
from contextlib import contextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.middleware.sessions import SessionMiddleware

from . import auth as authn
from . import mail as mailinfra
from .adapters import Live, Simulator
from .api import router as api_v1
from .engine import Engine
from .policy import decide
from .runtime import PROGRAMME, RT
from .store import Store

app = FastAPI(title="SportLaunch")
# Set SPORTLAUNCH_HTTPS=1 when TLS is terminated at your proxy so session
# cookies are only sent over HTTPS.
app.add_middleware(SessionMiddleware, secret_key=authn.session_secret(),
                   same_site="lax",
                   https_only=os.environ.get("SPORTLAUNCH_HTTPS", "").lower()
                   in ("1", "true", "yes"))
app.include_router(api_v1)


@app.middleware("http")
async def origin_check(request: Request, call_next):
    """CSRF defence-in-depth for cookie-authenticated writes: when a browser
    sends an Origin header it must match the Host. Requests without Origin
    (CLI, Pub/Sub push, server-to-server) are unaffected; SameSite=Lax on the
    session cookie already blocks cross-site cookie POSTs."""
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        origin = request.headers.get("origin")
        if origin:
            from urllib.parse import urlparse
            host = request.headers.get("host", "")
            allowed = {host}
            for o in os.environ.get("SPORTLAUNCH_ALLOWED_ORIGINS", "").split(","):
                o = o.strip()
                if not o:
                    continue
                allowed.add(urlparse(o).netloc if "://" in o else o)
            if urlparse(origin).netloc not in allowed:
                from fastapi.responses import JSONResponse
                return JSONResponse({"detail": "origin mismatch"}, status_code=403)
    return await call_next(request)
locks = {}
locks_guard = threading.Lock()
running = set()
_STORE = None
_bootstrapped = False


def store():
    """One shared Store: sessions are per-thread inside it."""
    global _STORE, _bootstrapped
    if _STORE is None:
        _STORE = Store()
    if not _bootstrapped:
        authn.bootstrap_admin(_STORE)
        _bootstrapped = True
    return _STORE


def current_user(request: Request):
    """The logged-in user, or 401. Sessions are signed cookies."""
    uid = request.session.get("uid")
    user = authn.get_user(store(), uid) if uid else None
    if user is None:
        raise HTTPException(401, "authentication required")
    return user


def programme_for_user(pid, user):
    """404 unless the programme exists and the user may access it."""
    if pid:
        programme_or_404(pid)
        if not authn.can_access_programme(store(), user, pid):
            raise HTTPException(404, f"unknown programme {pid!r}")
    return pid


def programme_or_404(pid):
    with scoped(None):
        rec = store().get(pid) if pid else None
    if not rec:
        raise HTTPException(404, f"unknown programme {pid!r}")
    return rec


def engine_for(programme_id):
    """Engine bound to one programme; also scopes RT for domain reads."""
    st = store()
    prog = programme_or_404(programme_id)
    live = prog.get("mode") == "live"
    return Engine(st, Live(st) if live else Simulator(st), programme_id=programme_id)


@contextmanager
def scoped(pid):
    token = PROGRAMME.set(pid)
    try:
        yield
    finally:
        PROGRAMME.reset(token)


def launch(pid, coro_factory):
    """Run engine work in a background thread; UI keeps responding."""
    with locks_guard:
        if pid in running:
            raise HTTPException(409, "engine already running for this programme")
        running.add(pid)
    def worker():
        try:
            asyncio.run(coro_factory(engine_for(pid)))
        finally:
            running.discard(pid)
    threading.Thread(target=worker, daemon=True).start()


class Start(BaseModel):
    goal: str
    budget: float = 1_000_000
    live: bool = False


class Programme(BaseModel):
    programme: str


class Decide(BaseModel):
    programme: str
    id: str
    approve: bool


class Answer(BaseModel):
    programme: str
    id: str
    text: str


class Event(BaseModel):
    programme: str
    text: str


class MailRoute(BaseModel):
    programme: str = ""
    agent: str
    account_id: str = ""


class MailRetry(BaseModel):
    id: str


class MailDisconnect(BaseModel):
    programme: str = ""
    account_id: str


class MailAccountUpdate(BaseModel):
    programme: str = ""
    account_id: str
    display_name: str | None = None
    daily_limit: int | None = None
    recipient_allowlist: list[str] | None = None


class MailReprocess(BaseModel):
    inbox_id: str


@app.get("/api/programmes")
def programmes(request: Request):
    user = current_user(request)
    with scoped(None):
        return authn.user_programmes(store(), user)


@app.get("/api/me")
def me(request: Request):
    return current_user(request)


class Login(BaseModel):
    email: str
    password: str


# -- login throttling ---------------------------------------------------------
# Per (ip, email) failure counter backed by the database (kind
# "login_throttle", a GLOBAL_KIND) so it is shared across workers and
# survives restarts: 5 failures in 5 min -> exponential lockout
# (30s, 60s, ... capped at 5 min). For public multi-worker deployments
# still front this with an edge rate limiter.
_LOGIN_WINDOW = 300
_LOGIN_MAX_FAILS = 5


def _login_key(request, email):
    ip = request.client.host if request.client else "?"
    return f"{ip}|{(email or '').strip().lower()}"


def _throttle_get(key):
    for r in store().find("login_throttle", key=key):
        return r
    return None


def _login_lockout(key):
    rec = _throttle_get(key)
    if not rec:
        return 0
    now = time.time()
    if now - (rec.get("window_start") or 0) > _LOGIN_WINDOW:
        return 0
    locked = rec.get("locked_until") or 0
    return int(locked - now) + 1 if locked > now else 0


def _login_failed(key):
    now = time.time()
    rec = _throttle_get(key)
    if rec is None or now - (rec.get("window_start") or 0) > _LOGIN_WINDOW:
        if rec is None:
            store().add("login_throttle", key=key, count=1,
                        window_start=now, locked_until=0)
        else:
            store().update(rec["id"], count=1, window_start=now,
                           locked_until=0)
        return
    count = (rec.get("count") or 0) + 1
    locked = rec.get("locked_until") or 0
    if count >= _LOGIN_MAX_FAILS and locked <= now:
        over = count - _LOGIN_MAX_FAILS
        locked = now + min(300, 30 * 2 ** over)
    store().update(rec["id"], count=count, locked_until=locked)


def _login_clear(key):
    rec = _throttle_get(key)
    if rec is not None:
        store().delete(rec["id"])


@app.post("/api/login")
def login(request: Request, body: Login):
    key = _login_key(request, body.email)
    wait = _login_lockout(key)
    if wait:
        raise HTTPException(429, f"too many failed attempts — retry in {wait}s")
    user = authn.verify_login(store(), body.email, body.password)
    if user is None:
        _login_failed(key)
        raise HTTPException(401, "invalid email or password")
    _login_clear(key)
    if authn.is_admin(user):
        # Platform admins must complete TOTP — enrol on first login.
        request.session["mfa_uid"] = user["id"]
        enrolled = bool(authn.get_mfa_secret(store(), user["id"]))
        return {"ok": True, "mfa_required": True, "mfa_enroll": not enrolled,
                "user": user}
    request.session["uid"] = user["id"]
    return {"ok": True, "user": user}


class Signup(BaseModel):
    org_name: str
    display_name: str = ""
    email: str
    password: str


# Self-serve signups get every capability except restricted safeguarding
# data; a platform admin can grant that later via /admin.
_SIGNUP_CAPABILITIES = sorted(
    c for c in authn.KNOWN_CAPABILITIES if c != "safeguarding")


@app.post("/api/signup")
def signup(request: Request, body: Signup):
    """Self-service onboarding: creates an organisation (tenant) plus a
    member account for it, then signs the user in. Disabled with
    SPORTLAUNCH_SIGNUP_DISABLED=1."""
    if os.environ.get("SPORTLAUNCH_SIGNUP_DISABLED", "").lower() in ("1", "true", "yes"):
        raise HTTPException(403, "sign-up is disabled")
    ip = request.client.host if request.client else "?"
    key = f"signup|{ip}"
    wait = _login_lockout(key)
    if wait:
        raise HTTPException(429, f"too many attempts — retry in {wait}s")
    email = (body.email or "").strip().lower()
    org = (body.org_name or "").strip()
    if not org:
        raise HTTPException(400, "organisation name is required")
    if "@" not in email:
        raise HTTPException(400, "a valid email is required")
    if len(body.password or "") < 8:
        raise HTTPException(400, "password must be at least 8 characters")
    if authn.get_user_by_email(store(), email) is not None:
        raise HTTPException(409, "an account with this email already exists")
    try:
        tenant = authn.create_tenant(store(), org)
        user = authn.create_user(
            store(), email=email, password=body.password,
            display_name=body.display_name, tenant_id=tenant["id"],
            role="member", capabilities=_SIGNUP_CAPABILITIES)
    except ValueError as exc:
        _login_failed(key)
        raise HTTPException(400, str(exc))
    _login_clear(key)
    request.session["uid"] = user["id"]
    return {"ok": True, "user": user}


def _mfa_user(request):
    """The user who passed the password step but not yet TOTP."""
    uid = request.session.get("mfa_uid")
    user = authn.get_user(store(), uid) if uid else None
    if user is None:
        raise HTTPException(401, "mfa session expired — sign in again")
    return user


class MfaCode(BaseModel):
    code: str


@app.get("/api/mfa/enroll")
def mfa_enroll(request: Request):
    """Return (and persist) the TOTP seed for the pending admin login."""
    user = _mfa_user(request)
    secret = authn.get_mfa_secret(store(), user["id"])
    if not secret:
        secret = authn.generate_totp_secret()
        authn.set_mfa_secret(store(), user["id"], secret)
    return {"otpauth_uri": authn.totp_uri(user["email"], secret),
            "secret": secret}


@app.post("/api/mfa/verify")
def mfa_verify(request: Request, body: MfaCode):
    user = _mfa_user(request)
    secret = authn.get_mfa_secret(store(), user["id"])
    if not secret:
        raise HTTPException(400, "no MFA enrolment — call /api/mfa/enroll first")
    key = f"mfa|{user['id']}"
    wait = _login_lockout(key)
    if wait:
        raise HTTPException(429, f"too many failed attempts — retry in {wait}s")
    if not authn.verify_totp(secret, body.code):
        _login_failed(key)
        raise HTTPException(401, "invalid code")
    _login_clear(key)
    request.session["uid"] = user["id"]
    request.session.pop("mfa_uid", None)
    return {"ok": True, "user": user}


@app.get("/api/mfa/status")
def mfa_status(request: Request):
    user = current_user(request)
    return {"enrolled": bool(authn.get_mfa_secret(store(), user["id"]))}


@app.post("/api/logout")
def logout(request: Request):
    request.session.clear()
    return {"ok": True}


@app.get("/api/tenants")
def tenants(request: Request):
    current_user(request)
    return authn.list_tenants(store())


def _safe(v):
    """JSON-safe copy of a store record."""
    return v


def approval_context(engine, a):
    """The evidence a human needs to decide an approval: related records, the
    expected recipient, the actual evidence sender, dates, prices and sources."""
    from .tools import domain as d
    s = engine.store
    tool_name, args = a.get("tool"), a.get("args") or {}
    ctx = {}
    if a.get("campaign"):
        camp = a["campaign"]
        ctx["campaign"] = {k: camp.get(k) for k in
                           ("recipients", "approved_recipients", "subject", "tool",
                            "max_messages", "expires_at", "approved_by",
                            "mail_account_id", "sender_email")}
    try:
        if tool_name == "verify_safety_check":
            t, c = args.get("tournament"), args.get("check")
            ctx["check"] = s.get(f"safety-{t}-{c}")
            if c == "weather":
                ctx["weather"] = _sorted([w for w in s.find("weather_check", tournament=t)],
                                         lambda r: (r.get("on_date"), r.get("retrieved_at")))
            elif c == "first_aid_cover":
                ctx["medical_coverage"] = d.check_medical_coverage(t)["data"]
            elif c == "venue_documents":
                ctx["documents"] = s.find("venue_doc", tournament=t)
            elif c == "emergency_contacts":
                ctx["contacts"] = s.find("emergency_contacts", tournament=t)
                ctx["authorised_leads"] = [c2["id"] for c2 in d._lead_contacts(t)]
        elif tool_name == "request_safety_signoff":
            t = args.get("tournament")
            ctx["checklist"] = {c: (s.get(f"safety-{t}-{c}") or {}).get("status", "not_started")
                                for c in d.CHECKS}
            ctx["derived"] = d._derived_checks(t)
            try:
                d._safety_ready(t)
                ctx["readiness"] = "ready"
            except Exception as exc:
                ctx["readiness"] = f"blocked: {exc}"
        elif tool_name == "verify_medical_credentials":
            b = s.get(args.get("booking_id") or "")
            ctx["booking"] = b
            ctx["credentials"] = s.find("medical_credential", booking=(b or {}).get("id"))
        elif tool_name == "record_medical_booking":
            ctx["provider"] = s.get(args.get("contact_id") or "")
            ctx["quotes"] = s.find("medical_quote", provider_contact=args.get("contact_id"),
                                   on_date=args.get("on_date"))
        elif tool_name == "mark_booking_confirmed":
            b = s.get(args.get("booking_id") or "")
            ctx["booking"] = b
            v = s.get((b or {}).get("venue") or "")
            ctx["venue"] = {k: v.get(k) for k in ("id", "name", "contact")} if v else None
            req = s.get((b or {}).get("request_interaction") or "")
            ctx["booking_request"] = req
            ev = s.get(args.get("evidence_id") or "")
            ctx["evidence_reply"] = {k: ev.get(k) for k in ("id", "source", "text", "contact")} if ev else None
        elif tool_name in ("approve_participant", "verify_participant_age", "verify_guardian_consent"):
            p = s.get(args.get("participant_id") or "")
            ctx["participant"] = {k: p.get(k) for k in
                                  ("id", "team", "tournament", "consent", "approved", "age_check")}
            if tool_name == "verify_guardian_consent":
                ev = s.get(args.get("evidence_id") or "")
                ctx["evidence_reply"] = {k: ev.get(k) for k in ("id", "source", "text", "contact")} if ev else None
        elif tool_name == "verify_venue_documents":
            ctx["documents"] = [s.get(i) for i in args.get("document_ids") or []]
        elif tool_name == "designate_event_lead":
            ctx["contact"] = s.get(args.get("contact_id") or "")
            ctx["tournament"] = args.get("tournament")
        elif tool_name == "acknowledge_incident":
            ctx["incident"] = s.get(args.get("incident_id") or "")
        elif tool_name == "record_weather_decision":
            ctx["forecast"] = _sorted([w for w in s.find("weather_check", tournament=args.get("tournament"),
                                                        on_date=args.get("on_date"))],
                                      lambda r: r.get("retrieved_at"))
    except Exception as exc:
        ctx["context_error"] = str(exc)
    return ctx


def _sorted(items, key):
    return sorted((i for i in items if i), key=key)


@app.get("/api/state")
def state(request: Request, programme: str):
    user = current_user(request)
    programme_for_user(programme, user)
    engine = engine_for(programme)             # sets RT.store/adapter for domain reads
    st = engine.store
    with scoped(programme):
        def rows(kind, n=500):
            return st.find(kind)[:n]
        approvals = []
        for a in rows("approval"):
            item = dict(a)
            item["context"] = approval_context(engine, a)
            approvals.append(item)
        return {
            "running": programme in running,
            "programme": st.find("programme"),
            "tasks": rows("task"),
            "approvals": approvals,
            "questions": rows("question"),
            "interactions": rows("interaction"),
            "audit": rows("audit", 200),
        }


@app.post("/api/start")
def start(request: Request, body: Start):
    user = current_user(request)
    if not (os.environ.get("GOOGLE_API_KEY") or os.environ.get("GOOGLE_GENAI_USE_VERTEXAI")):
        raise HTTPException(400, "Set GOOGLE_API_KEY first")
    tenant_id = None if authn.is_admin(user) else user.get("tenant_id")
    key = f"new:{body.goal[:40]}"
    with locks_guard:
        if key in running:
            raise HTTPException(409, "a programme with this goal is already starting")
        running.add(key)
    def worker():
        try:
            st = store()
            adapter = Live(st) if body.live else Simulator(st)
            asyncio.run(Engine(st, adapter).start(body.goal, body.budget,
                                                  tenant_id=tenant_id))
        finally:
            running.discard(key)
    threading.Thread(target=worker, daemon=True).start()
    return {"ok": True}


@app.post("/api/resume")
def resume(request: Request, body: Programme):
    user = current_user(request)
    if not (os.environ.get("GOOGLE_API_KEY") or os.environ.get("GOOGLE_GENAI_USE_VERTEXAI")):
        raise HTTPException(400, "Set GOOGLE_API_KEY first")
    programme_for_user(body.programme, user)
    async def go(engine):
        await engine.run()
    launch(body.programme, lambda e: go(e))
    return {"ok": True}


@app.post("/api/decide")
def approve_or_reject(request: Request, body: Decide):
    user = current_user(request)
    programme_for_user(body.programme, user)
    with scoped(body.programme):
        engine_for(body.programme)      # sets RT.store/adapter for decide()
        try:
            result = decide(body.id, body.approve)
        except Exception as exc:
            raise HTTPException(400, str(exc))
    return {"ok": True, "result": result}


@app.post("/api/answer")
def answer(request: Request, body: Answer):
    user = current_user(request)
    programme_for_user(body.programme, user)
    with scoped(body.programme):
        st = store()
        q = st.update(body.id, answer=body.text)
        task = st.get(q["task"]) if q["task"] else None
        if task:
            st.update(task["id"], status="pending", attempts=0,
                      notes=task["notes"] + [f"{q['text']} -> {body.text}"])
        else:
            st.add("event", source="human", text=f"{q['text']} -> {body.text}",
                   task="", handled=False, simulated=True)
    return {"ok": True}


@app.get("/api/mail")
def mail_state(request: Request, programme: str = ""):
    """Mailbox fleet, agent routing, outbox, inbox and suppressions."""
    user = current_user(request)
    if not authn.is_admin(user) and not programme:
        raise HTTPException(400, "members must select a programme")
    pid = programme or None
    programme_for_user(pid, user)
    with scoped(pid):
        st = store()
        return {
            "accounts": mailinfra.list_accounts(st, programme_id=pid),
            "routes": mailinfra.list_routes(st, programme_id=pid),
            "sync_states": mailinfra.sync_states(st),
            "outbox": mailinfra.list_outbox(st, programme_id=pid, limit=300),
            "inbox": mailinfra.list_inbox(st, programme_id=pid, limit=200),
            "events": mailinfra.list_events(st, programme_id=pid, limit=200),
            "suppressions": mailinfra.list_suppressions(st, programme_id=pid),
        }


@app.post("/api/mail/route")
def mail_route(request: Request, body: MailRoute):
    user = current_user(request)
    pid = body.programme or None
    if not authn.is_admin(user):
        if not pid:
            raise HTTPException(403, "members must scope routes to a programme")
        programme_for_user(pid, user)
    else:
        programme_or_404(pid) if pid else None
    acct = body.account_id or None
    if acct:
        account = mailinfra.get_account(store(), acct)
        if account is None:
            raise HTTPException(404, f"unknown mail account {acct!r}")
        # members may only route to global or own-programme mailboxes
        if not authn.is_admin(user) and \
                account.get("programme_id") not in (None, pid):
            raise HTTPException(404, f"unknown mail account {acct!r}")
    return mailinfra.set_route(store(), body.agent, acct, pid)


@app.post("/api/mail/retry")
def mail_retry(request: Request, body: MailRetry):
    user = current_user(request)
    row = mailinfra.get_outbox(store(), body.id)
    if row is None:
        raise HTTPException(404, f"unknown outbox id {body.id!r}")
    if not authn.can_access_programme(store(), user, row.get("programme_id")):
        raise HTTPException(404, f"unknown outbox id {body.id!r}")
    row = mailinfra.retry_outbox(store(), body.id)
    if row is None:
        raise HTTPException(404, f"unknown outbox id {body.id!r}")
    return row


def _mail_account_scoped(account_id, pid, user):
    """Fetch an account the user may manage. Admins: any account. Members:
    only accounts attached to the programme they are viewing."""
    acct = mailinfra.get_account(store(), account_id)
    if acct is None:
        raise HTTPException(404, f"unknown mail account {account_id!r}")
    if authn.is_admin(user):
        return acct
    if not pid or acct.get("programme_id") != pid:
        raise HTTPException(404, f"unknown mail account {account_id!r}")
    return acct


@app.post("/api/mail/disconnect")
def mail_disconnect(request: Request, body: MailDisconnect):
    user = current_user(request)
    pid = body.programme or None
    if pid:
        programme_for_user(pid, user)
    _mail_account_scoped(body.account_id, pid, user)
    acct = mailinfra.disconnect_account(store(), body.account_id)
    if acct is None:
        raise HTTPException(404, f"unknown mail account {body.account_id!r}")
    return acct


@app.post("/api/mail/account")
def mail_account_update(request: Request, body: MailAccountUpdate):
    user = current_user(request)
    pid = body.programme or None
    if pid:
        programme_for_user(pid, user)
    _mail_account_scoped(body.account_id, pid, user)
    acct = mailinfra.update_account(
        store(), body.account_id, display_name=body.display_name,
        daily_limit=body.daily_limit,
        recipient_allowlist=body.recipient_allowlist)
    return acct


@app.post("/api/mail/reprocess")
def mail_reprocess(request: Request, body: MailReprocess):
    """Re-run correlation on a stored inbox message — releases quarantined
    mail once the matching outbound interaction exists."""
    user = current_user(request)
    row = mailinfra.get_inbox(store(), body.inbox_id)
    if row is None or not authn.can_access_programme(
            store(), user, row.get("programme_id")):
        raise HTTPException(404, f"unknown inbox message {body.inbox_id!r}")
    out = mailinfra.reprocess_inbox(store(), body.inbox_id)
    if out is None:
        raise HTTPException(404, f"unknown inbox message {body.inbox_id!r}")
    return out


@app.post("/api/mail/push")
async def mail_push(request: Request, token: str = ""):
    """Gmail Pub/Sub push receiver. Point a Pub/Sub *push* subscription at
    ``https://<host>/api/mail/push?token=$GMAIL_PUBSUB_PUSH_TOKEN`` — the
    endpoint is inert until that env var is set, and the token is required
    on every call (Pub/Sub cannot carry a login session)."""
    expected = os.environ.get("GMAIL_PUBSUB_PUSH_TOKEN", "")
    if not expected or not hmac.compare_digest(token, expected):
        raise HTTPException(403, "push receiver disabled or bad token")
    try:
        body = await request.json()
        data = body.get("message", {}).get("data", "")
        payload = json.loads(base64.urlsafe_b64decode(data + "=="))
    except Exception:
        raise HTTPException(400, "malformed push payload")
    return mailinfra.push_sync(store(), payload.get("emailAddress") or "")


@app.get("/api/mail/oauth/start")
def mail_oauth_start(request: Request, programme: str = "", name: str = ""):
    """Begin the hosted Gmail OAuth flow; returns the Google consent URL."""
    from . import gmail
    user = current_user(request)
    pid = programme or None
    if authn.is_admin(user):
        programme_or_404(pid) if pid else None
    else:
        # members must attach the mailbox to a programme they own
        if not pid:
            raise HTTPException(400, "members must select a programme")
        programme_for_user(pid, user)
    redirect_uri = str(request.base_url).rstrip("/") + "/api/mail/oauth/callback"
    try:
        url = gmail.web_authorization_url(store(), redirect_uri,
                                          display_name=name,
                                          programme_id=pid)
    except Exception as exc:
        raise HTTPException(400, str(exc))
    return {"url": url}


@app.get("/api/mail/oauth/callback")
def mail_oauth_callback(code: str = "", state: str = "", error: str = ""):
    if error:
        return HTMLResponse(f"<h3>Gmail authorisation failed: {error}</h3>",
                            status_code=400)
    from . import gmail
    try:
        acct = gmail.web_exchange(store(), code, state)
    except Exception as exc:
        return HTMLResponse(f"<h3>Gmail authorisation failed: {exc}</h3>",
                            status_code=400)
    return RedirectResponse("/", status_code=303)


@app.post("/api/event")
def event(request: Request, body: Event):
    user = current_user(request)
    programme_for_user(body.programme, user)
    with scoped(body.programme):
        store().add("event", source="human", text=body.text,
                    task="", handled=False, simulated=True)
    return {"ok": True}


PAGE = """<!doctype html><meta charset=utf-8><title>SportLaunch</title>
<style>
body{font:14px/1.4 -apple-system,monospace;margin:16px;max-width:1100px}
table{border-collapse:collapse;width:100%;margin:8px 0 20px}
td,th{border:1px solid #ccc;padding:4px 8px;text-align:left;vertical-align:top}
th{background:#f0f0f0} pre{white-space:pre-wrap;font-size:12px;max-width:520px}
button{cursor:pointer} .pend{background:#fff3cd}.done{background:#d4edda}
.failed,.blocked{background:#f8d7da}.needs_approval{background:#cce5ff}
input,textarea{width:100%;box-sizing:border-box} section{margin-bottom:24px}
h2{border-bottom:1px solid #ccc}
</style>
<h1>SportLaunch</h1>
<div id=who style="margin-bottom:12px"></div>
<section id=login style="display:none;max-width:22em">
<h2>Sign in</h2>
<input id=lemail type=email placeholder="email" autocomplete=username>
<input id=lpass type=password placeholder="password" autocomplete=current-password>
<button onclick="doLogin()">Sign in</button>
<div id=loginerr style="color:#a00"></div>
<div id=mfafield style="display:none;margin-top:12px">
<h2>Two-factor</h2>
<div id=mfainfo style="font-size:12px;word-break:break-all"></div>
<input id=mfacode placeholder="6-digit code" inputmode="numeric" autocomplete="one-time-code">
<button onclick="doMfa()">Verify</button>
<div id=mfaerr style="color:#a00"></div></div></section>
<div id=app style="display:none">
<div>Programme: <select id=prog></select>
<button onclick="startRun('resume')">Resume</button>
<span id=running></span></div>
<section><h2>New programme</h2>
<input id=goal placeholder="Goal..." style="width:70%">
<input id=budget type=number value=1000000 style="width:10em">
<button onclick="startRun('start')">Start</button></section>
<section><h2>Approvals</h2><div id=approvals></div></section>
<section><h2>Questions</h2><div id=questions></div></section>
<section><h2>Tasks</h2><div id=tasks></div></section>
<section><h2>Interactions</h2><div id=interactions></div></section>
<section><h2>Audit log</h2><div id=audit></div></section>
<section><h2>Mail</h2>
<div><button onclick="connectMail()">Connect Gmail mailbox</button>
Route: agent <input id=routeagent placeholder="venue" style="width:8em">
account <input id=routeacct placeholder="mail-..." style="width:10em">
<button onclick="setRoute()">Set route</button></div>
<div id=mail></div></section>
<section><h2>Inject event</h2>
<input id=eventtext placeholder='e.g. "Demo Coach A has cancelled"'>
<button onclick="post('/api/event',{programme:prog.value,text:eventtext.value})">Send</button></section>
</div>
<script>
const prog=document.getElementById('prog');let cur='';
const esc=s=>String(s??'').replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));
const j=(o)=>JSON.stringify(o,null,1);
async function api(path,body){const r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});const t=await r.text();if(!r.ok)alert(t);return t}
async function post(path,body){await api(path,body);refresh()}
async function startRun(kind){
 if(kind=='start')await api('/api/start',{goal:goal.value,budget:+budget.value});
 else await api('/api/resume',{programme:prog.value}); refresh();}
async function refresh(){
 if(!prog.value)return;
 const s=await (await fetch('/api/state?programme='+prog.value)).json();
 running.textContent=s.running?' — engine running…':'';
 approvals.innerHTML='<table><tr><th>id</th><th>tier</th><th>tool</th><th>args</th><th>context / evidence</th><th>agent/task</th><th></th></tr>'+
  s.approvals.filter(a=>a.decision=='pending').map(a=>`<tr class=pend><td>${a.id}</td><td>R${a.tier}</td><td>${esc(a.tool)}</td><td><pre>${esc(j(a.args))}</pre></td><td><pre>${esc(j(a.context||{}))}</pre></td><td>${esc(a.agent)}<br>${esc(a.task)}</td><td><button onclick="post('/api/decide',{programme:prog.value,id:'${a.id}',approve:true})">Approve</button> <button onclick="post('/api/decide',{programme:prog.value,id:'${a.id}',approve:false})">Reject</button></td></tr>`).join('')+'</table>';
 questions.innerHTML='<table><tr><th>question</th><th>answer</th><th></th></tr>'+
  s.questions.map(q=>`<tr><td>${esc(q.text)}<br><small>${esc(q.id)}</small></td><td><input id="ans-${q.id}" value="${esc(q.answer||'')}"></td><td><button onclick="post('/api/answer',{programme:prog.value,id:'${q.id}',text:document.getElementById('ans-${q.id}').value)})">Save</button></td></tr>`).join('')+'</table>';
 tasks.innerHTML='<table><tr><th>agent</th><th>status</th><th>objective</th><th>summary</th></tr>'+
  s.tasks.map(t=>`<tr class=${t.status}><td>${esc(t.agent)}</td><td>${t.status}</td><td>${esc(t.objective)}</td><td><pre>${esc(t.summary||'')}</pre>${(t.notes||[]).slice(-2).map(n=>'<pre>'+esc(n)+'</pre>').join('')}</td></tr>`).join('')+'</table>';
 interactions.innerHTML='<table><tr><th>dir</th><th>from</th><th>text</th><th>task</th></tr>'+
  s.interactions.slice(-50).reverse().map(i=>`<tr><td>${i.direction}</td><td>${esc(i.source)}</td><td>${esc(i.text)}</td><td>${esc(i.task)}</td></tr>`).join('')+'</table>';
 audit.innerHTML='<table><tr><th>time</th><th>agent</th><th>tool</th><th>status</th></tr>'+
  s.audit.slice(-100).reverse().map(a=>`<tr><td>${esc(a.created)}</td><td>${esc(a.agent)}</td><td>${esc(a.tool)}</td><td>${a.result.status}</td></tr>`).join('')+'</table>';
 const m=await (await fetch('/api/mail?programme='+prog.value)).json();
 mail.innerHTML=
  '<h3>Mailboxes</h3><table><tr><th>email</th><th>name</th><th>status</th><th>programme</th><th>last sync</th><th></th></tr>'+
  (m.accounts||[]).map(a=>`<tr><td>${esc(a.email)}</td><td>${esc(a.display_name)}</td><td>${esc(a.status)}</td><td>${esc(a.programme_id||'global')}</td><td>${esc(a.last_sync_at||'')}</td><td>${a.status=='connected'?`<button onclick="if(confirm('Disconnect ${esc(a.email)}? History is kept.'))post('/api/mail/disconnect',{programme:prog.value,account_id:'${a.id}'})">Disconnect</button>`:''}</td></tr>`).join('')+'</table>'+
  '<h3>Routes</h3><table><tr><th>agent</th><th>programme</th><th>mailbox</th></tr>'+
  (m.routes||[]).map(r=>`<tr><td>${esc(r.agent)}</td><td>${esc(r.programme_id||'global')}</td><td>${esc(r.email||r.mail_account_id)}</td></tr>`).join('')+'</table>'+
  '<h3>Outbox</h3><table><tr><th>to</th><th>subject</th><th>status</th><th>attempts</th><th>sender</th><th>error</th><th></th></tr>'+
  (m.outbox||[]).slice(0,50).map(o=>`<tr class=${o.status=='sent'?'done':o.status=='delivery_failed'?'failed':''}><td>${esc(o.recipient)}</td><td>${esc(o.subject)}</td><td>${esc(o.status)}</td><td>${o.attempts}</td><td>${esc((m.accounts.find(a=>a.id==o.mail_account_id)||{}).email||'')}</td><td><small>${esc(o.last_error||'')}</small></td><td>${['delivery_failed','unknown'].includes(o.status)?`<button onclick="post('/api/mail/retry',{id:'${o.id}'})">Retry</button>`:''}</td></tr>`).join('')+'</table>'+
  '<h3>Inbox</h3><table><tr><th>from</th><th>subject</th><th>class</th><th>status</th><th>correlation</th><th></th></tr>'+
  (m.inbox||[]).slice(0,30).map(i=>`<tr><td>${esc(i.sender)}</td><td>${esc(i.subject)}</td><td>${esc(i.classification)}</td><td>${esc(i.status)}</td><td>${esc(i.correlation||'')}</td><td>${['quarantined','failed'].includes(i.status)?`<button onclick="post('/api/mail/reprocess',{inbox_id:'${i.id}'})">Reprocess</button>`:''}</td></tr>`).join('')+'</table>'+
  '<h3>Suppressions</h3><table><tr><th>email</th><th>reason</th></tr>'+
  (m.suppressions||[]).map(x=>`<tr><td>${esc(x.email)}</td><td>${esc(x.reason)}</td></tr>`).join('')+'</table>';
}
async function connectMail(){
 const r=await (await fetch('/api/mail/oauth/start?programme='+prog.value+'&name=')).json();
 if(r.url)window.location=r.url;else alert(JSON.stringify(r));
}
async function setRoute(){
 await post('/api/mail/route',{programme:prog.value,agent:routeagent.value,account_id:routeacct.value});
}
async function doLogin(){
 loginerr.textContent='';
 const r=await fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},
  body:JSON.stringify({email:lemail.value,password:lpass.value})});
 if(!r.ok){loginerr.textContent=(await r.json()).detail||'login failed';return}
 const d=await r.json();
 if(d.mfa_required){
  mfafield.style.display='';
  if(d.mfa_enroll){
   const e=await (await fetch('/api/mfa/enroll')).json();
   mfainfo.innerHTML='First-time setup — add this to your authenticator app:<br><code>'+esc(e.otpauth_uri)+'</code><br>secret: <code>'+esc(e.secret)+'</code>';
  }else mfainfo.textContent='Enter the 6-digit code from your authenticator app.';
  return;
 }
 login.style.display='none';app.style.display='';init();
}
async function doMfa(){
 const r=await fetch('/api/mfa/verify',{method:'POST',headers:{'Content-Type':'application/json'},
  body:JSON.stringify({code:mfacode.value})});
 if(r.ok){login.style.display='none';app.style.display='';init();}
 else mfaerr.textContent=(await r.json()).detail||'verification failed';
}
async function doLogout(){await post('/api/logout',{});location.reload()}
async function init(){
 const me=await fetch('/api/me');
 if(me.status==401){login.style.display='';return}
 const u=await me.json();
 who.innerHTML=`Signed in as <b>${esc(u.email)}</b> (${esc(u.role)}${u.tenant_id?' · '+esc(u.tenant_id):' · platform'}) — <a href=# onclick="doLogout();return false">sign out</a>`;
 app.style.display='';
 const ps=await (await fetch('/api/programmes')).json();
 prog.innerHTML=ps.map(p=>`<option value="${p.id}" ${p.id==cur?'selected':''}>${esc(p.id)} — ${esc((p.goal||'').slice(0,50))}</option>`).join('');
 if(!prog.value&&ps.length)prog.selectedIndex=0;
 cur=prog.value; refresh(); setInterval(refresh,3000);
 prog.onchange=()=>{cur=prog.value;refresh()};
}
init();
</script>"""


@app.get("/", response_class=HTMLResponse)
def index():
    return PAGE


# -- Built React frontend ------------------------------------------------------
# `npm run build` in frontend/ emits frontend/dist; serve it at /app so the
# new UI and the legacy operator page coexist on one origin (shared cookies).
import os as _os

_FRONTEND_DIST = _os.path.join(
    _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "frontend", "dist"
)
if _os.path.isdir(_os.path.join(_FRONTEND_DIST, "assets")):
    from starlette.responses import FileResponse

    app.mount(
        "/app/assets",
        StaticFiles(directory=_os.path.join(_FRONTEND_DIST, "assets")),
        name="frontend-assets",
    )

    @app.get("/app", response_class=HTMLResponse)
    @app.get("/app/{_path:path}", response_class=HTMLResponse)
    def frontend_index(_path: str = ""):
        return FileResponse(_os.path.join(_FRONTEND_DIST, "index.html"))

    @app.get("/dashboard")
    def legacy_redirect():
        return RedirectResponse("/app", status_code=303)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--host", default="127.0.0.1",
                   help="bind address (localhost only unless SPORTLAUNCH_ALLOW_REMOTE=1)")
    args = p.parse_args()
    if args.host not in ("127.0.0.1", "localhost", "::1") \
            and os.environ.get("SPORTLAUNCH_ALLOW_REMOTE") != "1":
        p.error("Refusing to expose SportLaunch beyond localhost. "
                "Set SPORTLAUNCH_ALLOW_REMOTE=1 to override (not recommended for the MVP).")
    import uvicorn
    uvicorn.run(app, host=args.host, port=args.port)
