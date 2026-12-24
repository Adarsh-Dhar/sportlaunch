"""Stage 2 security tests: field-level redaction, safeguarding capability,
capability administration and tenant isolation on sensitive endpoints."""
import os
import time

os.environ["SPORTLAUNCH_SECRET_KEY"] = "test-session-secret"

import pytest
from fastapi.testclient import TestClient

import test_offline as T
from sportlaunch import auth as authn, ui
from sportlaunch.runtime import PROGRAMME

fresh = T.fresh
PW = "password123"


@pytest.fixture()
def client(tmp_path):
    store, _engine = fresh(tmp_path)
    ui._STORE = store
    ui._bootstrapped = True
    yield TestClient(ui.app), store
    ui._STORE = None


def _login(c, email):
    r = c.post("/api/login", json={"email": email, "password": PW})
    assert r.status_code == 200, r.text


def _admin_login(c, store, email="root@example.com"):
    admin = authn.create_user(store, email=email, password=PW, role="admin")
    _login(c, email)
    secret = authn.get_mfa_secret(store, admin["id"])
    if not secret:
        secret = c.get("/api/mfa/enroll").json()["secret"]
    code = authn._totp_at(secret, int(time.time() // 30))
    assert c.post("/api/mfa/verify", json={"code": code}).status_code == 200
    return admin


def _seed_sensitive(store, tenant_id):
    """Programme with one participant, guardian contact, consent and flag."""
    pid = store.add("programme", goal="Cup", budget=5000, mode="demo",
                    tenant_id=tenant_id)["id"]
    tok = PROGRAMME.set(pid)
    try:
        contact = store.add("contact", name="Parent One", category="family",
                            email="parent@example.com", role="guardian",
                            opted_out=False)
        part = store.add("participant", name="Player One", dob="2015-04-02",
                         team="U12", tournament="Cup", guardian=contact["id"],
                         consent="verified", consent_evidence="ev-1",
                         approved=True)
        consent = store.add("guardian_consent", participant=part["id"],
                            guardian=contact["id"], status="verified",
                            evidence="ev-1")
        flag = store.add("flag", participant=part["id"], concern="needs review")
    finally:
        PROGRAMME.reset(tok)
    return pid


def _member(store, tenant_id, email="member@example.com", **kw):
    return authn.create_user(store, email=email, password=PW,
                             tenant_id=tenant_id, **kw)


def test_member_gets_redacted_participants(client):
    c, store = client
    tenant = authn.create_tenant(store, "Club A")
    user = _member(store, tenant["id"])
    pid = _seed_sensitive(store, tenant["id"])
    _login(c, user["email"])

    body = c.get(f"/api/v1/programmes/{pid}/participants").json()
    p = body["participants"][0]
    assert p["dob"] == "[restricted]"
    assert p["guardian"] == "[restricted]"
    assert p["consent"] == "verified"               # operational state remains
    assert p["approved"] is True
    assert body["consents"] == {"restricted": True, "count": 1}
    assert body["flags"] == {"restricted": True, "count": 1}


def test_guardian_contact_details_redacted(client):
    c, store = client
    tenant = authn.create_tenant(store, "Club A")
    user = _member(store, tenant["id"])
    pid = _seed_sensitive(store, tenant["id"])
    _login(c, user["email"])

    rows = c.get(f"/api/v1/programmes/{pid}/contacts").json()
    guardian = next(r for r in rows if r["role"] == "guardian")
    assert guardian["email"] == "[restricted]"
    assert guardian["name"] == "Parent One"          # identity kept for ops


def test_safeguarding_capability_sees_full_data(client):
    c, store = client
    tenant = authn.create_tenant(store, "Club A")
    user = _member(store, tenant["id"], email="sg@example.com",
                   capabilities=["safeguarding"])
    pid = _seed_sensitive(store, tenant["id"])
    _login(c, user["email"])

    body = c.get(f"/api/v1/programmes/{pid}/participants").json()
    p = body["participants"][0]
    assert p["dob"] == "2015-04-02"
    assert p["guardian"] != "[restricted]"
    assert isinstance(body["consents"], list) and body["consents"]
    assert isinstance(body["flags"], list) and body["flags"]

    rows = c.get(f"/api/v1/programmes/{pid}/contacts").json()
    guardian = next(r for r in rows if r["role"] == "guardian")
    assert guardian["email"] == "parent@example.com"


def test_admin_sees_full_data(client):
    c, store = client
    tenant = authn.create_tenant(store, "Club A")
    pid = _seed_sensitive(store, tenant["id"])
    admin = _admin_login(c, store)

    body = c.get(f"/api/v1/programmes/{pid}/participants").json()
    assert body["participants"][0]["dob"] == "2015-04-02"
    assert isinstance(body["consents"], list)


def test_capability_admin_only_and_effective(client):
    c, store = client
    tenant = authn.create_tenant(store, "Club A")
    user = _member(store, tenant["id"])
    pid = _seed_sensitive(store, tenant["id"])
    _login(c, user["email"])

    # members cannot grant capabilities
    r = c.post(f"/api/v1/admin/users/{user['id']}/capabilities",
               json={"capabilities": ["safeguarding"]})
    assert r.status_code == 403

    # admin grants it
    _admin_login(c, store)
    r = c.post(f"/api/v1/admin/users/{user['id']}/capabilities",
               json={"capabilities": ["safeguarding"]})
    assert r.status_code == 200, r.text
    assert "safeguarding" in r.json()["capabilities"]

    # unknown capabilities rejected
    r = c.post(f"/api/v1/admin/users/{user['id']}/capabilities",
               json={"capabilities": ["root"]})
    assert r.status_code == 400


def test_cross_tenant_sensitive_data_isolated(client):
    c, store = client
    tenant_a = authn.create_tenant(store, "Club A")
    tenant_b = authn.create_tenant(store, "Club B")
    user = _member(store, tenant_a["id"])
    _seed_sensitive(store, tenant_b["id"])             # other tenant's data
    mine = _seed_sensitive(store, tenant_a["id"])
    _login(c, user["email"])

    progs = c.get("/api/v1/programmes").json()
    assert [p["id"] for p in progs] == [mine]
    assert c.get(f"/api/v1/programmes/{progs[0]['id']}/participants").status_code == 200
