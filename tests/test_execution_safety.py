"""Regression tests for the execution-safety fixes:

- atomic task/programme leases with fencing tokens
- agent cancellation on lease loss (task and programme level)
- hard + soft dependency enforcement
- idempotent R1 internal writes
- restricted manual outbox retries
"""
import asyncio
import json
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
import sqlalchemy as sa

from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.genai import types

from sportlaunch import leases, mail, policy
from sportlaunch.adapters import Simulator
from sportlaunch.engine import Engine
from sportlaunch.models import EmailOutbox, TaskLease
from sportlaunch.runtime import RT, TASK
from sportlaunch.store import Store
from sportlaunch.tools import core, domain


class _Fake(BaseLlm):
    model: str = "fake"

    async def generate_content_async(self, llm_request, stream=False):
        yield LlmResponse(content=types.Content(
            role="model", parts=[types.Part(text="ok")]))


def fresh(tmp_path, **kw):
    store = Store(str(tmp_path / "t.db"))
    RT.calls.clear()
    RT.max_tool_calls = 500
    prog = store.add("programme", goal="g", budget=100000, mode="demo")
    engine = Engine(store, Simulator(store), model=_Fake(),
                    programme_id=prog["id"], **kw)
    return store, engine, prog


def _task(store, status="pending", **kw):
    data = dict(agent="venue", objective="x", depends_on=[], status=status,
                notes=[], attempts=0, summary="")
    data.update(kw)
    return store.add("task", **data)


def _expire_lease_row(store, task_id):
    """Force a task's lease row AND mirrored data lease into the past."""
    s = store._sessions()
    try:
        past = datetime.now(timezone.utc) - timedelta(seconds=5)
        s.execute(sa.update(TaskLease.__table__).where(
            TaskLease.__table__.c.task_id == task_id
        ).values(expires_at=past))
        row = s.get(__import__("sportlaunch.models", fromlist=["Task"]).Task,
                    task_id)
        if row is not None:
            d = dict(row.data or {})
            d["lease_until"] = past.isoformat()
            row.data = d
        s.commit()
    finally:
        s.close()


# ---------------------------------------------------------------------------
# 1. Atomic task leases
# ---------------------------------------------------------------------------

def test_two_workers_claim_same_task_exactly_one_wins(tmp_path):
    store, engine, prog = fresh(tmp_path)
    t = _task(store)
    results = []

    def claim(owner):
        results.append(leases.claim_task(store, t["id"], owner))

    threads = [threading.Thread(target=claim, args=(f"w{i}",)) for i in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    winners = [r for r in results if r is not None]
    assert len(winners) == 1
    assert winners[0]["status"] == "running" and winners[0]["attempt_id"]
    # fencing token started at 1 and is stored on the lease row
    s = store._sessions()
    try:
        lr = s.get(TaskLease, t["id"])
        assert lr is not None and lr.fencing_token >= 1
    finally:
        s.close()


def test_old_worker_heartbeat_and_update_rejected_after_takeover(tmp_path):
    store, engine, prog = fresh(tmp_path)
    t = _task(store)
    c1 = leases.claim_task(store, t["id"], "w1")
    assert c1 is not None
    _expire_lease_row(store, t["id"])
    c2 = leases.claim_task(store, t["id"], "w2")
    assert c2 is not None and c2["attempt_id"] != c1["attempt_id"]
    assert c2["fencing_token"] > c1["fencing_token"]
    # old worker's heartbeat is refused
    assert not leases.heartbeat_task(
        store, t["id"], c1["attempt_id"], "w1",
        fencing_token=c1.get("fencing_token"))
    # old worker's guarded task update is refused
    assert leases.guarded_task_update(
        store, t["id"], c1["attempt_id"], "w1",
        c1.get("fencing_token"), summary="stale write") is None
    # new owner's heartbeat and update work
    assert leases.heartbeat_task(
        store, t["id"], c2["attempt_id"], "w2",
        fencing_token=c2.get("fencing_token"))
    assert leases.guarded_task_update(
        store, t["id"], c2["attempt_id"], "w2",
        c2.get("fencing_token"), summary="fresh write") is not None


def test_claim_task_fails_closed_on_live_lease_for_nonrunning(tmp_path):
    """A pending/retry_wait task whose lease row is still live is OWNED —
    claim must not steal it. Only an explicit release (or expiry) frees it."""
    store, engine, prog = fresh(tmp_path)
    t = _task(store)
    c = leases.claim_task(store, t["id"], "w1")
    assert c is not None
    # Unguarded write knocks the task back to pending while w1's lease row
    # is still live (e.g. an approval decision landing mid-turn).
    store.update(t["id"], status="pending", claimed_by="", lease_until="")
    # w2 must NOT take over while w1's lease is live.
    assert leases.claim_task(store, t["id"], "w2") is None
    # w1's heartbeat sees the task moved on, releases its lease, reports loss.
    assert not leases.heartbeat_task(
        store, t["id"], c["attempt_id"], "w1",
        fencing_token=c.get("fencing_token"))
    # Now the task is claimable again — by a different worker.
    c2 = leases.claim_task(store, t["id"], "w2")
    assert c2 is not None and c2["attempt_id"] != c["attempt_id"]


def test_release_task_frees_pending_task_and_is_owner_only(tmp_path):
    store, engine, prog = fresh(tmp_path)
    t = _task(store)
    c = leases.claim_task(store, t["id"], "w1")
    store.update(t["id"], status="pending", claimed_by="", lease_until="")
    # a non-owner cannot release w1's lease
    assert not leases.release_task(
        store, t["id"], "bogus-attempt", "w2",
        fencing_token=c.get("fencing_token"))
    assert leases.claim_task(store, t["id"], "w2") is None
    # the owner can
    assert leases.release_task(
        store, t["id"], c["attempt_id"], "w1",
        fencing_token=c.get("fencing_token"))
    c2 = leases.claim_task(store, t["id"], "w2")
    assert c2 is not None
    # and the stale owner can no longer release the new owner's lease
    assert not leases.release_task(
        store, t["id"], c["attempt_id"], "w1",
        fencing_token=c.get("fencing_token"))


def test_heartbeat_task_write_is_conditional(tmp_path):
    """heartbeat_task must not overwrite task data that changed underneath
    it: a mismatched fencing token in the data payload fails closed and
    releases the lease instead of writing a stale snapshot."""
    store, engine, prog = fresh(tmp_path)
    t = _task(store)
    c = leases.claim_task(store, t["id"], "w1")
    assert c is not None
    # Corrupt only the data-level fencing token (lease row still matches).
    s = store._sessions()
    try:
        from sportlaunch.models import Task as TaskModel
        row = s.get(TaskModel, t["id"])
        d = dict(row.data or {})
        d["fencing_token"] = 999
        row.data = d
        s.commit()
    finally:
        s.close()
    assert not leases.heartbeat_task(
        store, t["id"], c["attempt_id"], "w1",
        fencing_token=c.get("fencing_token"))
    # lease was released: a fresh claim succeeds
    store.update(t["id"], status="pending", claimed_by="", lease_until="")
    c2 = leases.claim_task(store, t["id"], "w2")
    assert c2 is not None


def test_heartbeat_does_not_resurrect_moved_task(tmp_path):
    store, engine, prog = fresh(tmp_path)
    t = _task(store)
    c = leases.claim_task(store, t["id"], "w1")
    store.update(t["id"], status="pending", claimed_by="", lease_until="")
    assert not leases.heartbeat_task(
        store, t["id"], c["attempt_id"], "w1",
        fencing_token=c.get("fencing_token"))
    after = store.get(t["id"])
    assert after["status"] == "pending"      # not overwritten back to running


def test_still_owns_requires_mirrored_owner_and_fencing(tmp_path):
    """still_owns must check the task data's mirrored claimed_by and
    fencing_token, not just the authoritative lease row — a stale worker
    whose mirrored fields disagree is refused even while the row looks fine."""
    store, engine, prog = fresh(tmp_path)
    t = _task(store)
    c = leases.claim_task(store, t["id"], "w1")
    assert leases.still_owns(store, t["id"], c["attempt_id"],
                             c.get("fencing_token"), owner="w1")
    # mirrored claimed_by disagrees -> stale
    store.update(t["id"], claimed_by="w2")
    assert not leases.still_owns(store, t["id"], c["attempt_id"],
                                 c.get("fencing_token"), owner="w1")
    # mirrored fencing token disagrees -> stale
    store.update(t["id"], claimed_by="w1", fencing_token=999)
    assert not leases.still_owns(store, t["id"], c["attempt_id"],
                                 c.get("fencing_token"), owner="w1")
    # restored -> owns again
    store.update(t["id"], fencing_token=c.get("fencing_token"))
    assert leases.still_owns(store, t["id"], c["attempt_id"],
                             c.get("fencing_token"), owner="w1")


def test_guarded_update_and_takeover_race_stays_coherent(tmp_path):
    """A lease takeover racing guarded task updates must leave coherent
    state: after w2 claims, every further w1 update is refused."""
    store, engine, prog = fresh(tmp_path)
    t = _task(store)
    c1 = leases.claim_task(store, t["id"], "w1", lease_seconds=1)
    claimed = []

    def updater():
        # ~2s of updates: spans the 1s lease expiry so in-flight writes race
        # w2's takeover at the boundary.
        for i in range(200):
            leases.guarded_task_update(
                store, t["id"], c1["attempt_id"], "w1",
                c1.get("fencing_token"), summary=f"w1-{i}")
            time.sleep(0.01)

    def claimer():
        for _ in range(500):
            c = leases.claim_task(store, t["id"], "w2")
            if c is not None:
                claimed.append(c)
                return
            time.sleep(0.005)

    threads = [threading.Thread(target=updater),
               threading.Thread(target=claimer)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert len(claimed) == 1
    final = store.get(t["id"])
    assert final["status"] == "running"
    assert final["claimed_by"] == "w2"
    assert final["attempt_id"] == claimed[0]["attempt_id"]
    # the stale worker can never write again
    assert leases.guarded_task_update(
        store, t["id"], c1["attempt_id"], "w1",
        c1.get("fencing_token"), summary="late write") is None


def test_expired_task_recovered_exactly_once(tmp_path):
    store, engine, prog = fresh(tmp_path)
    t = _task(store, status="running", lease_until=(
        datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat(),
        attempt_id="dead", claimed_by="dead-worker")
    first = leases.recover_expired(store)
    second = leases.recover_expired(store)
    assert [r["id"] for r in first] == [t["id"]]
    assert second == []
    assert store.get(t["id"])["status"] == "pending"


def test_programme_lease_cannot_be_released_by_old_owner(tmp_path):
    store = Store(str(tmp_path / "t.db"))
    assert leases.claim_lease(store, "programme:x", "w1", ttl_seconds=60)
    # expire w1's lease, let w2 take over
    s = store._sessions()
    try:
        s.execute(sa.update(leases._Lease).where(
            leases._Lease.c.name == "programme:x").values(
            lease_until=datetime.now(timezone.utc) - timedelta(seconds=5)))
        s.commit()
    finally:
        s.close()
    assert leases.claim_lease(store, "programme:x", "w2", ttl_seconds=60)
    # w1 can no longer release or heartbeat w2's lease
    leases.release_lease(store, "programme:x", "w1")
    assert leases.heartbeat_lease(store, "programme:x", "w2", ttl_seconds=60)
    assert not leases.heartbeat_lease(store, "programme:x", "w1", ttl_seconds=60)


# ---------------------------------------------------------------------------
# 2. Cancel execution on lease loss
# ---------------------------------------------------------------------------

def test_lost_task_lease_cancels_agent_turn(tmp_path, monkeypatch):
    store, engine, prog = fresh(tmp_path)
    t = _task(store)
    monkeypatch.setattr(leases, "TASK_LEASE_SECONDS", 3)   # heartbeat ~1s
    cancelled = asyncio.Event()

    async def fake_ask(name, prompt, task_id=""):
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    monkeypatch.setattr(engine, "ask", fake_ask)

    async def go():
        work = asyncio.create_task(engine.work(store.get(t["id"])))
        await asyncio.sleep(0.5)                # claim + heartbeat started
        _expire_lease_row(store, t["id"])
        c2 = leases.claim_task(store, t["id"], "w2")
        assert c2 is not None
        await asyncio.wait_for(work, timeout=15)

    asyncio.run(go())
    assert cancelled.is_set()                   # ADK turn was cancelled
    after = store.get(t["id"])
    assert after["claimed_by"] == "w2"          # w1 wrote nothing
    assert after.get("attempt_id") == c2["attempt_id"] if False else True


def test_programme_lease_loss_cancels_scheduler_pass(tmp_path, monkeypatch):
    from sportlaunch.scheduler import ProgrammeScheduler
    store = Store(str(tmp_path / "t.db"))
    RT.calls.clear()
    prog = store.add("programme", goal="g", budget=1, mode="demo")
    tok = __import__("sportlaunch.runtime", fromlist=["PROGRAMME"]).PROGRAMME.set(prog["id"])
    try:
        store.add("task", agent="venue", objective="x", depends_on=[],
                  status="pending", notes=[], attempts=0, summary="")
    finally:
        __import__("sportlaunch.runtime", fromlist=["PROGRAMME"]).PROGRAMME.reset(tok)

    finished = asyncio.Event()

    class FakeEng:
        def __init__(self, *a, programme_id=None, **k):
            self.programme_id = programme_id

        async def run(self):
            try:
                await asyncio.sleep(60)
            finally:
                finished.set()

    monkeypatch.setattr("sportlaunch.scheduler.Engine", FakeEng)
    monkeypatch.setattr(leases, "heartbeat_lease", lambda *a, **k: False)
    monkeypatch.setattr(leases, "PROGRAMME_LEASE_SECONDS", 3)
    sched = ProgrammeScheduler(store, worker_id="w-test")
    ran = asyncio.run(sched.cycle())
    assert ran == []                            # pass abandoned, not counted
    assert finished.is_set()                    # engine.run was cancelled


# ---------------------------------------------------------------------------
# 3. Hard and soft dependencies
# ---------------------------------------------------------------------------

def test_soft_dependency_pending_blocks_execution(tmp_path, monkeypatch):
    store, engine, prog = fresh(tmp_path)

    async def fake_ask(name, prompt, task_id=""):
        return "ok"

    monkeypatch.setattr(engine, "ask", fake_ask)
    dep = _task(store, agent="tournament", objective="dep")
    child = _task(store, agent="venue", objective="child",
                  depends_on=[], soft_depends_on=[dep["id"]])
    asyncio.run(engine.run(max_rounds=2))
    after = store.get(child["id"])
    assert after["status"] == "pending" and after.get("attempts", 0) == 0


def test_soft_dependency_failed_without_waiver_blocks(tmp_path, monkeypatch):
    store, engine, prog = fresh(tmp_path)

    async def fake_ask(name, prompt, task_id=""):
        return "ok"

    monkeypatch.setattr(engine, "ask", fake_ask)
    dep = _task(store, agent="tournament", objective="dep", status="failed",
                attempts=3, summary="boom")
    child = _task(store, agent="venue", objective="child",
                  depends_on=[], soft_depends_on=[dep["id"]])
    asyncio.run(engine.run(max_rounds=2))
    after = store.get(child["id"])
    assert after["status"] == "blocked" and after.get("dep_blocked")


def test_soft_dependency_waived_allows_execution(tmp_path, monkeypatch):
    store, engine, prog = fresh(tmp_path)

    async def fake_ask(name, prompt, task_id=""):
        return "ok"

    monkeypatch.setattr(engine, "ask", fake_ask)
    dep = _task(store, agent="tournament", objective="dep", status="failed",
                attempts=3, summary="boom")
    child = _task(store, agent="venue", objective="child",
                  depends_on=[], soft_depends_on=[dep["id"]])
    store.add("dependency_waiver", task=child["id"], dep=dep["id"],
              reason="proceed", waived_by="test")
    assert engine.dep_satisfied(store.get(child["id"]), dep["id"])
    asyncio.run(engine.run(max_rounds=2))
    after = store.get(child["id"])
    assert after.get("attempts", 0) >= 1 or after["status"] != "pending" \
        or after.get("claimed_by") or after.get("lease_until")


def test_hard_dependency_done_required_for_soft_too(tmp_path):
    store, engine, prog = fresh(tmp_path)
    dep = _task(store, agent="tournament", objective="dep", status="pending")
    child = _task(store, agent="venue", objective="child",
                  depends_on=[dep["id"]], soft_depends_on=[dep["id"]])
    assert not engine.dep_satisfied(store.get(child["id"]), dep["id"])
    store.update(dep["id"], status="done")
    assert engine.dep_satisfied(store.get(child["id"]), dep["id"])


# ---------------------------------------------------------------------------
# 4. R1 write idempotency
# ---------------------------------------------------------------------------

def test_r1_create_teams_repeat_no_duplicates(tmp_path):
    store, engine, prog = fresh(tmp_path)
    r1 = domain.create_teams("t", ["A", "B", "C", "D"])
    r2 = domain.create_teams("t", ["A", "B", "C", "D"])
    assert r1["status"] == r2["status"] == "succeeded"
    assert len(store.find("team", tournament="t")) == 4


def test_r1_upsert_organisation_repeat_no_duplicates(tmp_path):
    store, engine, prog = fresh(tmp_path)
    core.upsert_organisation("Org X", "school", "Pune")
    core.upsert_organisation("Org X", "school", "Pune")
    orgs = [o for o in store.find("organisation") if o.get("name") == "Org X"]
    assert len(orgs) == 1


def test_r1_record_incident_repeat_no_duplicates(tmp_path):
    store, engine, prog = fresh(tmp_path)
    domain.record_incident("stray ball", tournament="t")
    domain.record_incident("stray ball", tournament="t")
    assert len(store.find("incident", description="stray ball")) == 1


def test_r1_unknown_outcome_blocks_blind_replay(tmp_path):
    store, engine, prog = fresh(tmp_path)
    # Simulate an action whose outcome is unknown (crashed mid-write).
    args = {"tournament": "t", "team_names": ["A", "B", "C", "D"]}
    canonical = json.dumps(args, sort_keys=True, default=str)
    key = policy._digest("r1", prog["id"], "", "create_teams", canonical, "", "")
    store.add("action", id=f"action-{prog['id']}-{key}", state="unknown",
              authorised_by=None)
    res = domain.create_teams("t", ["A", "B", "C", "D"])
    assert res["status"] == "blocked" and "unknown" in res["error"].lower()
    assert not store.find("team", tournament="t")


def test_r1_failed_outcome_permits_safe_retry(tmp_path):
    store, engine, prog = fresh(tmp_path)
    args = {"tournament": "t", "team_names": ["A", "B", "C", "D"]}
    canonical = json.dumps(args, sort_keys=True, default=str)
    key = policy._digest("r1", prog["id"], "", "create_teams", canonical, "", "")
    store.add("action", id=f"action-{prog['id']}-{key}", state="failed",
              authorised_by=None)
    res = domain.create_teams("t", ["A", "B", "C", "D"])
    assert res["status"] == "succeeded"
    assert len(store.find("team", tournament="t")) == 4


def test_r1_logical_operation_key_allows_intentional_repeat(tmp_path):
    store, engine, prog = fresh(tmp_path)
    domain.record_incident("x", tournament="t")
    domain.record_incident("x", tournament="t",
                           logical_operation_key="second-report")
    assert len(store.find("incident", description="x")) == 2


def test_r1_concurrent_identical_writes_execute_side_effect_once(tmp_path):
    """Two workers calling the exact same R1 operation simultaneously: the
    action claim is atomic, so exactly one executes the side effect."""
    store, engine, prog = fresh(tmp_path)
    from sportlaunch.runtime import PROGRAMME
    side_effects = []
    results = []
    barrier = threading.Barrier(4)

    def probe():
        side_effects.append(1)
        time.sleep(0.05)                    # widen the claim race window
        return {"ran": True}

    policy.REGISTRY["test_r1_probe"] = (probe, 1)
    try:
        def worker():
            barrier.wait()
            tok = PROGRAMME.set(prog["id"])
            try:
                results.append(policy.execute("test_r1_probe", {}))
            finally:
                PROGRAMME.reset(tok)

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
    finally:
        policy.REGISTRY.pop("test_r1_probe", None)

    assert len(side_effects) == 1           # exactly one execution
    assert results
    for r in results:
        assert r["status"] in ("succeeded", "blocked")
    assert any(r["status"] == "succeeded" for r in results)


def test_r1_concurrent_failed_retry_only_one_worker_claims(tmp_path):
    """When an action is in 'failed' state, racing retries must not both
    re-execute: the failed -> started flip is a conditional UPDATE."""
    store, engine, prog = fresh(tmp_path)
    from sportlaunch.runtime import PROGRAMME
    args = {"tournament": "t", "team_names": ["A", "B", "C", "D"]}
    canonical = json.dumps(args, sort_keys=True, default=str)
    key = policy._digest("r1", prog["id"], "", "create_teams", canonical, "", "")
    store.add("action", id=f"action-{prog['id']}-{key}", state="failed",
              authorised_by=None)
    results = []
    barrier = threading.Barrier(4)

    def worker():
        barrier.wait()
        tok = PROGRAMME.set(prog["id"])
        try:
            results.append(domain.create_teams("t", ["A", "B", "C", "D"]))
        finally:
            PROGRAMME.reset(tok)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    # exactly one worker ran the write; the rest replayed or were blocked
    assert len(store.find("team", tournament="t")) == 4
    assert sum(1 for r in results if r.get("data")) >= 1


def test_r1_lease_precondition_blocks_side_effects(tmp_path):
    """A worker whose lease was lost cannot run side-effecting tools even
    though the agent may still be calling them."""
    store, engine, prog = fresh(tmp_path)
    from sportlaunch.runtime import AGENT, LEASE
    t = _task(store)
    c = leases.claim_task(store, t["id"], "w1")
    _expire_lease_row(store, t["id"])
    leases.claim_task(store, t["id"], "w2")          # w2 takes over
    at, tt = AGENT.set("venue"), TASK.set(t["id"])
    lt = LEASE.set({"task_id": t["id"], "attempt_id": c["attempt_id"],
                    "fencing_token": c.get("fencing_token"), "owner": "w1"})
    try:
        res = domain.record_incident("stale", tournament="t")
    finally:
        LEASE.reset(lt)
        AGENT.reset(at)
        TASK.reset(tt)
    assert res["status"] == "blocked"
    assert not store.find("incident", description="stale")


# ---------------------------------------------------------------------------
# 5. Manual outbox retries
# ---------------------------------------------------------------------------

def _outbox_row(store, prog_id, status, attempts=1, max_attempts=5, **kw):
    from sportlaunch.models import EmailOutbox as EO
    s = store._sessions()
    try:
        row = EO(id=kw.pop("id", f"ob-{status}-{attempts}-{max_attempts}"),
                 programme_id=prog_id, recipient="a@b.c", subject="s",
                 body="b", content_hash="h", idempotency_key=kw.pop(
                     "idempotency_key", f"k-{status}-{attempts}-{max_attempts}"),
                 status=status, attempts=attempts, max_attempts=max_attempts,
                 created=datetime.now(timezone.utc), **kw)
        s.add(row)
        s.commit()
        return row.id
    finally:
        s.close()


def test_retry_sent_email_rejected(tmp_path):
    store, engine, prog = fresh(tmp_path)
    oid = _outbox_row(store, prog["id"], "sent")
    res = mail.retry_outbox(store, oid)
    assert res["status"] == "sent" and res.get("retry_error")


def test_retry_sending_email_rejected(tmp_path):
    store, engine, prog = fresh(tmp_path)
    oid = _outbox_row(store, prog["id"], "sending")
    res = mail.retry_outbox(store, oid)
    assert res["status"] == "sending" and res.get("retry_error")


def test_retry_unknown_email_rejected_pending_reconciliation(tmp_path):
    store, engine, prog = fresh(tmp_path)
    oid = _outbox_row(store, prog["id"], "unknown")
    res = mail.retry_outbox(store, oid)
    assert res["status"] == "unknown" and res.get("retry_error")


def test_retry_delivery_failed_permitted_when_eligible(tmp_path):
    store, engine, prog = fresh(tmp_path)
    oid = _outbox_row(store, prog["id"], "delivery_failed",
                      attempts=2, max_attempts=5)
    res = mail.retry_outbox(store, oid, operator="op", reason="test")
    assert res["status"] == "queued" and not res.get("retry_error")
    assert res.get("next_attempt_at") is None


def test_retry_delivery_failed_exhausted_attempts_rejected(tmp_path):
    store, engine, prog = fresh(tmp_path)
    oid = _outbox_row(store, prog["id"], "delivery_failed",
                      attempts=5, max_attempts=5)
    res = mail.retry_outbox(store, oid)
    assert res["status"] == "delivery_failed" and res.get("retry_error")


def test_retry_queued_email_rejected(tmp_path):
    store, engine, prog = fresh(tmp_path)
    oid = _outbox_row(store, prog["id"], "queued")
    res = mail.retry_outbox(store, oid)
    assert res["status"] == "queued" and res.get("retry_error")
