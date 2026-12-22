"""Gmail API OAuth 2.0. Tokens live outside the repo; never commit them.

Two credential layouts are supported:

- Legacy single mailbox: ``GMAIL_TOKEN_PATH`` (default
  ``~/.config/sportlaunch/gmail_token.json``), used by ``gmail-auth`` and by
  accounts whose ``credential_path`` is NULL.
- Multi-mailbox: one token file per ``mail_accounts`` row under
  ``~/.config/sportlaunch/mail/<account-id>.json`` (mode 0600). When
  ``SPORTLAUNCH_CREDENTIAL_KEY`` is set the file contents are Fernet-encrypted;
  generate a key with::

      python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
"""
import json, os, urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCOPES = [
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/gmail.readonly",
]

TOKEN_PATH = Path(os.environ.get("GMAIL_TOKEN_PATH", Path.home() / ".config" / "sportlaunch" / "gmail_token.json"))
MAIL_DIR = Path(os.environ.get("SPORTLAUNCH_MAIL_DIR", Path.home() / ".config" / "sportlaunch" / "mail"))
CLIENT_SECRET_PATH = os.environ.get("GMAIL_CLIENT_SECRET_FILE", "")

ENC_PREFIX = "enc:"


def _flow():
    from google_auth_oauthlib.flow import InstalledAppFlow
    if not CLIENT_SECRET_PATH or not Path(CLIENT_SECRET_PATH).exists():
        raise RuntimeError("Set GMAIL_CLIENT_SECRET_FILE to the OAuth client JSON downloaded from Google Cloud.")
    return InstalledAppFlow.from_client_secrets_file(CLIENT_SECRET_PATH, SCOPES)


# -- credential file encryption ----------------------------------------------

def _fernet():
    key = os.environ.get("SPORTLAUNCH_CREDENTIAL_KEY", "")
    if not key:
        return None
    from cryptography.fernet import Fernet
    return Fernet(key.encode() if isinstance(key, str) else key)


def _write_secret(path: Path, payload: str):
    """Write token material with 0600 perms, Fernet-encrypted when a key is set."""
    f = _fernet()
    if f is not None:
        payload = ENC_PREFIX + f.encrypt(payload.encode()).decode()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(payload)
    os.chmod(path, 0o600)


def _read_secret(path: Path) -> str:
    raw = Path(path).read_text()
    if raw.startswith(ENC_PREFIX):
        f = _fernet()
        if f is None:
            raise RuntimeError("Credential file is encrypted but SPORTLAUNCH_CREDENTIAL_KEY is not set.")
        return f.decrypt(raw[len(ENC_PREFIX):].encode()).decode()
    return raw


# -- legacy single-account flow (unchanged behaviour) -------------------------

def start_gmail_oauth(port: int = 0) -> str:
    """Begin authorisation; returns the URL the human must open."""
    return _flow().authorization_url(prompt="consent", access_type="offline",
                                      include_granted_scopes=True)[0]


def complete_gmail_oauth(port: int = 0) -> dict:
    """Finish authorisation (run after the human approves) and store tokens."""
    flow = _flow()
    creds = flow.run_local_server(port=port, prompt="consent",
                                  authorization_prompt_message="Open this URL to authorise SportLaunch:")
    TOKEN_PATH.parent.mkdir(parents=True, exist_ok=True)
    _write_secret(TOKEN_PATH, creds.to_json())
    return get_gmail_connection()


def _credentials(path=None):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    token_path = Path(path) if path else TOKEN_PATH
    if not token_path.exists():
        raise RuntimeError("Gmail is not authorised. Run `python -m sportlaunch gmail-auth` first.")
    creds = Credentials.from_authorized_user_info(json.loads(_read_secret(token_path)), SCOPES)
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        _write_secret(token_path, creds.to_json())
    if not creds.valid:
        raise RuntimeError("Gmail token is invalid; re-run `python -m sportlaunch gmail-auth`.")
    return creds


def refresh_gmail_token() -> dict:
    """Force a token refresh and report connection status."""
    _credentials()
    return get_gmail_connection()


def get_gmail_connection() -> dict:
    """Check whether a Gmail account is connected."""
    try:
        creds = _credentials()
        from googleapiclient.discovery import build
        service = build("gmail", "v1", credentials=creds, cache_discovery=False)
        profile = service.users().getProfile(userId="me").execute()
        return {"connected": True, "email": profile.get("emailAddress"), "history_id": profile.get("historyId")}
    except Exception as exc:
        return {"connected": False, "error": str(exc)}


def disconnect_gmail() -> dict:
    """Revoke the stored authorisation and delete the local token."""
    try:
        creds = _credentials()
        import requests
        requests.post("https://oauth2.googleapis.com/revoke",
                      params={"token": creds.token}, timeout=15)
    except Exception:
        pass
    if TOKEN_PATH.exists():
        TOKEN_PATH.unlink()
    return {"connected": False}


def build_service(path=None):
    """An authorised Gmail API service, refreshing the token when needed."""
    from googleapiclient.discovery import build
    return build("gmail", "v1", credentials=_credentials(path), cache_discovery=False)


# -- multi-mailbox accounts ---------------------------------------------------

def credential_path_for(account_id: str) -> Path:
    return MAIL_DIR / f"{account_id}.json"


def build_service_for_account(account) -> object:
    """Gmail service for a mail_accounts row (dict or ORM object)."""
    cred_path = getattr(account, "credential_path", None) or \
        (account.get("credential_path") if isinstance(account, dict) else None)
    if not cred_path:
        cred_path = str(credential_path_for(account_id_of(account)))
    return build_service(path=cred_path)


def account_id_of(account) -> str:
    return getattr(account, "id", None) or (account.get("id") if isinstance(account, dict) else "")


def connect_account(store, display_name: str = "", programme_id: str | None = None) -> dict:
    """Run the installed-app OAuth flow for one additional mailbox and register
    it as a mail_accounts row. Returns the account dict."""
    from . import mail as _mail  # deferred: mail imports gmail lazily too
    creds = _flow().run_local_server(
        port=0, prompt="select_account consent",
        authorization_prompt_message="Open this URL to authorise this SportLaunch mailbox:")
    service = _service_from_creds(creds)
    profile = service.users().getProfile(userId="me").execute()
    email = (profile.get("emailAddress") or "").lower()
    if not email:
        raise RuntimeError("Google did not return a mailbox address for these credentials.")
    account_id = _mail.register_account(
        store, email=email, display_name=display_name or email,
        credential_blob=creds.to_json(), granted_scopes=list(creds.scopes or SCOPES),
        programme_id=programme_id)
    return _mail.get_account(store, account_id)


def _service_from_creds(creds):
    from googleapiclient.discovery import build
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def revoke_account(account) -> dict:
    """Revoke the grant and remove local token material for one account."""
    cred_path = getattr(account, "credential_path", None) or \
        (account.get("credential_path") if isinstance(account, dict) else None)
    path = Path(cred_path) if cred_path else credential_path_for(account_id_of(account))
    try:
        if path.exists():
            creds = _credentials(path=path)
            import requests
            requests.post("https://oauth2.googleapis.com/revoke",
                          params={"token": creds.token}, timeout=15)
    except Exception:
        pass
    try:
        if path.exists():
            path.unlink()
    except OSError:
        pass
    return {"revoked": True}


# -- web-server OAuth flow (hosted UI) -----------------------------------------
#
# The client secret JSON must be a *web* application client whose
# redirect_uris include <ui-base>/api/mail/oauth/callback. State is a
# single-use, expiring record so callbacks cannot be forged or replayed.

OAUTH_STATE_TTL = timedelta(minutes=10)

# Optional separate client for the hosted (web) flow. Falls back to
# GMAIL_CLIENT_SECRET_FILE, which also works when SportLaunch is served on
# localhost (Desktop clients allow loopback redirects).
WEB_CLIENT_SECRET_PATH = os.environ.get("GMAIL_CLIENT_SECRET_WEB_FILE", "")


def _client_file():
    path = WEB_CLIENT_SECRET_PATH or CLIENT_SECRET_PATH
    if not path or not Path(path).exists():
        raise RuntimeError("Set GMAIL_CLIENT_SECRET_FILE to the OAuth client JSON downloaded from Google Cloud.")
    return path


def _client_kind(path):
    try:
        data = json.loads(Path(path).read_text())
    except Exception:
        return None
    if "web" in data:
        return "web"
    if "installed" in data:
        return "installed"
    return None


def _web_flow(redirect_uri):
    from google_auth_oauthlib.flow import Flow
    path = _client_file()
    kind = _client_kind(path)
    host = (urllib.parse.urlparse(redirect_uri).hostname or "").lower()
    loopback = host in ("localhost", "127.0.0.1", "::1")
    if kind == "installed" and not loopback:
        raise RuntimeError(
            "The configured OAuth client is a Desktop (installed) app, which "
            "Google only allows to redirect to localhost. Either serve "
            "SportLaunch on localhost, or create a Web application client in "
            "Google Cloud Console (redirect URI: <ui-url>/api/mail/oauth/callback) "
            "and set GMAIL_CLIENT_SECRET_WEB_FILE to its JSON.")
    if kind is None:
        raise RuntimeError("OAuth client file is not a Google client secrets JSON "
                           "(expected a top-level 'web' or 'installed' key).")
    return Flow.from_client_secrets_file(path, SCOPES, redirect_uri=redirect_uri)


def web_authorization_url(store, redirect_uri: str, display_name: str = "",
                          programme_id: str | None = None) -> str:
    """Begin a web OAuth flow; returns the Google consent URL. The state is
    stored server-side (single use, 10-minute expiry)."""
    flow = _web_flow(redirect_uri)
    url, state = flow.authorization_url(prompt="select_account consent",
                                        access_type="offline",
                                        include_granted_scopes=True)
    now = datetime.now(timezone.utc)
    store.add("oauth_state", state=state, redirect_uri=redirect_uri,
              display_name=display_name, programme_id=programme_id,
              used=False, created=now.isoformat(timespec="seconds"),
              expires=(now + OAUTH_STATE_TTL).isoformat(timespec="seconds"))
    return url


def _pending_state(store, state):
    for rec in store.find("oauth_state", state=state):
        if rec.get("used"):
            continue
        exp = rec.get("expires") or ""
        if exp and exp > datetime.now(timezone.utc).isoformat(timespec="seconds"):
            return rec
    return None


def web_exchange(store, code: str, state: str) -> dict:
    """Validate state, exchange the code, register the mailbox. Returns the
    mail_accounts dict."""
    rec = _pending_state(store, state)
    if rec is None:
        raise ValueError("Invalid, expired or already-used OAuth state.")
    flow = _web_flow(rec["redirect_uri"])
    flow.fetch_token(code=code)
    creds = flow.credentials
    from googleapiclient.discovery import build
    service = build("gmail", "v1", credentials=creds, cache_discovery=False)
    profile = service.users().getProfile(userId="me").execute()
    email = (profile.get("emailAddress") or "").lower()
    if not email:
        raise RuntimeError("Google did not return a mailbox address.")
    from . import mail as _mail
    account_id = _mail.register_account(
        store, email=email,
        display_name=rec.get("display_name") or email,
        credential_blob=creds.to_json(),
        granted_scopes=list(creds.scopes or SCOPES),
        programme_id=rec.get("programme_id"))
    store.update(rec["id"], used=True)
    return _mail.get_account(store, account_id) or {"id": account_id}
