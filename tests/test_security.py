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


def _seed_approval(store, pid, tool="execute_payment", tier=3, agent="finance"):
    tok = PROGRAMME.set(pid)
    try:
        task = store.add("task", agent=agent, objective="pay", depends_on=[],
                         status="running", notes=[], attempts=0, summary="")
        return store.add("approval", scope=f"exact:{tool}", tool=tool,
                         args={"invoice_id": "inv-x", "amount": 1}, tier=tier,
                         agent=agent, task=task["id"], decision="pending")["id"]
    finally:
        PROGRAMME.reset(tok)


def test_management_writes_require_capabilities(client):
    c, store = client
    tenant = authn.create_tenant(store, "Club A")
    user = _member(store, tenant["id"])
    pid = _seed_sensitive(store, tenant["id"])
    _login(c, user["email"])

    # No capabilities: every management write is refused server-side.
    assert c.post(f"/api/v1/programmes/{pid}/organisations",
                  json={"name": "Club", "category": "club"}).status_code == 403
    assert c.post(f"/api/v1/programmes/{pid}/participants",
                  json={"synthetic_name": "P", "dob": "2015-01-01",
                        "team": "U12", "guardian_contact_id": "c"}).status_code == 403
    assert c.post(f"/api/v1/programmes/{pid}/safety-checks",
                  json={"check": "first_aid_cover", "status": "done"}).status_code == 403
    assert c.post(f"/api/v1/programmes/{pid}/broadcasts",
                  json={"contact_ids": [], "message": "hi"}).status_code == 403

    # Granting the matching capability opens exactly that domain.
    _admin_login(c, store, email="root2@example.com")
    r = c.post(f"/api/v1/admin/users/{user['id']}/capabilities",
               json={"capabilities": ["community"]})
    assert r.status_code == 200, r.text

    c.post("/api/logout")
    _login(c, user["email"])
    assert c.post(f"/api/v1/programmes/{pid}/organisations",
                  json={"name": "Club", "category": "club"}).status_code != 403
    # ...but unrelated domains stay closed.
    assert c.post(f"/api/v1/programmes/{pid}/safety-checks",
                  json={"check": "first_aid_cover", "status": "done"}).status_code == 403


def test_matchday_mutations_require_operations(client):
    c, store = client
    tenant = authn.create_tenant(store, "Club A")
    user = _member(store, tenant["id"])
    pid = _seed_sensitive(store, tenant["id"])
    _login(c, user["email"])

    assert c.post(f"/api/v1/programmes/{pid}/disruptions",
                  json={"kind": "weather_warning", "on_date": "2027-01-01",
                        "description": "storm"}).status_code == 403
    assert c.post(f"/api/v1/programmes/{pid}/rehearsals",
                  json={"name": "drill"}).status_code == 403
    assert c.get(f"/api/v1/programmes/{pid}/evidence-pack").status_code == 403


def test_every_management_route_requires_a_capability(client):
    """A member with no capabilities must be refused (403) on EVERY write
    route in the management router — proven by iterating the router itself,
    so newly added routes are covered automatically."""
    from sportlaunch.api.routers import management

    c, store = client
    tenant = authn.create_tenant(store, "Club A")
    user = _member(store, tenant["id"])
    pid = _seed_sensitive(store, tenant["id"])
    _login(c, user["email"])

    checked = []
    for route in management.router.routes:
        for method in route.methods or set():
            if method not in ("POST", "PATCH", "PUT", "DELETE"):
                continue
            path = route.path
            for param in route.param_convertors:
                path = path.replace("{" + param + "}", "x")
            path = path.replace("{pid}", pid)
            r = c.request(method, f"/api/v1{path}", json={})
            assert r.status_code == 403, \
                f"{method} {path} returned {r.status_code}: {r.text[:200]}"
            checked.append(f"{method} {path}")
    # sanity: the router has a real surface, not a vacuous pass
    assert len(checked) >= 40, f"only {len(checked)} routes checked"


def test_sensitive_participant_writes_require_safeguarding(client):
    """Age checks and consent actions expose DOB/guardian data — they must
    require safeguarding, not merely the general participants capability."""
    c, store = client
    tenant = authn.create_tenant(store, "Club A")
    user = _member(store, tenant["id"], capabilities=["participants"])
    pid = _seed_sensitive(store, tenant["id"])
    part_id = store.find("participant")[0]["id"]
    _login(c, user["email"])

    for suffix, body in (
            ("age-check", {"on_date": "2027-01-01"}),
            ("consent-request", {"message": "please consent"}),
            ("record-consent", {"evidence_id": "ev-1"})):
        r = c.post(f"/api/v1/programmes/{pid}/participants/{part_id}/{suffix}",
                   json=body)
        assert r.status_code == 403, f"{suffix}: {r.status_code} {r.text[:200]}"

    # ...while ordinary participant registration stays under 'participants'.
    r = c.post(f"/api/v1/programmes/{pid}/participants",
               json={"synthetic_name": "P Two", "dob": "2014-05-05",
                     "team": "U12", "guardian_contact_id": "c"})
    assert r.status_code != 403, r.text


def test_approval_decision_requires_domain_capability(client):
    c, store = client
    tenant = authn.create_tenant(store, "Club A")
    user = _member(store, tenant["id"])
    pid = _seed_sensitive(store, tenant["id"])
    approval_id = _seed_approval(store, pid)
    _login(c, user["email"])

    # Approving a finance action without finance_approvals is refused.
    r = c.post(f"/api/v1/approvals/{approval_id}/decide",
               json={"programme": pid, "approve": True})
    assert r.status_code == 403
    assert store.get(approval_id)["decision"] == "pending"

    # Rejecting is always allowed — it can only block the action.
    r = c.post(f"/api/v1/approvals/{approval_id}/decide",
               json={"programme": pid, "approve": False})
    assert r.status_code == 200, r.text
    assert store.get(approval_id)["decision"] == "rejected"

    # With the capability, approval is permitted (tool outcome aside).
    approval2 = _seed_approval(store, pid)
    authn.set_user_capabilities(store, user["id"], ["finance_approvals"])
    c.post("/api/logout")
    _login(c, user["email"])
    r = c.post(f"/api/v1/approvals/{approval2}/decide",
               json={"programme": pid, "approve": True})
    assert r.status_code != 403, r.text
    assert store.get(approval2)["decision"] == "approved"
