"""Command Centre v1 endpoints: agents, tasks, approvals, questions, activity."""
from fastapi import APIRouter, Depends, HTTPException

from pydantic import BaseModel

from ..deps import (approval_context, current_user, engine_for,
                    get_store, programme_for_user, scoped)
from ... import auth as authn
from ..schemas import (ActivityItem, AgentStatus, AnswerIn, ApprovalOut,
                       DecideIn, QuestionOut, TaskDetail, TaskOut)
from ...tools.core import SPECIALISTS

router = APIRouter()

AGENTS = ["director"] + SPECIALISTS


def _agent_role(name):
    from ...agents import SPECS
    if name == "director":
        return "Programme Director"
    return SPECS[name][0] if name in SPECS else name


def _pending(a):
    return a.get("decision") == "pending" and not a.get("superseded")


@router.get("/programmes/{pid}/agents", response_model=list[AgentStatus])
def agents(pid: str, user=Depends(current_user)):
    programme_for_user(pid, user)
    st = get_store()
    with scoped(pid):
        tasks = st.find("task")
        approvals = st.find("approval")
        questions = st.find("question")
        audit = st.find("audit")
        controls = st.find("agent_control")
    latest_control = {}
    for r in controls:
        latest_control[r.get("agent")] = r
    paused_agents = {a for a, r in latest_control.items() if r.get("paused")}
    task_ids = {t["id"] for t in tasks}
    out = []
    for name in AGENTS:
        atasks = [t for t in tasks if t.get("agent") == name]
        statuses = [t.get("status") for t in atasks]
        if any(s == "running" for s in statuses):
            status = "running"
        elif any(s == "needs_approval" for s in statuses):
            status = "waiting"
        elif any(s in ("blocked", "failed") for s in statuses):
            status = "blocked" if "blocked" in statuses else "failed"
        elif atasks and all(s == "done" for s in statuses):
            status = "done"
        elif any(s == "waiting" for s in statuses):
            status = "waiting"
        elif atasks:
            status = "pending"
        else:
            status = "idle"
        agent_audit = [a for a in audit if a.get("agent") == name]
        last = agent_audit[-1] if agent_audit else None
        last_err = None
        if last and isinstance(last.get("result"), dict):
            last_err = last["result"].get("error")
        open_q = [q for q in questions
                  if q.get("task") in task_ids and not q.get("answer")
                  and any(t["id"] == q.get("task") for t in atasks)]
        current = next((t for t in atasks if t.get("status") == "running"), None)
        out.append({
            "name": name, "role": _agent_role(name), "status": status,
            "task_count": len(atasks),
            "running_tasks": sum(1 for s in statuses if s == "running"),
            "pending_approvals": sum(1 for a in approvals
                                     if a.get("agent") == name and _pending(a)),
            "open_questions": len(open_q),
            "last_activity": (last or {}).get("created"),
            "last_error": last_err,
            "current_task": (current or {}).get("id"),
            "current_objective": (current or {}).get("objective"),
            "paused": name in paused_agents,
        })
    return out


def _task_row(t, all_tasks):
    deps = [d for d in (t.get("depends_on") or [])]
    unmet = [d for d in deps
             if next((x for x in all_tasks if x["id"] == d), {}).get("status")
             not in ("done", "cancelled")]
    return {**t, "blockers": unmet}


@router.get("/programmes/{pid}/tasks", response_model=list[TaskOut])
def tasks(pid: str, user=Depends(current_user),
          status: str | None = None, agent: str | None = None):
    programme_for_user(pid, user)
    st = get_store()
    with scoped(pid):
        rows = st.find("task")
    if status:
        rows = [t for t in rows if t.get("status") == status]
    if agent:
        rows = [t for t in rows if t.get("agent") == agent]
    all_rows = st_find_all(pid)
    return [_task_row(t, all_rows) for t in rows]


def st_find_all(pid):
    st = get_store()
    with scoped(pid):
        return st.find("task")


@router.get("/programmes/{pid}/tasks/{task_id}", response_model=TaskDetail)
def task_detail(pid: str, task_id: str, user=Depends(current_user)):
    programme_for_user(pid, user)
    st = get_store()
    with scoped(pid):
        t = st.get(task_id)
        if not t or st.kind_of(task_id) != "task":
            raise HTTPException(404, f"unknown task {task_id!r}")
        all_tasks = st.find("task")
        questions = [q for q in st.find("question") if q.get("task") == task_id]
        approvals = []
        engine = engine_for(pid)
        for a in st.find("approval"):
            if a.get("task") == task_id:
                item = dict(a)
                item["context"] = approval_context(engine, a)
                approvals.append(item)
        audit = [a for a in st.find("audit") if a.get("task") == task_id]
        interactions = [i for i in st.find("interaction") if i.get("task") == task_id]
    row = _task_row(t, all_tasks)
    unmet_names = []
    for d in row.pop("blockers"):
        dep = next((x for x in all_tasks if x["id"] == d), None)
        unmet_names.append(f"{dep.get('agent') if dep else d}: "
                           f"{(dep or {}).get('objective') or d}")
    return {**row, "questions": questions, "approvals": approvals,
            "audit": audit[-100:], "interactions": interactions[-100:],
            "blockers": unmet_names}


class TaskActionIn(BaseModel):
    action: str
    reason: str = ""


@router.post("/programmes/{pid}/tasks/{task_id}/action")
def task_action(pid: str, task_id: str, body: TaskActionIn,
                user=Depends(current_user)):
    """Safe operator interventions that do not bypass durable-task controls."""
    programme_for_user(pid, user)
    st = get_store()
    with scoped(pid):
        task = st.get(task_id)
        if not task or st.kind_of(task_id) != "task":
            raise HTTPException(404, f"unknown task {task_id!r}")
        status = task.get("status")
        actor = getattr(user, "email", "human")
        if body.action == "retry":
            if status not in ("failed", "retry_wait"):
                raise HTTPException(409, "only failed or retry_wait tasks can be retried")
            updated = st.update(task_id, status="pending", attempts=0,
                                next_attempt_at="", claimed_by="", lease_until="",
                                last_error="",
                                notes=list(task.get("notes") or []) +
                                [f"Operator retry by {actor}: {body.reason}"])
        elif body.action == "resume":
            if status not in ("blocked", "waiting"):
                raise HTTPException(409, "only blocked or waiting tasks can be resumed")
            hard_deps = [d for d in (task.get("depends_on") or [])
                         if (st.get(d) or {}).get("status") != "done"]
            if hard_deps:
                raise HTTPException(409, "hard dependencies are not complete")
            updated = st.update(task_id, status="pending", attempts=0,
                                dep_blocked=False,
                                notes=list(task.get("notes") or []) +
                                [f"Operator resume by {actor}: {body.reason}"])
        elif body.action == "cancel":
            if status in ("running",):
                raise HTTPException(409, "running tasks must finish or lose their lease first")
            updated = st.update(task_id, status="cancelled",
                                claimed_by="", lease_until="",
                                notes=list(task.get("notes") or []) +
                                [f"Operator cancellation by {actor}: {body.reason}"])
        else:
            raise HTTPException(400, "action must be retry, resume or cancel")
        st.add("audit", agent="operator", task=task_id, tool=f"task_{body.action}",
               result={"status": "done", "operator": actor, "reason": body.reason})
    return updated


class AgentControlIn(BaseModel):
    paused: bool
    reason: str = ""


@router.post("/programmes/{pid}/agents/{name}/control")
def agent_control(pid: str, name: str, body: AgentControlIn,
                  user=Depends(current_user)):
    """Pause or resume an agent. Pausing stops NEW task turns for that agent;
    in-flight work finishes and replies/approvals keep accumulating. This is
    an operator control, not an agent tool — agents cannot unpause themselves.
    """
    programme_for_user(pid, user)
    if not authn.has_capability(user, "agents"):
        raise HTTPException(403, "missing capability: agents")
    if name not in AGENTS:
        raise HTTPException(404, f"unknown agent {name!r}")
    from ...tools.core import set_agent_paused
    engine_for(pid)
    with scoped(pid):
        rec = set_agent_paused(name, body.paused, body.reason,
                               actor=getattr(user, "email", "human"))
        st = get_store()
        st.add("audit", agent="operator", tool="agent_control",
               result={"agent": name, "paused": body.paused,
                       "reason": body.reason})
    return rec


@router.get("/programmes/{pid}/approvals", response_model=list[ApprovalOut])
def approvals(pid: str, user=Depends(current_user),
              tier: int | None = None, decision: str | None = None):
    programme_for_user(pid, user)
    st = get_store()
    with scoped(pid):
        engine = engine_for(pid)
        rows = []
        for a in st.find("approval"):
            if tier is not None and a.get("tier") != tier:
                continue
            if decision is not None and a.get("decision") != decision:
                continue
            item = dict(a)
            item["context"] = approval_context(engine, a)
            rows.append(item)
    return rows


def _approval_capability(a):
    """Granular capability required to decide this approval, when the action is
    consequential enough to need more than generic programme access."""
    tool = a.get("tool") or ""
    agent = a.get("agent") or ""
    tier = a.get("tier")
    # Tier-2 approvals are outbound-message campaigns: deciding them is a
    # communications act regardless of which domain tool wraps the send.
    if tier == 2:
        return "communications"
    if tool == "request_safety_signoff":
        return "safety_signoff"
    if agent == "safety" or tool in (
            "verify_safety_check", "verify_medical_credentials",
            "record_medical_booking", "book_medical_coverage",
            "verify_venue_documents", "record_weather_decision",
            "designate_event_lead", "acknowledge_incident",
            "verify_staff_qualification"):
        return "safety_evidence"
    if agent == "safeguarding" or tool in (
            "verify_participant_age", "verify_guardian_consent",
            "approve_participant"):
        return "safeguarding"
    if tool in ("execute_payment", "record_commitment") or (
            agent == "finance" and tier == 3):
        return "finance_approvals"
    if tool == "record_pledge":
        return "sponsorship"
    if tool == "place_order" or agent == "procurement":
        return "procurement"
    if tool in ("confirm_booking", "mark_booking_confirmed",
                "cancel_booking", "hold_booking") or agent == "venue":
        return "venues"
    if tool == "verify_match_result":
        return "tournament"
    return None


@router.post("/approvals/{approval_id}/decide", response_model=dict)
def decide(approval_id: str, body: DecideIn, user=Depends(current_user)):
    from ...policy import decide as policy_decide
    st = get_store()
    a = st.get(approval_id)
    if not a or st.kind_of(approval_id) != "approval":
        raise HTTPException(404, f"unknown approval {approval_id!r}")
    pid = a.get("programme_id")
    if pid != body.programme:
        raise HTTPException(400, "programme mismatch")
    programme_for_user(pid, user)
    # Approving is consequential: it authorises the exact stored call, so it
    # requires the domain capability. Rejecting is always allowed for any
    # programme member — it only blocks the action and can never cause harm.
    if body.approve:
        required = _approval_capability(a)
        if required and not authn.has_capability(user, required):
            raise HTTPException(403, f"missing capability: {required}")
    engine_for(pid)                     # binds RT.store/adapter for decide()
    try:
        result = policy_decide(approval_id, body.approve)
    except Exception as exc:
        raise HTTPException(400, str(exc))
    return {"ok": True, "result": result}


@router.get("/programmes/{pid}/questions", response_model=list[QuestionOut])
def questions(pid: str, user=Depends(current_user),
              open_only: bool = False):
    programme_for_user(pid, user)
    st = get_store()
    with scoped(pid):
        rows = st.find("question")
    if open_only:
        rows = [q for q in rows if not q.get("answer")]
    return rows


@router.post("/questions/{question_id}/answer", response_model=dict)
def answer(question_id: str, body: AnswerIn,
           user=Depends(current_user)):
    st = get_store()
    q = st.get(question_id)
    if not q or st.kind_of(question_id) != "question":
        raise HTTPException(404, f"unknown question {question_id!r}")
    pid = q.get("programme_id")
    if pid != body.programme:
        raise HTTPException(400, "programme mismatch")
    programme_for_user(pid, user)
    with scoped(pid):
        q = st.update(question_id, answer=body.text)
        task = st.get(q["task"]) if q.get("task") else None
        if task:
            st.update(task["id"], status="pending", attempts=0,
                      notes=(task.get("notes") or [])
                      + [f"{q['text']} -> {body.text}"])
        else:
            st.add("event", source="human",
                   text=f"{q['text']} -> {body.text}",
                   task="", handled=False, simulated=True)
    return {"ok": True}


@router.get("/programmes/{pid}/activity", response_model=list[ActivityItem])
def activity(pid: str, user=Depends(current_user), limit: int = 200):
    """Merged timeline of interactions, tool audit entries and human events."""
    programme_for_user(pid, user)
    st = get_store()
    with scoped(pid):
        items = []
        for i in st.find("interaction"):
            items.append({"kind": "interaction", "at": i.get("created"),
                          "direction": i.get("direction"),
                          "source": i.get("source"),
                          "text": (i.get("text") or "")[:500],
                          "task": i.get("task")})
        for a in st.find("audit"):
            res = a.get("result") or {}
            items.append({"kind": "audit", "at": a.get("created"),
                          "agent": a.get("agent"), "task": a.get("task"),
                          "tool": a.get("tool"),
                          "status": res.get("status") if isinstance(res, dict) else None,
                          "text": (res.get("error") if isinstance(res, dict) else None)
                          or ""})
        for e in st.find("event"):
            items.append({"kind": "event", "at": e.get("created"),
                          "source": e.get("source"),
                          "text": (e.get("text") or "")[:500],
                          "task": e.get("task")})
    items.sort(key=lambda x: x.get("at") or "", reverse=True)
    return items[: max(1, min(limit, 1000))]


@router.get("/programmes/{pid}/logs")
def logs(pid: str, user=Depends(current_user), limit: int = 300):
    """Live run log: engine/scheduler events persisted as 'run_log' records,
    newest first. Powers the Live Logs console view."""
    programme_for_user(pid, user)
    st = get_store()
    with scoped(pid):
        rows = st.find("run_log")
    rows.sort(key=lambda r: r.get("created") or "", reverse=True)
    return rows[: max(1, min(limit, 1000))]
