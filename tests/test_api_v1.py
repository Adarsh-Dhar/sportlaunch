"""Tests for the versioned /api/v1 JSON API used by the Next.js frontend."""
import os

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


def _seed(store, tenant_id=None):
    """A programme with a task, a pending approval and an open question."""
    pid = store.add("programme", goal="Test programme", budget=10000,
                    mode="demo", tenant_id=tenant_id)["id"]
    tok = PROGRAMME.set(pid)
    try:
        task = store.add("task", agent="venue", objective="Get a quote",
                         depends_on=[], status="pending", attempts=0,
                         summary="", notes=[])
        approval = store.add("approval", scope="exact:abc", tool="send_email",
                             args={"contact_id": "c1"}, tier=2, agent="venue",
                             task=task["id"], decision="pending")
        question = store.add("question", text="Which ground?", task=task["id"],
                             answer="")
    finally:
        PROGRAMME.reset(tok)
    return pid, task["id"], approval["id"], question["id"]


def _member(client_store, tenant_id, email="member@example.com"):
    store = client_store
    return authn.create_user(store, email=email, password=PW,
                             tenant_id=tenant_id)


def test_v1_requires_auth(client):
    c, _ = client
    for path in ("/api/v1/me", "/api/v1/programmes",
                 "/api/v1/programmes/x/overview",
                 "/api/v1/programmes/x/agents",
                 "/api/v1/programmes/x/tasks",
                 "/api/v1/programmes/x/approvals",
                 "/api/v1/programmes/x/questions",
                 "/api/v1/programmes/x/activity",
                 "/api/v1/programmes/x/finance",
                 "/api/v1/programmes/x/safety",
                 "/api/v1/programmes/x/communications"):
        assert c.get(path).status_code == 401, path


def test_v1_me_and_programmes(client):
    c, store = client
    tenant = authn.create_tenant(store, "Club A")
    user = _member(store, tenant["id"])
    pid, *_ = _seed(store, tenant_id=tenant["id"])
    _seed(store)                                   # other tenant's programme

    r = c.post("/api/login", json={"email": user["email"], "password": PW})
    assert r.status_code == 200

    me = c.get("/api/v1/me")
    assert me.status_code == 200 and me.json()["email"] == user["email"]

    progs = c.get("/api/v1/programmes").json()
    assert [p["id"] for p in progs] == [pid]        # tenant isolation


def test_v1_programme_isolation(client):
    c, store = client
    tenant = authn.create_tenant(store, "Club A")
    other = authn.create_tenant(store, "Club B")
    user = _member(store, tenant["id"])
    mine, *_ = _seed(store, tenant_id=tenant["id"])
    theirs, *_ = _seed(store, tenant_id=other["id"])
    c.post("/api/login", json={"email": user["email"], "password": PW})

    assert c.get(f"/api/v1/programmes/{mine}/overview").status_code == 200
    for ep in ("agents", "tasks", "approvals", "questions", "activity",
               "finance", "safety", "tournament", "workforce", "communications"):
        assert c.get(f"/api/v1/programmes/{theirs}/{ep}").status_code == 404, ep


def test_v1_command_centre_reads(client):
    c, store = client
    tenant = authn.create_tenant(store, "Club A")
    user = _member(store, tenant["id"])
    pid, task_id, approval_id, question_id = _seed(store, tenant_id=tenant["id"])
    c.post("/api/login", json={"email": user["email"], "password": PW})

    agents = c.get(f"/api/v1/programmes/{pid}/agents").json()
    venue = next(a for a in agents if a["name"] == "venue")
    assert venue["task_count"] == 1 and venue["pending_approvals"] == 1

    tasks = c.get(f"/api/v1/programmes/{pid}/tasks").json()
    assert any(t["id"] == task_id for t in tasks)
    detail = c.get(f"/api/v1/programmes/{pid}/tasks/{task_id}").json()
    assert detail["id"] == task_id
    assert any(a["id"] == approval_id for a in detail["approvals"])
    assert any(q["id"] == question_id for q in detail["questions"])

    approvals = c.get(f"/api/v1/programmes/{pid}/approvals?tier=2").json()
    assert approvals and approvals[0]["context"] is not None

    questions = c.get(f"/api/v1/programmes/{pid}/questions?open_only=true").json()
    assert [q["id"] for q in questions] == [question_id]

    overview = c.get(f"/api/v1/programmes/{pid}/overview").json()
    assert overview["pending_approvals"] == 1
    assert overview["pending_questions"] == 1
    assert overview["tasks"].get("pending") == 1

    activity = c.get(f"/api/v1/programmes/{pid}/activity").json()
    assert isinstance(activity, list)


def test_v1_decide_and_answer(client):
    c, store = client
    tenant = authn.create_tenant(store, "Club A")
    user = _member(store, tenant["id"])
    pid, task_id, approval_id, question_id = _seed(store, tenant_id=tenant["id"])
    c.post("/api/login", json={"email": user["email"], "password": PW})

    # Reject path: no tool execution attempted for a bogus tool anyway — the
    # seeded approval's tool (send_email) would run on approve, so reject.
    r = c.post(f"/api/v1/approvals/{approval_id}/decide",
               json={"programme": pid, "approve": False})
    assert r.status_code == 200, r.text
    a = store.get(approval_id)
    assert a["decision"] == "rejected"

    r = c.post(f"/api/v1/questions/{question_id}/answer",
               json={"programme": pid, "text": "North ground"})
    assert r.status_code == 200, r.text
    assert store.get(question_id)["answer"] == "North ground"
    # The linked task was reset to pending for the agent.
    assert store.get(task_id)["status"] == "pending"


def test_v1_decide_wrong_programme_rejected(client):
    c, store = client
    tenant = authn.create_tenant(store, "Club A")
    user = _member(store, tenant["id"])
    pid, _t, approval_id, _q = _seed(store, tenant_id=tenant["id"])
    c.post("/api/login", json={"email": user["email"], "password": PW})
    r = c.post(f"/api/v1/approvals/{approval_id}/decide",
               json={"programme": "programme-other", "approve": False})
    assert r.status_code == 400


def test_v1_domain_endpoints_empty_state(client):
    c, store = client
    tenant = authn.create_tenant(store, "Club A")
    user = _member(store, tenant["id"])
    pid, *_ = _seed(store, tenant_id=tenant["id"])
    c.post("/api/login", json={"email": user["email"], "password": PW})

    for ep in ("organisations", "contacts", "sponsors", "participants",
               "tournament", "venues", "workforce", "finance", "procurement",
               "safety", "operations", "impact", "communications"):
        r = c.get(f"/api/v1/programmes/{pid}/{ep}")
        assert r.status_code == 200, (ep, r.text)


def test_v1_admin_endpoints(client):
    c, store = client
    admin = authn.create_user(store, email="admin@example.com", password=PW,
                              role="admin")
    c.post("/api/login", json={"email": admin["email"], "password": PW})
    # admin login requires MFA — complete it
    secret = authn.get_mfa_secret(store, admin["id"])
    if not secret:
        secret = c.get("/api/mfa/enroll").json()["secret"]
    code = authn._totp_at(secret, int(__import__("time").time() // 30))
    assert c.post("/api/mfa/verify", json={"code": code}).status_code == 200

    assert c.get("/api/v1/admin/users").status_code == 200
    assert c.get("/api/v1/admin/tenants").status_code == 200


def test_origin_check_blocks_cross_origin_writes(client):
    c, store = client
    tenant = authn.create_tenant(store, "Club A")
    user = _member(store, tenant["id"])
    pid, *_ = _seed(store, tenant_id=tenant["id"])
    c.post("/api/login", json={"email": user["email"], "password": PW})

    r = c.post(f"/api/v1/questions/x/answer",
               json={"programme": pid, "text": "hi"},
               headers={"Origin": "http://evil.example.com"})
    assert r.status_code == 403

    r = c.post(f"/api/v1/questions/x/answer",
               json={"programme": pid, "text": "hi"},
               headers={"Origin": "http://testserver"})
    assert r.status_code != 403          # passes origin check (404 for bad id)
