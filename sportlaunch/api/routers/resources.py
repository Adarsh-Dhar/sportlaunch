"""Resources & Safety v1 endpoints: finance, procurement, safety/medical,
operations and impact reporting."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..deps import current_user, engine_for, get_store, programme_for_user, scoped
from ... import auth as authn

router = APIRouter()


def _first_tournament(st):
    ts = st.find("tournament")
    return ts[0] if ts else None


def _tournament_ref(st):
    """Tournament record id, else the tournament name carried by scoped records."""
    t = _first_tournament(st)
    if t:
        return t.get("id")
    for kind in ("match", "team", "booking", "participant"):
        rows = st.find(kind)
        name = next((r.get("tournament") for r in rows if r.get("tournament")), None)
        if name:
            return name
    return ""


def _tool(pid, fn, *args):
    engine_for(pid)
    with scoped(pid):
        res = fn(*args)
    if isinstance(res, dict) and res.get("status") in ("blocked", "failed"):
        raise HTTPException(400, res.get("error") or res.get("status"))
    if isinstance(res, dict) and "data" in res:
        return res.get("data")
    return res


# -- finance ------------------------------------------------------------------

@router.get("/programmes/{pid}/finance")
def finance(pid: str, user=Depends(current_user)):
    programme_for_user(pid, user)
    st = get_store()
    with scoped(pid):
        prog = (st.find("programme") or [{}])[0]
        out = {
            "programme_budget": prog.get("budget"),
            "budget_lines": st.find("budget"),
            "obligations": st.find("obligation"),
            "commitments": st.find("commitment"),
            "invoices": st.find("invoice"),
            "orders": st.find("order"),
        }
    try:
        from ...tools import domain as d
        res = _tool(pid, d.get_budget_balance)
        out["summary"] = res
    except HTTPException as exc:
        out["summary"] = {"error": str(exc.detail)}
    return out


# -- procurement ---------------------------------------------------------------

@router.get("/programmes/{pid}/procurement")
def procurement(pid: str, user=Depends(current_user)):
    programme_for_user(pid, user)
    st = get_store()
    with scoped(pid):
        return {
            "orders": st.find("order"),
            "purchase_orders": st.find("purchase_order"),
            "equipment_requirements": st.find("equipment_requirement"),
            "quotes": st.find("quote"),
            "deliveries": st.find("delivery"),
            "suppliers": [o for o in st.find("organisation")
                          if o.get("category") == "supplier"],
        }


# -- safety --------------------------------------------------------------------

@router.get("/programmes/{pid}/safety")
def safety(pid: str, user=Depends(current_user)):
    """Structured safety readiness: checklist, readiness plan, risk assessments,
    medical coverage, credentials, weather, incidents and sign-offs."""
    programme_for_user(pid, user)
    st = get_store()
    with scoped(pid):
        t = _first_tournament(st)
        tid = _tournament_ref(st)
        out = {
            "tournament": t,
            "tournament_ref": tid,
            "risk_assessments": st.find("risk_assessment"),
            "medical_bookings": st.find("medical_booking"),
            "medical_credentials": st.find("medical_credential"),
            "medical_quotes": st.find("medical_quote"),
            "weather_checks": st.find("weather_check"),
            "emergency_plans": st.find("emergency_plan"),
            "emergency_contacts": st.find("emergency_contacts"),
            "incidents": st.find("incident"),
            "signoffs": st.find("signoff"),
            "venue_docs": st.find("venue_doc"),
            "checklist": {},
            "readiness_plan": None,
            "medical_coverage": None,
        }
        if tid:
            from ...tools import domain as d
            try:
                out["checklist"] = _tool(pid, d.create_safety_checklist, tid)
            except HTTPException:
                pass
            try:
                out["readiness_plan"] = _tool(pid, d.safety_readiness_plan, tid)
            except HTTPException:
                pass
            try:
                out["medical_coverage"] = _tool(pid, d.check_medical_coverage, tid)
            except HTTPException:
                pass
    return out


# -- operations -----------------------------------------------------------------

@router.get("/programmes/{pid}/operations")
def operations(pid: str, user=Depends(current_user)):
    programme_for_user(pid, user)
    st = get_store()
    with scoped(pid):
        return {
            "run_sheets": st.find("run_sheet"),
            "checkins": st.find("checkin"),
            "incidents": st.find("incident"),
            "calendar_events": st.find("calendar_event"),
            "broadcasts": st.find("broadcast"),
        }


class RunSheetIn(BaseModel):
    tournament: str = ""


@router.post("/programmes/{pid}/operations/run-sheet")
def generate_run_sheet(pid: str, body: RunSheetIn, user=Depends(current_user)):
    """Generate a run sheet through the domain tool — it enforces safety
    sign-off itself and returns the reason when blocked."""
    programme_for_user(pid, user)
    if not authn.has_capability(user, "operations"):
        raise HTTPException(403, "missing capability: operations")
    from ...tools import domain as d
    st = get_store()
    with scoped(pid):
        t = _first_tournament(st)
        tid = body.tournament or _tournament_ref(st)
    if not tid:
        raise HTTPException(400, "no tournament for this programme")
    return _tool(pid, d.create_run_sheet, tid)


# -- impact ---------------------------------------------------------------------

@router.get("/programmes/{pid}/impact")
def impact(pid: str, user=Depends(current_user)):
    programme_for_user(pid, user)
    st = get_store()
    with scoped(pid):
        out = {"reports": st.find("report"), "impact_reports": st.find("impact_report")}
    try:
        from ...tools import domain as d
        res = _tool(pid, d.calculate_impact)
        out["metrics"] = res
    except HTTPException as exc:
        out["metrics"] = {"error": str(exc.detail)}
    return out
