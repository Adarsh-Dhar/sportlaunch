"""Core v1 endpoints: session user, programmes, overview, lifecycle."""
import os

from fastapi import APIRouter, Depends, HTTPException, Request

from ... import auth as authn
from ..deps import (approval_context, current_user, engine_for,
                    get_store, launch, programme_for_user, programme_or_404,
                    running_programmes, scoped)
from ..schemas import (OverviewOut, ProgrammeCreateIn, ProgrammeOut,
                       ProgrammeSettingsIn, ResumeIn, UserOut)

router = APIRouter()


@router.get("/me", response_model=UserOut)
def me(user=Depends(current_user)):
    return user


@router.get("/programmes", response_model=list[ProgrammeOut])
def programmes(request: Request, user=Depends(current_user)):
    st = get_store()
    with scoped(None):
        return authn.user_programmes(st, user)


@router.post("/programmes", response_model=dict)
def create_programme(request: Request, body: ProgrammeCreateIn,
                     user=Depends(current_user)):
    """Start a new programme — same path as the legacy /api/start."""
    if not (os.environ.get("GOOGLE_API_KEY")
            or os.environ.get("GOOGLE_GENAI_USE_VERTEXAI")):
        raise HTTPException(400, "Set GOOGLE_API_KEY first")
    st = get_store()
    tenant_id = None if authn.is_admin(user) else user.get("tenant_id")
    key = f"new:{body.goal[:40]}"
    running = running_programmes()
    import threading
    from ...ui import locks_guard
    with locks_guard:
        if key in running:
            raise HTTPException(409, "a programme with this goal is already starting")
        running.add(key)

    def worker():
        try:
            from ...adapters import Live, Simulator
            from ...engine import Engine
            import asyncio
            adapter = Live(st) if body.live else Simulator(st)
            asyncio.run(Engine(st, adapter).start(body.goal, body.budget,
                                                  tenant_id=tenant_id))
        finally:
            running.discard(key)
    threading.Thread(target=worker, daemon=True).start()
    return {"ok": True}


@router.get("/programmes/{pid}", response_model=ProgrammeOut)
def programme_detail(pid: str, user=Depends(current_user)):
    programme_for_user(pid, user)
    with scoped(pid):
        rec = get_store().find("programme")
    if not rec:
        raise HTTPException(404, f"unknown programme {pid!r}")
    return rec[0]


@router.post("/programmes/{pid}/resume", response_model=dict)
def resume(pid: str, body: ResumeIn, user=Depends(current_user)):
    if body.programme != pid:
        raise HTTPException(400, "programme mismatch")
    if not (os.environ.get("GOOGLE_API_KEY")
            or os.environ.get("GOOGLE_GENAI_USE_VERTEXAI")):
        raise HTTPException(400, "Set GOOGLE_API_KEY first")
    programme_for_user(pid, user)

    async def go(engine):
        await engine.run()
    launch(pid, lambda e: go(e))
    return {"ok": True}


@router.patch("/programmes/{pid}/settings", response_model=ProgrammeOut)
def update_settings(pid: str, body: ProgrammeSettingsIn,
                    user=Depends(current_user)):
    """Update operator-editable programme settings: goal, budget, mode.

    tenant_id and the programme id can never be changed here. Every mutation
    writes an audit entry. Switching to live mode enables real external side
    effects, so it requires a platform admin and explicit confirmation.
    """
    programme_for_user(pid, user)
    if not authn.has_capability(user, "programme_settings"):
        raise HTTPException(403, "missing capability: programme_settings")

    st = get_store()
    with scoped(pid):
        prog = (st.find("programme") or [None])[0]
        if prog is None:
            raise HTTPException(404, f"unknown programme {pid!r}")

        changes = {}
        if body.goal is not None:
            goal = body.goal.strip()
            if not goal:
                raise HTTPException(400, "goal cannot be empty")
            changes["goal"] = goal
        if body.budget is not None:
            if body.budget < 0:
                raise HTTPException(400, "budget cannot be negative")
            changes["budget"] = body.budget
        if body.mode is not None:
            if body.mode not in ("demo", "live"):
                raise HTTPException(400, "mode must be 'demo' or 'live'")
            if body.mode == "live" and prog.get("mode") != "live":
                if not authn.is_admin(user):
                    raise HTTPException(
                        403, "switching to live mode requires a platform admin")
                if not body.confirm_live:
                    raise HTTPException(
                        400, "confirm_live=true is required to enable live mode")
            changes["mode"] = body.mode

        if changes:
            st.update(pid, **changes)
            st.add("audit", agent="operator", task="",
                   tool="programme_settings",
                   args={"programme": pid, **changes},
                   result={"status": "ok", "by": user.get("email")})
            prog = st.get(pid)
        return prog


@router.get("/programmes/{pid}/overview", response_model=OverviewOut)
def overview(pid: str, user=Depends(current_user)):
    """Programme-wide metrics computed from real store records only."""
    programme_for_user(pid, user)
    engine = engine_for(pid)          # binds RT.store/adapter for domain reads
    st = engine.store
    with scoped(pid):
        prog = (st.find("programme") or [None])[0]
        if prog is None:
            raise HTTPException(404, f"unknown programme {pid!r}")
        tasks = st.find("task")
        approvals = st.find("approval")
        questions = st.find("question")
        interactions = st.find("interaction")
        audit = st.find("audit")
        events = st.find("event")

        task_counts = {}
        agent_counts = {}
        for t in tasks:
            task_counts[t.get("status") or "unknown"] = \
                task_counts.get(t.get("status") or "unknown", 0) + 1
            agent_counts[t.get("agent") or "?"] = \
                agent_counts.get(t.get("agent") or "?", 0) + 1

        pending_approvals = [a for a in approvals
                             if a.get("decision") == "pending"
                             and not a.get("superseded")]
        open_questions = [q for q in questions if not q.get("answer")]

        teams = st.find("team")
        matches = st.find("match")

        # Budget summary via the finance domain read tool (R0, audited).
        # Domain tools return policy envelopes — unwrap data, surface errors.
        budget = {}
        try:
            from ...tools import domain as d
            res = d.get_budget_balance()
            if isinstance(res, dict) and res.get("status") in ("blocked", "failed"):
                budget = {"error": res.get("error") or res.get("status")}
            elif isinstance(res, dict) and "data" in res:
                budget = res.get("data") or {}
            elif isinstance(res, dict):
                budget = res
        except Exception as exc:
            budget = {"error": str(exc)}

        # Safety: per-check status for the canonical tournament, if any.
        safety = {"checks": {}, "readiness": "no tournament"}
        tournaments = st.find("tournament")
        if tournaments:
            t = tournaments[0]
            tid = t.get("id") or t.get("tournament_id") or ""
            try:
                from ...tools import domain as d
                res = d.create_safety_checklist(tid)
                if isinstance(res, dict) and "data" in res:
                    res = res.get("data")
                safety["checks"] = res if isinstance(res, dict) else {}
                try:
                    d._safety_ready(tid)
                    safety["readiness"] = "ready"
                except Exception as exc:
                    safety["readiness"] = f"blocked: {exc}"
            except Exception as exc:
                safety["error"] = str(exc)

        activity = []
        for i in interactions[-30:]:
            activity.append({"kind": "interaction", "at": i.get("created"),
                             "direction": i.get("direction"),
                             "source": i.get("source"),
                             "text": (i.get("text") or "")[:300],
                             "task": i.get("task")})
        for a in audit[-30:]:
            res = a.get("result") or {}
            activity.append({"kind": "audit", "at": a.get("created"),
                             "agent": a.get("agent"), "task": a.get("task"),
                             "tool": a.get("tool"),
                             "status": res.get("status") if isinstance(res, dict) else None,
                             "text": (res.get("error") if isinstance(res, dict) else None)
                             or (a.get("tool") or "")})
        for e in events[-20:]:
            activity.append({"kind": "event", "at": e.get("created"),
                             "source": e.get("source"),
                             "text": (e.get("text") or "")[:300]})
        activity.sort(key=lambda x: x.get("at") or "", reverse=True)

        return {
            "programme": prog,
            "running": pid in running_programmes(),
            "tasks": task_counts,
            "agents": agent_counts,
            "pending_approvals": len(pending_approvals),
            "pending_questions": len(open_questions),
            "teams": len(teams),
            "matches": len(matches),
            "budget": budget,
            "safety": safety,
            "recent_activity": activity[:40],
        }
