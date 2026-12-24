"""People & Partnerships v1 endpoints: organisations, contacts, sponsors,
participants/safeguarding and outreach history."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..deps import current_user, engine_for, get_store, programme_for_user, scoped
from ... import auth as authn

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
    """Outbound interactions, campaigns and follow-ups for the programme."""
    programme_for_user(pid, user)
    st = get_store()
    with scoped(pid):
        return {
            "outbound": st.find("interaction", direction="out"),
            "inbound": st.find("interaction", direction="in"),
            "campaigns": st.find("outreach_campaign"),
            "followups": st.find("followup"),
        }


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
