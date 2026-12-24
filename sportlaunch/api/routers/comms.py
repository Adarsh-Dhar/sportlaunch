"""Communications Centre v1 endpoints: mailboxes, agent routing, campaigns,
outbox, inbox, suppressions — wrapping sportlaunch.mail (same functions the
legacy UI uses)."""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from .. import deps
from ..deps import current_user, get_store, programme_for_user, scoped
from ... import auth as authn
from ... import mail as mailinfra

router = APIRouter()


@router.get("/programmes/{pid}/communications")
def communications(pid: str, user=Depends(current_user)):
    programme_for_user(pid, user)
    st = get_store()
    with scoped(pid):
        return {
            "accounts": mailinfra.list_accounts(st, programme_id=pid),
            "routes": mailinfra.list_routes(st, programme_id=pid),
            "sync_states": mailinfra.sync_states(st),
            "outbox": mailinfra.list_outbox(st, programme_id=pid, limit=300),
            "inbox": mailinfra.list_inbox(st, programme_id=pid, limit=200),
            "events": mailinfra.list_events(st, programme_id=pid, limit=200),
            "suppressions": mailinfra.list_suppressions(st, programme_id=pid),
        }


class RouteIn(BaseModel):
    agent: str
    account_id: str = ""


@router.post("/programmes/{pid}/communications/route")
def set_route(pid: str, body: RouteIn, user=Depends(current_user)):
    programme_for_user(pid, user)
    st = get_store()
    acct = body.account_id or None
    if acct:
        account = mailinfra.get_account(st, acct)
        if account is None or account.get("programme_id") not in (None, pid):
            raise HTTPException(404, f"unknown mail account {acct!r}")
    return mailinfra.set_route(st, body.agent, acct, pid)


class RetryIn(BaseModel):
    id: str


@router.post("/communications/retry")
def retry(body: RetryIn, user=Depends(current_user)):
    st = get_store()
    row = mailinfra.get_outbox(st, body.id)
    if row is None or not authn.can_access_programme(st, user, row.get("programme_id")):
        raise HTTPException(404, f"unknown outbox id {body.id!r}")
    row = mailinfra.retry_outbox(st, body.id)
    if row is None:
        raise HTTPException(404, f"unknown outbox id {body.id!r}")
    if row.get("retry_error"):
        raise HTTPException(409, row["retry_error"])
    return row


@router.post("/communications/reconcile")
def reconcile(body: RetryIn, user=Depends(current_user)):
    """Reconcile one ambiguous send without blindly resending it."""
    st = get_store()
    row = mailinfra.get_outbox(st, body.id)
    if row is None or not authn.can_access_programme(st, user, row.get("programme_id")):
        raise HTTPException(404, f"unknown outbox id {body.id!r}")
    if row.get("status") != "unknown":
        raise HTTPException(409, "only unknown delivery outcomes can be reconciled")
    mailinfra._reconcile(st, row)
    return mailinfra.get_outbox(st, body.id)


class ReprocessIn(BaseModel):
    inbox_id: str


@router.post("/communications/reprocess")
def reprocess(body: ReprocessIn, user=Depends(current_user)):
    st = get_store()
    row = mailinfra.get_inbox(st, body.inbox_id)
    if row is None or not authn.can_access_programme(st, user, row.get("programme_id")):
        raise HTTPException(404, f"unknown inbox message {body.inbox_id!r}")
    out = mailinfra.reprocess_inbox(st, body.inbox_id)
    if out is None:
        raise HTTPException(404, f"unknown inbox message {body.inbox_id!r}")
    return out


class DisconnectIn(BaseModel):
    account_id: str


@router.post("/programmes/{pid}/communications/disconnect")
def disconnect(pid: str, body: DisconnectIn, user=Depends(current_user)):
    programme_for_user(pid, user)
    st = get_store()
    acct = mailinfra.get_account(st, body.account_id)
    if acct is None or (not authn.is_admin(user) and acct.get("programme_id") != pid):
        raise HTTPException(404, f"unknown mail account {body.account_id!r}")
    out = mailinfra.disconnect_account(st, body.account_id)
    if out is None:
        raise HTTPException(404, f"unknown mail account {body.account_id!r}")
    return out


class AccountIn(BaseModel):
    account_id: str
    display_name: str | None = None
    daily_limit: int | None = None
    recipient_allowlist: list[str] | None = None


@router.post("/programmes/{pid}/communications/account")
def update_account(pid: str, body: AccountIn, user=Depends(current_user)):
    programme_for_user(pid, user)
    st = get_store()
    acct = mailinfra.get_account(st, body.account_id)
    if acct is None or (not authn.is_admin(user) and acct.get("programme_id") != pid):
        raise HTTPException(404, f"unknown mail account {body.account_id!r}")
    return mailinfra.update_account(
        st, body.account_id, display_name=body.display_name,
        daily_limit=body.daily_limit,
        recipient_allowlist=body.recipient_allowlist)


@router.get("/programmes/{pid}/communications/oauth/start")
def oauth_start(pid: str, request: Request, name: str = "",
                user=Depends(current_user)):
    """Begin hosted Gmail OAuth; returns the Google consent URL. The callback
    returns to /api/mail/oauth/callback which the frontend proxy forwards."""
    from ... import gmail
    programme_for_user(pid, user)
    redirect_uri = str(request.base_url).rstrip("/") + "/api/mail/oauth/callback"
    try:
        url = gmail.web_authorization_url(get_store(), redirect_uri,
                                          display_name=name, programme_id=pid)
    except Exception as exc:
        raise HTTPException(400, str(exc))
    return {"url": url}
