"""People & Partnerships v1 endpoints: organisations, contacts, sponsors,
participants/safeguarding and outreach history."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..deps import current_user, engine_for, get_store, programme_for_user, scoped
from ... import auth as authn
from ...store import now as _now_iso

router = APIRouter()


def _require(user, capability):
    if not authn.has_capability(user, capability):
        raise HTTPException(403, f"missing capability: {capability}")


def _tool_call(pid, fn, *args, **kwargs):
    """Run an existing domain tool server-side (human path, audited)."""
    engine_for(pid)
    with scoped(pid):
        res = fn(*args, **kwargs)
    if isinstance(res, dict) and "data" in res:
        return res.get("data"), res
    return res, res


def _tool_error(res):
    if isinstance(res, dict) and res.get("status") in ("blocked", "failed"):
        raise HTTPException(400, res.get("error") or res.get("status"))


# -- organisations ------------------------------------------------------------

@router.get("/programmes/{pid}/organisations")
def organisations(pid: str, user=Depends(current_user), category: str | None = None):
    programme_for_user(pid, user)
    st = get_store()
    with scoped(pid):
        rows = st.find("organisation")
    if category:
        rows = [r for r in rows if r.get("category") == category]
    return rows


class OrganisationIn(BaseModel):
    name: str
    category: str = "ngo"
    city: str = ""


@router.post("/programmes/{pid}/organisations")
def create_organisation(pid: str, body: OrganisationIn, user=Depends(current_user)):
    programme_for_user(pid, user)
    _require(user, "community")
    from ...tools import core as c
    data, res = _tool_call(pid, c.upsert_organisation, body.name, body.category, body.city)
    _tool_error(res)
    return data


class StageIn(BaseModel):
    stage: str
    evidence_id: str = ""


@router.post("/programmes/{pid}/organisations/{oid}/stage")
def set_stage(pid: str, oid: str, body: StageIn, user=Depends(current_user)):
    """Move an organisation along the outreach pipeline. interested/declined
    still require a real inbound reply as evidence (enforced by the tool)."""
    programme_for_user(pid, user)
    _require(user, "community")
    from ...tools import core as c
    data, res = _tool_call(pid, c.set_pipeline_stage, oid, body.stage, body.evidence_id)
    _tool_error(res)
    return data


# -- contacts -----------------------------------------------------------------

@router.get("/programmes/{pid}/contacts")
def contacts(pid: str, user=Depends(current_user), category: str | None = None):
    programme_for_user(pid, user)
    privileged = authn.can_view_sensitive(user)
    st = get_store()
    with scoped(pid):
        rows = st.find("contact")
    if category:
        rows = [r for r in rows if r.get("category") == category]
    if not privileged:
        rows = [_redact_guardian_contact(r) for r in rows]
    return rows


_GUARDIAN_CONTACT_FIELDS = ("email", "phone", "address", "notes")


def _redact_guardian_contact(row):
    """Guardian contact details are restricted safeguarding data. Ordinary
    programme members still need the contact's existence/role for operations
    but not the channels used to reach the family."""
    if row.get("role") != "guardian":
        return row
    out = dict(row)
    for f in _GUARDIAN_CONTACT_FIELDS:
        if f in out and out[f]:
            out[f] = "[restricted]"
    return out


class ContactIn(BaseModel):
    name: str
    category: str = "representative"
    email: str
    role: str = "representative"


@router.post("/programmes/{pid}/contacts")
def create_contact(pid: str, body: ContactIn, user=Depends(current_user)):
    programme_for_user(pid, user)
    _require(user, "community")
    from ...tools import core as c
    data, res = _tool_call(pid, c.upsert_contact, body.name, body.category, body.email, body.role)
    _tool_error(res)
    return data


class ContactPatch(BaseModel):
    name: str | None = None
    category: str | None = None
    email: str | None = None
    role: str | None = None


@router.patch("/programmes/{pid}/contacts/{cid}")
def update_contact(pid: str, cid: str, body: ContactPatch,
                   user=Depends(current_user)):
    """Edit an adult contact's CRM fields. Guardian contact details are
    restricted safeguarding data, so editing one needs that capability."""
    programme_for_user(pid, user)
    st = get_store()
    with scoped(pid):
        existing = st.get(cid)
    if existing and existing.get("role") == "guardian":
        _require(user, "safeguarding")
    else:
        _require(user, "community")
    patch = body.model_dump(exclude_none=True)
    if not patch:
        raise HTTPException(400, "nothing to update")
    from ...tools import core as c
    data, res = _tool_call(pid, c.update_contact, cid, **patch)
    _tool_error(res)
    return data


@router.post("/programmes/{pid}/contacts/{cid}/opt-out")
def opt_out(pid: str, cid: str, user=Depends(current_user)):
    programme_for_user(pid, user)
    _require(user, "community")
    from ...tools import core as c
    data, res = _tool_call(pid, c.opt_out_contact, cid)
    _tool_error(res)
    return data


# -- sponsors -----------------------------------------------------------------

@router.get("/programmes/{pid}/sponsors")
def sponsors(pid: str, user=Depends(current_user)):
    programme_for_user(pid, user)
    st = get_store()
    with scoped(pid):
        return st.find("sponsor")


# -- outreach -----------------------------------------------------------------

@router.get("/programmes/{pid}/outreach")
def outreach(pid: str, user=Depends(current_user)):
    """Outbound interactions, campaigns and follow-ups for the programme.

    Campaigns are the approval-scoped outbound batches created by the policy
    layer when a tier-2 send is requested (``approval`` records whose scope is
    ``campaign:<digest>`` and which carry a ``campaign`` payload). Explicit
    ``outreach_campaign`` records are merged in as well so agent-written
    campaigns still surface."""
    programme_for_user(pid, user)
    st = get_store()
    with scoped(pid):
        campaigns = []
        seen = set()
        for a in st.find("approval"):
            camp = a.get("campaign") or {}
            cid = camp.get("campaign_id") or (a.get("scope") or "").removeprefix("campaign:")
            if not cid or cid in seen:
                continue
            seen.add(cid)
            expired = bool(camp.get("expires_at")) and camp["expires_at"] <= _now_iso()
            campaigns.append({
                "id": cid,
                "subject": camp.get("subject") or a.get("tool") or "",
                "status": ("expired" if expired else a.get("decision") or "pending"),
                "decision": a.get("decision"),
                "recipients": camp.get("recipients") or [],
                "approved_recipients": camp.get("approved_recipients") or [],
                "max_messages": camp.get("max_messages"),
                "expires_at": camp.get("expires_at"),
                "tool": a.get("tool"),
                "approval_id": a.get("id"),
                "sent": len(st.find("interaction", direction="out", campaign=cid)),
            })
        for c in st.find("outreach_campaign"):
            cid = str(c.get("id") or c.get("campaign_id") or "")
            if cid and cid not in seen:
                seen.add(cid)
                campaigns.append(c)
        campaigns.sort(key=lambda c: str(c.get("expires_at") or c.get("created") or ""),
                       reverse=True)
        return {
            "outbound": st.find("interaction", direction="out"),
            "inbound": st.find("interaction", direction="in"),
            "campaigns": campaigns,
            "followups": st.find("followup"),
        }


class FollowUpIn(BaseModel):
    contact_id: str
    due_date: str
    note: str = ""


@router.post("/programmes/{pid}/follow-ups")
def schedule_follow_up(pid: str, body: FollowUpIn, user=Depends(current_user)):
    """Schedule a follow-up reminder for a contact."""
    programme_for_user(pid, user)
    _require(user, "community")
    from ...tools import core as c
    data, res = _tool_call(pid, c.schedule_follow_up,
                           body.contact_id, body.due_date, body.note)
    _tool_error(res)
    return data


@router.post("/programmes/{pid}/follow-ups/{fid}/done")
def complete_follow_up(pid: str, fid: str, user=Depends(current_user)):
    programme_for_user(pid, user)
    _require(user, "community")
    from ...tools import core as c
    data, res = _tool_call(pid, c.complete_follow_up, fid)
    _tool_error(res)
    return data


# -- participants & safeguarding ----------------------------------------------

@router.get("/programmes/{pid}/participants")
def participants(pid: str, user=Depends(current_user)):
    """Participant register with guardian-consent and eligibility state.

    Dates of birth, guardian identity and consent evidence are restricted
    safeguarding data: only users with the 'safeguarding' capability (or
    platform admins) receive them. Everyone else gets the operational
    fields needed to run the programme (consent status, eligibility,
    approval state) plus redacted counts for the safeguarding records.
    """
    programme_for_user(pid, user)
    privileged = authn.can_view_sensitive(user)
    st = get_store()
    with scoped(pid):
        parts = st.find("participant")
        consents = st.find("guardian_consent")
        flags = st.find("flag")
    if not privileged:
        parts = [_redact_participant(p) for p in parts]
        return {"participants": parts,
                "consents": {"restricted": True, "count": len(consents)},
                "flags": {"restricted": True, "count": len(flags)}}
    return {"participants": parts, "consents": consents, "flags": flags}


_PARTICIPANT_RESTRICTED_FIELDS = ("dob", "guardian", "consent_evidence",
                                  "medical_notes", "notes")


def _redact_participant(row):
    out = dict(row)
    for f in _PARTICIPANT_RESTRICTED_FIELDS:
        if f in out:
            out[f] = "[restricted]" if out[f] else out[f]
    return out
