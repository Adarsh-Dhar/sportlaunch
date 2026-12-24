"""Reliability tests: bootstrap, dependencies, leases, provider outages, mail."""
import asyncio
import os
import time
from datetime import datetime, timedelta, timezone

import pytest

from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.genai import types

from sportlaunch import leases, mail
from sportlaunch.adapters import Simulator
from sportlaunch.engine import (Engine, ProviderOutage, classify_llm_error,
                                REQUIRED_AGENTS)
from sportlaunch.runtime import PROGRAMME
from sportlaunch.store import Store
from sportlaunch.tools import core


class _Fake(BaseLlm):
    model: str = "fake"

    async def generate_content_async(self, llm_request, stream=False):
        yield LlmResponse(content=types.Content(
            role="model", parts=[types.Part(text="ok")]))


def fresh(tmp_path, **kw):
    store = Store(str(tmp_path / "t.db"))
    from sportlaunch.runtime import RT
    RT.calls.clear()
    RT.max_tool_calls = 500
    prog = store.add("programme", goal="g", budget=100000, mode="demo")
    engine = Engine(store, Simulator(store), model=_Fake(),
                    programme_id=prog["id"], **kw)
    return store, engine, prog


class Boom(Exception):
    pass


# -- deterministic bootstrap ---------------------------------------------------

def test_ensure_required_tasks_creates_all_eleven(tmp_path):
    store, engine, prog = fresh(tmp_path)
    out = engine.ensure_required_tasks()
    agents = {t["agent"] for t in store.find("task")}
    assert set(REQUIRED_AGENTS) <= agents
    assert len(out["created"]) == 11
    # idempotent: second run creates nothing
    out2 = engine.ensure_required_tasks()
    assert out2["created"] == []
    assert len(store.find("task")) == 11


def test_ensure_required_tasks_validates_and_breaks_cycles(tmp_path):
    store, engine, prog = fresh(tmp_path)
    engine.ensure_required_tasks()
    t1 = store.find("task", agent="community")[0]
    t2 = store.find("task", agent="venue")[0]
    # unknown dep ref is dropped
    store.update(t1["id"], depends_on=["nonexistent-id"])
    # cycle t1 <-> t2
    store.update(t1["id"], depends_on=[t2["id"]])
    store.update(t2["id"], depends_on=[t1["id"]])
    engine.ensure_required_tasks()
    t1 = store.get(t1["id"]); t2 = store.get(t2["id"])
    assert "nonexistent-id" not in (t1.get("depends_on") or [])
    # the cycle edge was removed: at least one direction no longer depends
    assert t1["id"] not in (t2.get("depends_on") or []) or \
           t2["id"] not in (t1.get("depends_on") or [])


def test_default_dependencies_applied_to_auto_created(tmp_path):
    store, engine, prog = fresh(tmp_path)
    engine.ensure_required_tasks()
    venue = store.find("task", agent="venue")[0]
    tourn = store.find("task", agent="tournament")[0]
    assert tourn["id"] in (venue.get("depends_on") or [])
    ops = store.find("task", agent="operations")[0]
    safety = store.find("task", agent="safety")[0]
    assert {tourn["id"], safety["id"]} <= set(ops.get("depends_on") or [])


# -- dependency semantics ------------------------------------------------------

def test_hard_dependency_failed_blocks_downstream(tmp_path):
    store, engine, prog = fresh(tmp_path)
    dep = store.add("task", agent="tournament", objective="x", depends_on=[],
                    status="failed", notes=[], attempts=3, summary="boom",
                    reported=True)
    child = store.add("task", agent="venue", objective="y",
                      depends_on=[dep["id"]], status="pending", notes=[],
                      attempts=0, summary="")
    asyncio.run(engine.run(max_rounds=1))
    assert store.get(child["id"])["status"] == "blocked"
    assert store.get(child["id"]).get("dep_blocked")


def test_soft_dependency_waiver_unblocks(tmp_path):
    store, engine, prog = fresh(tmp_path)
    dep = store.add("task", agent="tournament", objective="x", depends_on=[],
                    status="failed", notes=[], attempts=3, summary="boom")
    child = store.add("task", agent="venue", objective="y",
                      depends_on=[], soft_depends_on=[dep["id"]],
                      status="pending", notes=[], attempts=0, summary="")
    # no waiver: dep_satisfied False for terminal-bad soft dep
    assert not engine.dep_satisfied(store.get(child["id"]), dep["id"])
    store.add("dependency_waiver", task=child["id"], dep=dep["id"],
              reason="proceed anyway", waived_by="test")
    assert engine.dep_satisfied(store.get(child["id"]), dep["id"])


# -- leases --------------------------------------------------------------------

def test_claim_task_is_exclusive(tmp_path):
    store, engine, prog = fresh(tmp_path)
    t = store.add("task", agent="venue", objective="x", depends_on=[],
                  status="pending", notes=[], attempts=0, summary="")
    c1 = leases.claim_task(store, t["id"], "w1")
    c2 = leases.claim_task(store, t["id"], "w2")
    assert c1 is not None and c2 is None
    assert c1["status"] == "running" and c1["attempt_id"]


def test_expired_lease_recovered_not_live_one(tmp_path):
    store, engine, prog = fresh(tmp_path)
    past = (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat()
    future = (datetime.now(timezone.utc) + timedelta(seconds=300)).isoformat()
    dead = store.add("task", agent="venue", objective="x", depends_on=[],
                     status="running", notes=[], attempts=1, summary="",
                     lease_until=past, attempt_id="old")
    live = store.add("task", agent="venue", objective="y", depends_on=[],
                     status="running", notes=[], attempts=1, summary="",
                     lease_until=future, attempt_id="live")
    recovered = leases.recover_expired(store)
    assert store.get(dead["id"])["status"] == "pending"
    assert store.get(live["id"])["status"] == "running"
    # a live leased task cannot be claimed by another worker
    assert leases.claim_task(store, live["id"], "w2") is None


def test_retry_wait_due_revives(tmp_path):
    store, engine, prog = fresh(tmp_path)
    past = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    t = store.add("task", agent="venue", objective="x", depends_on=[],
                  status="retry_wait", notes=[], attempts=0, summary="",
                  next_attempt_at=past)
    revived = leases.retry_wait_due(store)
    assert store.get(t["id"])["status"] == "pending"


# -- provider outage handling --------------------------------------------------

def test_classify_llm_error():
    assert classify_llm_error("429 quota exceeded per day") == "quota_daily" \
        or classify_llm_error("Resource exhausted: daily limit") == "quota_daily"
    assert classify_llm_error("429 rate limit") == "rate_limited"
    assert classify_llm_error("503 service unavailable") == "overloaded"
    assert classify_llm_error("ReadTimeout: timed out") == "transport"
    assert classify_llm_error("invalid api key") == "permanent"


class FailingModel:
    """BaseLlm stand-in is hard; instead patch engine.ask's dependencies."""


def test_provider_outage_goes_to_retry_wait_not_failed(tmp_path, monkeypatch):
    store, engine, prog = fresh(tmp_path)
    t = store.add("task", agent="venue", objective="x", depends_on=[],
                  status="pending", notes=[], attempts=0, summary="")

    async def fake_ask(name, prompt, task_id=""):
        raise ProviderOutage("daily quota exhausted", retry_after=30)

    monkeypatch.setattr(engine, "ask", fake_ask)
    asyncio.run(engine.work(store.get(t["id"])))
    after = store.get(t["id"])
    assert after["status"] == "retry_wait"
    assert after["attempts"] == 0                     # infra failure: no business attempt
    assert after.get("next_attempt_at")
    assert after.get("infra_retries") == 1
    # lease released so another worker can pick it up when due
    assert not after.get("lease_until")


def test_turn_deadline_and_breaker(tmp_path, monkeypatch):
    store, engine, prog = fresh(tmp_path)
    # all models circuit-open -> ProviderOutage immediately
    from sportlaunch import engine as eng
    for m in engine.models:
        eng._breaker(m)["open_until"] = time.monotonic() + 9999
    with pytest.raises(ProviderOutage):
        asyncio.run(engine.ask("venue", "hi"))
    for m in engine.models:
        eng._breaker(m)["open_until"] = 0.0
        eng._breaker(m)["failures"] = 0


# -- mail safety ----------------------------------------------------------------

def _gmail_account(store, pid=None, email="ops@gmail.test"):
    from sportlaunch.models import MailAccount
    s = store._sessions()
    try:
        a = MailAccount(id="acct-g", provider="gmail", email=email,
                        display_name="Ops", status="connected",
                        credential_path="/nonexistent",
                        programme_id=pid, created=datetime.now(timezone.utc))
        s.add(a)
        s.commit()
        return "acct-g"
    finally:
        s.close()


def test_route_lookup_fails_closed_across_tenants(tmp_path):
    store, engine, prog = fresh(tmp_path)
    # a gmail account owned by ANOTHER programme must never be picked for prog
    other = store.add("programme", goal="other", budget=1, mode="demo")
    aid = _gmail_account(store, pid=other["id"])
    from sportlaunch.runtime import PROGRAMME
    tok = PROGRAMME.set(prog["id"])
    try:
        acct = mail.resolve_sender(store, agent="default",
                                   programme_id=prog["id"])
        # no shared account exists -> must be None, never the other tenant's
        assert acct is None or acct.get("programme_id") in (None, prog["id"])
    finally:
        PROGRAMME.reset(tok)


def test_demo_mode_never_uses_gmail(tmp_path, monkeypatch):
    store, engine, prog = fresh(tmp_path)
    aid = _gmail_account(store, pid=None)          # shared gmail account
    # route default -> the gmail account
    from sportlaunch.models import AgentMailboxRoute
    s = store._sessions()
    try:
        s.add(AgentMailboxRoute(id="r1", agent="default",
                                programme_id=None, mail_account_id=aid,
                                created=datetime.now(timezone.utc)))
        s.commit()
    finally:
        s.close()
    contact = store.add("contact", name="A", category="venue", email="a@x.org",
                        role="representative", opted_out=False)
    camp = {"campaign_id": "c1", "approved_recipients": ["a@x.org"],
            "recipients": ["a@x.org"], "max_messages": 25,
            "mail_account_id": aid}
    tok = PROGRAMME.set(prog["id"])
    try:
        row = mail.enqueue(store, contact=contact, subject="s", body="b",
                           campaign=camp, task_id="t1", agent="venue")
        # demo programme: gmail binding stripped at enqueue
        assert row["mail_account_id"] is None
        # and even if a row somehow kept the binding, transmit must not gmail
        monkeypatch.setattr(mail, "_gmail_send",
                            lambda *a, **k: pytest.fail("gmail used in demo"))
        claimed = mail.get_outbox(store, row["id"])
        out = mail.deliver(store, claimed)
        assert out["status"] == "sent"
    finally:
        PROGRAMME.reset(tok)


def test_gmail_find_sent_tri_state():
    class Svc:
        def __init__(self, behavior):
            self.behavior = behavior
            self.users = lambda: self

        def messages(self):
            return self

        def list(self, **kw):
            class R:
                def __init__(self, b):
                    self.b = b
                def execute(self):
                    if self.b == "error":
                        raise RuntimeError("boom")
                    return {"messages": []}
            return R(self.behavior)

    row = {"rfc_message_id": "<x@y>", "subject": "s", "task_id": "t",
           "recipient": "a@b.c"}
    # search failure -> inconclusive, never confirmed_absent
    _mid, _h, out = mail._gmail_find_sent(Svc("error"), row)
    assert out == "inconclusive"


def test_reconcile_inconclusive_stays_unknown(tmp_path):
    store, engine, prog = fresh(tmp_path)
    from sportlaunch.models import EmailOutbox
    s = store._sessions()
    try:
        row = EmailOutbox(id="ob1", programme_id=prog["id"], recipient="a@b.c",
                          subject="s", body="b", content_hash="h",
                          idempotency_key="k1", status="unknown", attempts=1,
                          created=datetime.now(timezone.utc))
        s.add(row)
        s.commit()
    finally:
        s.close()
    # no gmail account -> outcome inconclusive -> stays unknown with backoff
    mail.reconcile_unknown(store)
    row = mail.get_outbox(store, "ob1")
    assert row["status"] == "unknown"
    assert row.get("next_attempt_at")


def test_outbox_expired_lease_recovers_to_unknown(tmp_path):
    store, engine, prog = fresh(tmp_path)
    from sportlaunch.models import EmailOutbox
    past = datetime.now(timezone.utc) - timedelta(seconds=10)
    s = store._sessions()
    try:
        row = EmailOutbox(id="ob2", programme_id=prog["id"], recipient="a@b.c",
                          subject="s", body="b", content_hash="h2",
                          idempotency_key="k2", status="sending", attempts=1,
                          claimed_by="dead-worker",
                          lease_until=past, created=datetime.now(timezone.utc))
        s.add(row)
        s.commit()
    finally:
        s.close()
    n = mail.recover_expired_sending(store)
    assert n == 1
    assert mail.get_outbox(store, "ob2")["status"] == "unknown"


# -- scheduler ------------------------------------------------------------------

def test_scheduler_runs_programmes_independently(tmp_path, monkeypatch):
    from sportlaunch.scheduler import ProgrammeScheduler
    store = Store(str(tmp_path / "t.db"))
    from sportlaunch.runtime import RT
    RT.calls.clear()
    RT.max_tool_calls = 500
    p1 = store.add("programme", goal="g1", budget=1, mode="demo")
    p2 = store.add("programme", goal="g2", budget=1, mode="demo")
    # a pending task in each programme -> both should be visited
    for p in (p1, p2):
        tok = PROGRAMME.set(p["id"])
        try:
            store.add("task", agent="venue", objective="x", depends_on=[],
                      status="pending", notes=[], attempts=0, summary="")
        finally:
            PROGRAMME.reset(tok)

    ran = []

    class FakeEng:
        def __init__(self, *a, programme_id=None, **k):
            self.programme_id = programme_id
        async def run(self):
            ran.append(self.programme_id)

    monkeypatch.setattr("sportlaunch.scheduler.Engine", FakeEng)
    sched = ProgrammeScheduler(store, worker_id="w-test")
    asyncio.run(sched.cycle())
    assert set(ran) == {p1["id"], p2["id"]}
    # leases released after the cycle
    assert store.find("lease") == [] or all(
        l.get("owner") != "w-test" for l in store.find("lease"))


def test_programme_lease_blocks_second_worker(tmp_path):
    store = Store(str(tmp_path / "t.db"))
    assert leases.claim_lease(store, "programme:x", "w1", ttl_seconds=60)
    assert not leases.claim_lease(store, "programme:x", "w2", ttl_seconds=60)
    assert leases.claim_lease(store, "programme:x", "w1", ttl_seconds=60)  # renew
    leases.release_lease(store, "programme:x", "w1")
    assert leases.claim_lease(store, "programme:x", "w2", ttl_seconds=60)


# -- task-scoped validation ----------------------------------------------------

def test_unrelated_records_do_not_satisfy_validators(tmp_path):
    """P1-10: outreach/reports created under a DIFFERENT task must not let this
    task claim done."""
    store, engine, prog = fresh(tmp_path)
    from sportlaunch.runtime import AGENT, TASK
    # an organisation + outreach created under task A
    tok_a = TASK.set("task-A")
    try:
        core.upsert_organisation("Other Org", "school", "Pune")
        contact = store.add("contact", name="Rep", category="school",
                            email="rep@x.org", role="representative",
                            opted_out=False)
        store.add("interaction", direction="out", contact=contact["id"],
                  subject="s", body="b", task="task-A")
    finally:
        TASK.reset(tok_a)
    # task B (community) tries to claim done with only task-A evidence
    task_b = store.add("task", agent="community", objective="community outreach",
                       depends_on=[], status="pending", notes=[], attempts=0,
                       summary="")
    tok_b = TASK.set(task_b["id"])
    at_b = AGENT.set("community")
    try:
        ok, blockers = core.validate_task_completion(task_b["id"])
    finally:
        AGENT.reset(at_b)
        TASK.reset(tok_b)
    assert not ok and any("outreach" in b for b in blockers)


def test_impact_report_must_match_task(tmp_path):
    store, engine, prog = fresh(tmp_path)
    from sportlaunch.runtime import AGENT, TASK
    # report created under task A
    tok_a = TASK.set("task-A")
    try:
        metrics = {"matches_completed": 0, "approved_participants": 0,
                   "confirmed_bookings": 0, "money_received": 0, "budget": 0,
                   "committed": 0, "remaining": 0}
        store.add("report", title="r", text="x", metrics=metrics, task="task-A")
    finally:
        TASK.reset(tok_a)
    task_b = store.add("task", agent="impact", objective="impact report",
                       depends_on=[], status="pending", notes=[], attempts=0,
                       summary="")
    tok_b = TASK.set(task_b["id"])
    at_b = AGENT.set("impact")
    try:
        ok, blockers = core.validate_task_completion(task_b["id"])
    finally:
        AGENT.reset(at_b)
        TASK.reset(tok_b)
    assert not ok
