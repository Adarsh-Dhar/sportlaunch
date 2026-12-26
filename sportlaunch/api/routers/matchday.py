"""Matchday v1 endpoints: Control Tower readiness, disruptions, recovery
plans, rehearsals, evidence pack and public portal tokens."""
import json

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel

from ..deps import current_user, engine_for, get_store, programme_for_user, scoped
from ... import auth as authn
from ...matchday import disruptions, evidence, portal, readiness, recovery, rehearsal

router = APIRouter()


def _require(user, capability):
    if not authn.has_capability(user, capability):
        raise HTTPException(403, f"missing capability: {capability}")


def _live_mode(engine):
    return not getattr(engine.adapter, "simulated", True)


def _resolve_tournament(st):
    """Canonical tournament ref for the programme (record id preferred)."""
    ts = st.find("tournament")
    if ts:
        return ts[0].get("name") or ts[0].get("canonical_name") or ts[0]["id"]
    for kind in ("match", "team", "booking", "participant"):
        for r in st.find(kind):
            if r.get("tournament"):
                return r["tournament"]
    return ""


# -- Matchday Control Tower -----------------------------------------------------

@router.get("/programmes/{pid}/matchday/tournament")
def matchday_tournament(pid: str, user=Depends(current_user)):
    """Tournament-wide readiness plus per-match detail and section rollups."""
    programme_for_user(pid, user)
    engine = engine_for(pid)
    st = get_store()
    with scoped(pid):
        tref = _resolve_tournament(st)
        if not tref:
            raise HTTPException(404, "no tournament in this programme")
        try:
            return readiness.calculate_tournament_readiness(
                tref, store=st, live_mode=_live_mode(engine))
        except KeyError as exc:
            raise HTTPException(404, str(exc))


@router.get("/programmes/{pid}/matchday/summary")
def matchday_summary(pid: str, user=Depends(current_user)):
    programme_for_user(pid, user)
    engine = engine_for(pid)
    st = get_store()
    with scoped(pid):
        tref = _resolve_tournament(st)
        if not tref:
            raise HTTPException(404, "no tournament in this programme")
        try:
            return readiness.get_tournament_readiness_summary(
                tref, store=st, live_mode=_live_mode(engine))
        except KeyError as exc:
            raise HTTPException(404, str(exc))


@router.get("/programmes/{pid}/matchday/matches/{match_id}")
def matchday_match(pid: str, match_id: str, user=Depends(current_user)):
    programme_for_user(pid, user)
    engine = engine_for(pid)
    st = get_store()
    with scoped(pid):
        try:
            return readiness.calculate_match_readiness(
                match_id, store=st, live_mode=_live_mode(engine))
        except KeyError as exc:
            raise HTTPException(404, str(exc))


# -- Disruptions -----------------------------------------------------------------

class DisruptionIn(BaseModel):
    kind: str
    tournament: str = ""
    on_date: str = ""
    today: str = ""
    match_id: str = ""
    contact_id: str = ""
    role: str = ""
    booking_id: str = ""
    venue_id: str = ""
    order_id: str = ""
    alert: str = ""
    description: str = ""
    dedupe_key: str = ""


@router.get("/programmes/{pid}/disruptions")
def list_disruptions(pid: str, user=Depends(current_user), status: str = "",
                     tournament: str = ""):
    programme_for_user(pid, user)
    engine_for(pid)
    st = get_store()
    with scoped(pid):
        return disruptions.list_disruptions(store=st, status=status or None,
                                            tournament=tournament or None)


@router.post("/programmes/{pid}/disruptions")
def report_disruption(pid: str, body: DisruptionIn, user=Depends(current_user)):
    programme_for_user(pid, user)
    _require(user, "operations")
    engine_for(pid)
    st = get_store()
    with scoped(pid):
        try:
            return disruptions.report_disruption(
                body.kind, store=st, reported_by=getattr(user, "email", "human"),
                **body.model_dump(exclude={"kind"}))
        except ValueError as exc:
            raise HTTPException(400, str(exc))


@router.get("/programmes/{pid}/disruptions/{disruption_id}")
def get_disruption(pid: str, disruption_id: str, user=Depends(current_user)):
    programme_for_user(pid, user)
    engine_for(pid)
    st = get_store()
    with scoped(pid):
        try:
            d = disruptions.get_disruption(disruption_id, store=st)
            d["affected_now"] = disruptions.affected_match_ids(d, store=st)
            return d
        except KeyError as exc:
            raise HTTPException(404, str(exc))


@router.post("/programmes/{pid}/disruptions/{disruption_id}/plan")
def disruption_plan(pid: str, disruption_id: str, user=Depends(current_user)):
    programme_for_user(pid, user)
    _require(user, "operations")
    engine_for(pid)
    st = get_store()
    with scoped(pid):
        try:
            return recovery.generate_recovery_plan(disruption_id, store=st)
        except KeyError as exc:
            raise HTTPException(404, str(exc))


# -- Recovery plans & approvals ---------------------------------------------------

@router.get("/programmes/{pid}/recovery-plans")
def recovery_plans(pid: str, user=Depends(current_user), disruption_id: str = ""):
    programme_for_user(pid, user)
    engine_for(pid)
    st = get_store()
    with scoped(pid):
        return recovery.list_recovery_plans(store=st,
                                            disruption_id=disruption_id or None)


@router.get("/programmes/{pid}/recovery-plans/{plan_id}")
def recovery_plan(pid: str, plan_id: str, user=Depends(current_user)):
    programme_for_user(pid, user)
    engine_for(pid)
    st = get_store()
    with scoped(pid):
        try:
            return recovery.get_recovery_plan(plan_id, store=st)
        except KeyError as exc:
            raise HTTPException(404, str(exc))


class RecoveryApprovalIn(BaseModel):
    action_key: str


@router.post("/programmes/{pid}/recovery-plans/{plan_id}/request-approval")
def request_recovery_approval(pid: str, plan_id: str, body: RecoveryApprovalIn,
                              user=Depends(current_user)):
    programme_for_user(pid, user)
    _require(user, "operations")
    engine_for(pid)
    st = get_store()
    with scoped(pid):
        try:
            return recovery.request_recovery_approval(
                plan_id, body.action_key, store=st,
                requested_by=getattr(user, "email", "human"))
        except KeyError as exc:
            raise HTTPException(404, str(exc))


class RecoveryDecideIn(BaseModel):
    approve: bool


@router.post("/programmes/{pid}/recovery/{approval_id}/decide")
def decide_recovery(pid: str, approval_id: str, body: RecoveryDecideIn,
                    user=Depends(current_user)):
    programme_for_user(pid, user)
    _require(user, "recovery_approvals")
    engine_for(pid)
    st = get_store()
    with scoped(pid):
        try:
            return recovery.decide_recovery_approval(
                approval_id, body.approve, store=st,
                decided_by=getattr(user, "email", "human"))
        except KeyError as exc:
            raise HTTPException(404, str(exc))
        except ValueError as exc:
            raise HTTPException(400, str(exc))


# -- Rehearsal mode -----------------------------------------------------------------

class RehearsalIn(BaseModel):
    name: str = ""


class RehearsalDisruptionIn(BaseModel):
    kind: str
    tournament: str = ""
    on_date: str = ""
    today: str = ""
    match_id: str = ""
    contact_id: str = ""
    role: str = ""
    booking_id: str = ""
    venue_id: str = ""
    order_id: str = ""
    alert: str = ""
    description: str = ""
    dedupe_key: str = ""


@router.post("/programmes/{pid}/rehearsals")
def create_rehearsal(pid: str, body: RehearsalIn, user=Depends(current_user)):
    programme_for_user(pid, user)
    _require(user, "operations")
    engine_for(pid)
    st = get_store()
    with scoped(pid):
        return _public_rehearsal(
            rehearsal.create_rehearsal(body.name, store=st,
                                      created_by=getattr(user, "email", "human")))


def _public_rehearsal(rec):
    """Rehearsal record without the bulky embedded snapshot — callers only
    need metadata; the snapshot is never sent to the client."""
    return {k: v for k, v in rec.items() if k != "snapshot"}


@router.get("/programmes/{pid}/rehearsals")
def rehearsals(pid: str, user=Depends(current_user)):
    programme_for_user(pid, user)
    engine_for(pid)
    st = get_store()
    with scoped(pid):
        return [_public_rehearsal(r) for r in rehearsal.list_rehearsals(store=st)]


@router.get("/programmes/{pid}/rehearsals/{rehearsal_id}")
def get_rehearsal(pid: str, rehearsal_id: str, user=Depends(current_user)):
    programme_for_user(pid, user)
    engine_for(pid)
    st = get_store()
    with scoped(pid):
        try:
            rec = rehearsal.get_rehearsal(rehearsal_id, store=st)
            # strip the bulky snapshot from the detail view; offer it separately
            return {k: v for k, v in rec.items() if k != "snapshot"} | {
                "snapshot_kinds": sorted((rec.get("snapshot") or {}).keys())}
        except KeyError as exc:
            raise HTTPException(404, str(exc))


@router.post("/programmes/{pid}/rehearsals/{rehearsal_id}/discard")
def discard_rehearsal(pid: str, rehearsal_id: str, user=Depends(current_user)):
    programme_for_user(pid, user)
    _require(user, "operations")
    engine_for(pid)
    st = get_store()
    with scoped(pid):
        try:
            return _public_rehearsal(rehearsal.discard_rehearsal(rehearsal_id, store=st))
        except KeyError as exc:
            raise HTTPException(404, str(exc))


@router.post("/programmes/{pid}/rehearsals/{rehearsal_id}/disruptions")
def rehearsal_disruption(pid: str, rehearsal_id: str, body: RehearsalDisruptionIn,
                         user=Depends(current_user)):
    programme_for_user(pid, user)
    _require(user, "operations")
    engine_for(pid)
    st = get_store()
    with scoped(pid):
        try:
            rec, d = rehearsal.inject_disruption(
                rehearsal_id, body.kind, store=st,
                reported_by=getattr(user, "email", "human"),
                **body.model_dump(exclude={"kind"}))
            return {"rehearsal": {k: v for k, v in rec.items() if k != "snapshot"},
                    "disruption": d}
        except KeyError as exc:
            raise HTTPException(404, str(exc))
        except ValueError as exc:
            raise HTTPException(400, str(exc))


@router.post("/programmes/{pid}/rehearsals/{rehearsal_id}/disruptions/{disruption_id}/rehearse")
def rehearsal_recover(pid: str, rehearsal_id: str, disruption_id: str,
                      user=Depends(current_user), approve: bool = True):
    programme_for_user(pid, user)
    _require(user, "operations")
    engine_for(pid)
    st = get_store()
    with scoped(pid):
        try:
            rec, plan, results = rehearsal.rehearse_recovery(
                rehearsal_id, disruption_id, store=st, approve=approve)
            return {"rehearsal_status": rec.get("status"), "plan": plan,
                    "results": results, "simulated": True}
        except KeyError as exc:
            raise HTTPException(404, str(exc))


@router.get("/programmes/{pid}/rehearsals/{rehearsal_id}/compare")
def rehearsal_compare(pid: str, rehearsal_id: str, user=Depends(current_user),
                      tournament: str = ""):
    programme_for_user(pid, user)
    _require(user, "operations")
    engine_for(pid)
    st = get_store()
    with scoped(pid):
        try:
            return rehearsal.compare_rehearsal(rehearsal_id,
                                               tournament=tournament or None, store=st)
        except KeyError as exc:
            raise HTTPException(404, str(exc))


# -- Evidence pack -----------------------------------------------------------------

@router.get("/programmes/{pid}/evidence-pack")
def evidence_pack(pid: str, user=Depends(current_user), tournament: str = "",
                  download: str = ""):
    programme_for_user(pid, user)
    _require(user, "evidence_export")
    engine_for(pid)
    st = get_store()
    with scoped(pid):
        try:
            email = getattr(user, "email", "") or ""
            pack = evidence.build_evidence_pack(store=st,
                                                tournament=tournament or None,
                                                generated_by=email)
            # every export is audited with the pack fingerprint
            st.add("audit", agent="operator", task="",
                   tool="evidence_pack_export",
                   args={"tournament": tournament or "", "generated_by": email},
                   result={"content_sha256": pack.get("content_sha256")})
            if download == "report":
                report = evidence.build_event_report(pack)
                fname = (f"event-report-{(tournament or 'programme').strip() or 'all'}"
                         f".md")
                return Response(
                    content=report,
                    media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition":
                             f'attachment; filename="{fname}"'})
            if download in ("true", "1", "yes"):
                fname = (f"evidence-pack-{(tournament or 'programme').strip() or 'all'}"
                         f".json")
                return Response(
                    content=json.dumps(pack, indent=2, default=str),
                    media_type="application/json",
                    headers={"Content-Disposition":
                             f'attachment; filename="{fname}"'})
            return pack
        except KeyError as exc:
            raise HTTPException(404, str(exc))


# -- Public portal tokens ------------------------------------------------------------

@router.post("/programmes/{pid}/tournaments/{tref}/portal-token")
def portal_token(pid: str, tref: str, user=Depends(current_user)):
    """Enable (or return) the shareable public link for a tournament."""
    programme_for_user(pid, user)
    _require(user, "operations")
    engine_for(pid)
    st = get_store()
    with scoped(pid):
        try:
            rec = portal.ensure_public_token(tref, store=st)
            return {"tournament_id": rec["id"], "public_token": rec.get("public_token"),
                    "name": rec.get("name") or rec.get("canonical_name")}
        except KeyError as exc:
            raise HTTPException(404, str(exc))


@router.post("/programmes/{pid}/tournaments/{tref}/portal-token/rotate")
def portal_rotate(pid: str, tref: str, user=Depends(current_user)):
    """Rotate the shareable link: the old token stops working immediately."""
    programme_for_user(pid, user)
    _require(user, "operations")
    engine_for(pid)
    st = get_store()
    with scoped(pid):
        try:
            rec = portal.rotate_public_token(tref, store=st)
            return {"tournament_id": rec["id"], "public_token": rec.get("public_token"),
                    "rotations": rec.get("public_token_rotations"),
                    "name": rec.get("name") or rec.get("canonical_name")}
        except KeyError as exc:
            raise HTTPException(404, str(exc))


@router.delete("/programmes/{pid}/tournaments/{tref}/portal-token")
def portal_revoke(pid: str, tref: str, user=Depends(current_user)):
    programme_for_user(pid, user)
    _require(user, "operations")
    engine_for(pid)
    st = get_store()
    with scoped(pid):
        try:
            rec = portal.revoke_public_token(tref, store=st)
            return {"tournament_id": rec["id"], "revoked": True}
        except KeyError as exc:
            raise HTTPException(404, str(exc))
