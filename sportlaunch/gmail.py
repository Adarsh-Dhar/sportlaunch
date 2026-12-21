"""Gmail API OAuth 2.0. Tokens live outside the repo; never commit them."""
import json, os
from pathlib import Path

SCOPES = [
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/gmail.readonly",
]

TOKEN_PATH = Path(os.environ.get("GMAIL_TOKEN_PATH", Path.home() / ".config" / "sportlaunch" / "gmail_token.json"))
CLIENT_SECRET_PATH = os.environ.get("GMAIL_CLIENT_SECRET_FILE", "")


def _flow():
    from google_auth_oauthlib.flow import InstalledAppFlow
    if not CLIENT_SECRET_PATH or not Path(CLIENT_SECRET_PATH).exists():
        raise RuntimeError("Set GMAIL_CLIENT_SECRET_FILE to the OAuth client JSON downloaded from Google Cloud.")
    return InstalledAppFlow.from_client_secrets_file(CLIENT_SECRET_PATH, SCOPES)


def start_gmail_oauth(port: int = 0) -> str:
    """Begin authorisation; returns the URL the human must open."""
    return _flow().authorization_url(prompt="consent", access_type="offline",
                                      include_granted_scopes=True)[0]


def complete_gmail_oauth(port: int = 0) -> dict:
    """Finish authorisation (run after the human approves) and store tokens."""
    flow = _flow()
    # Re-run the flow; InstalledAppFlow caches state in the instance, so for the
    # CLI we accept the redirect URL or use the local-server flow directly.
    creds = flow.run_local_server(port=port, prompt="consent",
                                  authorization_prompt_message="Open this URL to authorise SportLaunch:")
    TOKEN_PATH.parent.mkdir(parents=True, exist_ok=True)
    TOKEN_PATH.write_text(creds.to_json())
    os.chmod(TOKEN_PATH, 0o600)
    return get_gmail_connection()


def _credentials():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    if not TOKEN_PATH.exists():
        raise RuntimeError("Gmail is not authorised. Run `python -m sportlaunch gmail-auth` first.")
    creds = Credentials.from_authorized_user_file(str(TOKEN_PATH), SCOPES)
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        TOKEN_PATH.write_text(creds.to_json())
        os.chmod(TOKEN_PATH, 0o600)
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


def build_service():
    """An authorised Gmail API service, refreshing the token when needed."""
    from googleapiclient.discovery import build
    return build("gmail", "v1", credentials=_credentials(), cache_discovery=False)
