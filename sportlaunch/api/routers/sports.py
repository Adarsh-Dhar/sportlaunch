"""Tournament Management v1 endpoints: tournament, teams, fixtures, standings,
venues/bookings and workforce/staffing."""
from fastapi import APIRouter, Depends, HTTPException

from ..deps import current_user, engine_for, get_store, programme_for_user, scoped

router = APIRouter()


def _tool(pid, fn, *args):
    """Run an existing domain tool server-side; returns the unwrapped data."""
    engine_for(pid)
    with scoped(pid):
        res = fn(*args)
    if isinstance(res, dict) and res.get("status") in ("blocked", "failed"):
        raise HTTPException(400, res.get("error") or res.get("status"))
    if isinstance(res, dict) and "data" in res:
        return res.get("data")
    return res


def _first_tournament(st):
    ts = st.find("tournament")
    return ts[0] if ts else None


def _tournament_ref(st):
    """Canonical tournament reference for domain tools: the record id when a
    tournament record exists, else the tournament name on matches/teams."""
    t = _first_tournament(st)
    if t:
        return t.get("id")
    for kind in ("match", "team", "booking", "participant"):
        rows = st.find(kind)
        name = next((r.get("tournament") for r in rows if r.get("tournament")), None)
        if name:
            return name
    return ""


@router.get("/programmes/{pid}/tournament")
def tournament(pid: str, user=Depends(current_user)):
    """Tournament record, teams, fixtures and backend-computed standings."""
    programme_for_user(pid, user)
    st = get_store()
    with scoped(pid):
        t = _first_tournament(st)
        teams = st.find("team")
        matches = st.find("match")
        tid = _tournament_ref(st)
        standings = []
        if tid:
            from ...tools import domain as d
            try:
                standings = _tool(pid, d.calculate_standings, tid) or []
            except HTTPException:
                standings = []
        groups = st.find("group")
        return {"tournament": t, "teams": teams, "matches": matches,
                "tournament_ref": tid,
                "standings": standings, "groups": groups}


@router.get("/programmes/{pid}/venues")
def venues(pid: str, user=Depends(current_user)):
    programme_for_user(pid, user)
    st = get_store()
    with scoped(pid):
        return {
            "venues": st.find("venue"),
            "bookings": st.find("booking"),
            "calendar_events": st.find("calendar_event"),
        }


@router.get("/programmes/{pid}/workforce")
def workforce(pid: str, user=Depends(current_user)):
    """Staff directory, credentials, shift assignments and the deterministic
    staffing matrix/gap analysis for the programme's tournament."""
    programme_for_user(pid, user)
    st = get_store()
    with scoped(pid):
        t = _first_tournament(st)
        tid = _tournament_ref(st)
        out = {
            "staff": st.find("staff"),
            "credentials": st.find("staff_credential"),
            "assignments": st.find("assignment"),
            "availability_requests": st.find("availability_request"),
            "tournament": t,
        }
        if tid:
            from ...tools import domain as d
            out["matrix"] = _tool(pid, d.staffing_matrix, tid)
            try:
                out["gaps"] = _tool(pid, d.build_staffing_matrix, tid)
            except HTTPException:
                out["gaps"] = None
    return out
