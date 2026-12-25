"""Authentication + tenancy: password users, tenant isolation, session API."""
import os
import time

os.environ["SPORTLAUNCH_SECRET_KEY"] = "test-session-secret"

import pytest
from fastapi.testclient import TestClient

import test_offline as T
from sportlaunch import auth as authn, mail, ui

fresh = T.fresh

PW = "password123"


@pytest.fixture()
def client(tmp_path):
    store, _engine = fresh(tmp_path)
    ui._STORE = store
    ui._bootstrapped = True
    yield TestClient(ui.app), store
    ui._STORE = None


def _tenant(store, name):
    return authn.create_tenant(store, name)


def _member(store, tenant_id, email):
    return authn.create_user(store, email=email, password=PW,
                             tenant_id=tenant_id)


def _admin(store, email="root@example.com"):
    return authn.create_user(store, email=email, password=PW, role="admin")


def _login(c, email, password=PW):
    return c.post("/api/login", json={"email": email, "password": password})


def _mfa_login(c, store, email):
    """Full admin login: password + TOTP (enrolling on first use)."""
    d = _login(c, email).json()
    assert d.get("mfa_required"), d
    user = authn.get_user_by_email(store, email)
    secret = authn.get_mfa_secret(store, user["id"])
    if not secret:
        secret = c.get("/api/mfa/enroll").json()["secret"]
    code = authn._totp_at(secret, int(time.time() // 30))
    r = c.post("/api/mfa/verify", json={"code": code})
    assert r.status_code == 200, r.text


# --- primitives ----------------------------------------------------------------

def test_password_hash_roundtrip():
    h = authn.hash_password("correct horse battery")
    assert authn.verify_password("correct horse battery", h)
    assert not authn.verify_password("wrong", h)
    assert not authn.verify_password("correct horse battery", "garbage")


def test_user_validation(client):
    _, store = client
    t = _tenant(store, "Club")
    with pytest.raises(ValueError, match="tenant_id"):
        authn.create_user(store, email="m@x.com", password=PW)      # member w/o tenant
    with pytest.raises(ValueError, match="8 characters"):
        authn.create_user(store, email="m@x.com", password="short", tenant_id=t["id"])
    _member(store, t["id"], "m@x.com")
    with pytest.raises(ValueError, match="already exists"):
        _member(store, t["id"], "m@x.com")
    assert authn.verify_login(store, "m@x.com", PW)["email"] == "m@x.com"
    assert authn.verify_login(store, "m@x.com", "bad") is None
    assert authn.verify_login(store, "nobody@x.com", PW) is None


def test_update_user(client):
    _, store = client
    t1, t2 = _tenant(store, "Club A"), _tenant(store, "Club B")
    u = _member(store, t1["id"], "m@x.com")

    u = authn.update_user(store, u["id"], display_name="New Name",
                          tenant_id=t2["id"])
    assert u["display_name"] == "New Name" and u["tenant_id"] == t2["id"]

    u = authn.update_user(store, u["id"], password="another-pass-1")
    assert authn.verify_login(store, "m@x.com", "another-pass-1")

    u = authn.update_user(store, u["id"], role="admin")
    assert u["role"] == "admin"

    # a member can never end up with a null tenant_id
    with pytest.raises(ValueError, match="tenant_id"):
        authn.update_user(store, u["id"], role="member", tenant_id=None)
    with pytest.raises(ValueError, match="tenant"):
        authn.update_user(store, u["id"], tenant_id="tenant-nope")
    with pytest.raises(ValueError, match="unknown user"):
        authn.update_user(store, "user-nope", display_name="x")
    with pytest.raises(ValueError, match="8 characters"):
        authn.update_user(store, u["id"], password="short")


# --- API + isolation -------------------------------------------------------------

def test_unauthenticated_api_is_rejected(client):
    c, store = client
    p = store.add("programme", goal="g", budget=1, mode="demo")
    assert c.get("/api/programmes").status_code == 401
    assert c.get("/api/me").status_code == 401
    assert c.get(f"/api/state?programme={p['id']}").status_code == 401
    assert c.get("/api/mail").status_code == 401
    r = _login(c, "nobody@x.com")
    assert r.status_code == 401


def test_tenant_isolation(client):
    c, store = client
    t1, t2 = _tenant(store, "Club A"), _tenant(store, "Club B")
    _member(store, t1["id"], "a@club-a.com")
    _member(store, t2["id"], "b@club-b.com")
    _admin(store)
    p1 = store.add("programme", goal="A tournament", budget=1, mode="demo",
                   tenant_id=t1["id"])
    p2 = store.add("programme", goal="B tournament", budget=1, mode="demo",
                   tenant_id=t2["id"])
    p0 = store.add("programme", goal="platform", budget=1, mode="demo")

    assert _login(c, "a@club-a.com").status_code == 200
    assert c.get("/api/me").json()["tenant_id"] == t1["id"]
    # sees only own tenant's programmes
    assert {p["id"] for p in c.get("/api/programmes").json()} == {p1["id"]}
    # own programme OK, other tenants' and global programmes hidden
    assert c.get(f"/api/state?programme={p1['id']}").status_code == 200
    assert c.get(f"/api/state?programme={p2['id']}").status_code == 404
    assert c.get(f"/api/state?programme={p0['id']}").status_code == 404
    # member must pick a programme for mail views
    assert c.get("/api/mail").status_code == 400
    assert c.get(f"/api/mail?programme={p1['id']}").status_code == 200
    assert c.get(f"/api/mail?programme={p2['id']}").status_code == 404

    # admin session sees everything
    c2 = TestClient(ui.app)
    _mfa_login(c2, store, "root@example.com")
    ids = {p["id"] for p in c2.get("/api/programmes").json()}
    assert {p1["id"], p2["id"], p0["id"]} <= ids
    assert c2.get(f"/api/state?programme={p2['id']}").status_code == 200
    assert c2.get("/api/mail").status_code == 200          # global view allowed


def test_member_cannot_touch_foreign_mailboxes(client):
    c, store = client
    t1, t2 = _tenant(store, "Club A"), _tenant(store, "Club B")
    _member(store, t1["id"], "a@club-a.com")
    _member(store, t2["id"], "b@club-b.com")
    p1 = store.add("programme", goal="A", budget=1, mode="demo",
                   tenant_id=t1["id"])
    p2 = store.add("programme", goal="B", budget=1, mode="demo",
                   tenant_id=t2["id"])
    foreign = mail.register_account(store, email="foreign@club-b.com",
                                    programme_id=p2["id"], provider="test",
                                    granted_scopes=[], status="connected")
    own = mail.register_account(store, email="own@club-a.com",
                                programme_id=p1["id"], provider="test",
                                granted_scopes=[], status="connected")

    assert _login(c, "a@club-a.com").status_code == 200
    # cannot disconnect or edit another tenant's mailbox
    r = c.post("/api/mail/disconnect",
               json={"programme": p1["id"], "account_id": foreign})
    assert r.status_code == 404
    r = c.post("/api/mail/account",
               json={"programme": p1["id"], "account_id": foreign,
                     "daily_limit": 5})
    assert r.status_code == 404
    # cannot route to a foreign mailbox, and global routes are admin-only
    r = c.post("/api/mail/route",
               json={"programme": p1["id"], "agent": "venue",
                     "account_id": foreign})
    assert r.status_code == 404
    r = c.post("/api/mail/route",
               json={"programme": "", "agent": "venue", "account_id": own})
    assert r.status_code == 403
    # own mailbox works
    r = c.post("/api/mail/route",
               json={"programme": p1["id"], "agent": "venue",
                     "account_id": own})
    assert r.status_code == 200
    # admin can disconnect the foreign account (revokes; fake provider safe)
    c2 = TestClient(ui.app)
    _admin(store, "root2@example.com")
    _mfa_login(c2, store, "root2@example.com")
    r = c2.post("/api/mail/disconnect",
                json={"programme": "", "account_id": foreign})
    assert r.status_code == 200
    assert r.json()["status"] == "revoked"


def test_logout_clears_session(client):
    c, store = client
    t = _tenant(store, "Club")
    _member(store, t["id"], "a@club.com")
    assert _login(c, "a@club.com").status_code == 200
    assert c.get("/api/me").status_code == 200
    assert c.post("/api/logout").status_code == 200
    assert c.get("/api/me").status_code == 401


def test_login_rate_limiting(client):
    c, store = client
    t = _tenant(store, "Club")
    _member(store, t["id"], "a@club.com")
    for _ in range(5):
        assert _login(c, "a@club.com", "bad-password").status_code == 401
    # 6th attempt (even with the right password) is locked out
    assert _login(c, "a@club.com", "bad-password").status_code == 429
    assert _login(c, "a@club.com").status_code == 429
    # a different account on the same client is unaffected
    _member(store, t["id"], "b@club.com")
    assert _login(c, "b@club.com").status_code == 200


def test_cli_operator_token(monkeypatch, capsys):
    import argparse
    from sportlaunch import __main__ as cli
    args = argparse.Namespace(cmd="mail-disconnect", token=None)
    monkeypatch.delenv("SPORTLAUNCH_OPERATOR_TOKEN", raising=False)
    cli._check_operator_token(args)                      # trusted-host warning only
    assert "SPORTLAUNCH_OPERATOR_TOKEN" in capsys.readouterr().err
    monkeypatch.setenv("SPORTLAUNCH_OPERATOR_TOKEN", "sekret")
    with pytest.raises(SystemExit):
        cli._check_operator_token(args)                  # missing token rejected
    args.token = "wrong"
    with pytest.raises(SystemExit):
        cli._check_operator_token(args)
    args.token = "sekret"
    cli._check_operator_token(args)                      # correct token passes
    args.cmd, args.token = "mail-accounts", None
    with pytest.raises(SystemExit):                      # enforced for reads too
        cli._check_operator_token(args)


# --- TOTP MFA -------------------------------------------------------------------

def test_totp_roundtrip():
    secret = authn.generate_totp_secret()
    code = authn._totp_at(secret, int(time.time() // 30))
    assert authn.verify_totp(secret, code)
    other = str((int(code) + 1) % 1_000_000).zfill(6)
    assert not authn.verify_totp(secret, other)
    assert not authn.verify_totp(secret, "not-a-code")
    assert not authn.verify_totp("", code)
    uri = authn.totp_uri("a@b.com", secret)
    assert uri.startswith("otpauth://totp/SportLaunch:a%40b.com")
    assert f"secret={secret}" in uri


def test_admin_mfa_enrolment_and_verify(client):
    c, store = client
    _admin(store)
    d = _login(c, "root@example.com").json()
    assert d["mfa_required"] and d["mfa_enroll"]
    # password alone does not grant API access
    assert c.get("/api/me").status_code == 401
    # enrol: secret persisted, uri returned
    e = c.get("/api/mfa/enroll").json()
    assert e["secret"] and e["otpauth_uri"].startswith("otpauth://")
    user = authn.get_user_by_email(store, "root@example.com")
    assert authn.get_mfa_secret(store, user["id"]) == e["secret"]
    # wrong code rejected
    good = int(authn._totp_at(e["secret"], int(time.time() // 30)))
    bad = str((good + 1) % 1_000_000).zfill(6)
    assert c.post("/api/mfa/verify", json={"code": bad}).status_code == 401
    # right code completes login
    code = authn._totp_at(e["secret"], int(time.time() // 30))
    assert c.post("/api/mfa/verify", json={"code": code}).status_code == 200
    assert c.get("/api/me").status_code == 200
    # next login skips enrolment
    c2 = TestClient(ui.app)
    d2 = _login(c2, "root@example.com").json()
    assert d2["mfa_required"] and not d2["mfa_enroll"]


def test_mfa_verify_without_pending_session_rejected(client):
    c, store = client
    _admin(store)
    # no login at all -> 401
    assert c.post("/api/mfa/verify", json={"code": "123456"}).status_code == 401
    # member login -> no mfa_uid -> 401
    t = _tenant(store, "Club")
    _member(store, t["id"], "m@club.com")
    assert _login(c, "m@club.com").status_code == 200
    assert c.post("/api/mfa/verify", json={"code": "123456"}).status_code == 401
