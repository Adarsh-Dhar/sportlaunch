"""Operator management endpoints.

Browser workflows use these narrow routes; every write is delegated to the
existing policy-gated domain tools so approvals, idempotency and audit remain
in one place. Reads are programme-scoped and participant-sensitive fields are
redacted by the existing people router rules.
"""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ..deps import current_user, engine_for, get_store, programme_for_user, scoped
from ... import auth as authn
from ...tools import core as c
from ...tools import domain as d


def _path_capability(path: str):
    """Map a management route to the granular capability required to use it."""
    if "/organisations" in path:
        return "community"
    if "/participants" in path:
        if any(x in path for x in ("/verify-age", "/age-check", "/consent-request",
                                   "/record-consent", "/verify-consent",
                                   "/approve", "/flag")):
            return "safeguarding"
        return "participants"
    if "/sponsors" in path:
        return "sponsorship"
    if "/venues" in path or "/bookings" in path:
        return "venues"
    if "/staff-credentials" in path or "/availability-requests" in path or "/assignments" in path:
        return "workforce"
    if "/teams" in path or "/fixtures" in path or "/matches" in path or "/tournament" in path:
        return "tournament"
    if "/invoices" in path and "/payment" in path:
        return "finance_approvals"
    if "/budget-lines" in path or "/obligations" in path or "/commitments" in path or "/invoices" in path:
        return "finance"
    if "/supplier-quote-requests" in path or "/orders" in path \
            or "/purchase-orders" in path or "/equipment-requirements" in path:
        return "procurement"
    if "/safety-signoff" in path:
        return "safety_signoff"
    if "/incidents" in path:
        return "incidents"
    if "/checkins" in path or "/operations" in path:
        return "operations"
    if "/broadcasts" in path:
        return "communications"
    if any(x in path for x in ("/risk-assessments", "/safety-checks", "/medical-quote-requests",
                               "/medical-bookings", "/medical-credentials", "/weather-checks",
                               "/weather-decisions", "/emergency-plans", "/emergency-contacts")):
        return "safety_evidence"
    return None


def management_guard(request: Request, user=Depends(current_user)):
    capability = _path_capability(request.url.path)
    if capability and not authn.has_capability(user, capability):
        raise HTTPException(403, f"missing capability: {capability}")
    return user


router = APIRouter(dependencies=[Depends(management_guard)])


def _unwrap(res):
    if isinstance(res, dict) and res.get("status") in ("blocked", "failed"):
        raise HTTPException(400, res.get("error") or res.get("status"))
    if isinstance(res, dict) and "data" in res:
        return res["data"]
    return res


def _run(pid, fn, *args, **kwargs):
    engine_for(pid)
    with scoped(pid):
        return _unwrap(fn(*args, **kwargs))


# -- community -----------------------------------------------------------------

class OrgPatch(BaseModel):
    name: str | None = None
    category: str | None = None
    city: str | None = None
    stage: str | None = None
    evidence_id: str = ""


@router.patch("/programmes/{pid}/organisations/{oid}")
def update_organisation(pid: str, oid: str, body: OrgPatch,
                        user=Depends(current_user)):
    programme_for_user(pid, user)
    if body.stage is not None:
        _run(pid, c.set_pipeline_stage, oid, body.stage, body.evidence_id)
    patch = body.model_dump(exclude_none=True,
                            exclude={"stage", "evidence_id"})
    if patch:
        _run(pid, c.update_organisation, oid, **patch)
    st = get_store()
    with scoped(pid):
        return st.get(oid)


# -- sponsorship ---------------------------------------------------------------

class SponsorIn(BaseModel):
    name: str
    contact_id: str
    fit_reason: str = ""


@router.post("/programmes/{pid}/sponsors")
def create_sponsor(pid: str, body: SponsorIn, user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.save_sponsor, body.name, body.contact_id, body.fit_reason)


class ProposalIn(BaseModel):
    proposal_text: str


@router.post("/programmes/{pid}/sponsors/{sid}/proposal")
def sponsor_proposal(pid: str, sid: str, body: ProposalIn,
                     user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.submit_application, sid, body.proposal_text)


class InterestIn(BaseModel):
    evidence_id: str


@router.post("/programmes/{pid}/sponsors/{sid}/interest")
def sponsor_interest(pid: str, sid: str, body: InterestIn,
                     user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.record_interest, sid, body.evidence_id)


class PledgeIn(BaseModel):
    amount: float = Field(gt=0)
    money_received: bool = False


@router.post("/programmes/{pid}/sponsors/{sid}/pledge")
def sponsor_pledge(pid: str, sid: str, body: PledgeIn,
                   user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.record_pledge, sid, body.amount, body.money_received)


class DeliverableIn(BaseModel):
    item: str
    delivered: bool = False


@router.post("/programmes/{pid}/sponsors/{sid}/deliverable")
def sponsor_deliverable(pid: str, sid: str, body: DeliverableIn,
                        user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.track_deliverable, sid, body.item, body.delivered)


class SponsorPatch(BaseModel):
    name: str | None = None
    contact_id: str | None = None
    fit_reason: str | None = None


@router.patch("/programmes/{pid}/sponsors/{sid}")
def update_sponsor(pid: str, sid: str, body: SponsorPatch,
                   user=Depends(current_user)):
    """Edit prospect details. Stage changes still go through the evidence
    tools (proposal, interest, pledge) so the pipeline stays honest."""
    programme_for_user(pid, user)
    patch = body.model_dump(exclude_none=True)
    if not patch:
        raise HTTPException(400, "nothing to update")
    return _run(pid, d.update_sponsor, sid,
                patch.get("name"), patch.get("contact_id"),
                patch.get("fit_reason"))


# -- participants & safeguarding ----------------------------------------------

class ParticipantIn(BaseModel):
    synthetic_name: str
    dob: str
    team: str
    guardian_contact_id: str
    tournament: str = ""


@router.post("/programmes/{pid}/participants")
def register_participant(pid: str, body: ParticipantIn,
                         user=Depends(current_user)):
    programme_for_user(pid, user)
    tournament = body.tournament or _first_tournament_ref(pid)
    return _run(pid, d.register_participant, body.synthetic_name, body.dob,
                body.team, body.guardian_contact_id, tournament)


class AgeCheckIn(BaseModel):
    on_date: str = ""
    under: int = 16


@router.post("/programmes/{pid}/participants/{rid}/age-check")
def participant_age_check(pid: str, rid: str, body: AgeCheckIn,
                          user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.check_age, rid, body.on_date, body.under)


class VerifyAgeIn(BaseModel):
    source_checked: str


@router.post("/programmes/{pid}/participants/{rid}/verify-age")
def verify_age(pid: str, rid: str, body: VerifyAgeIn,
               user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.verify_participant_age, rid, body.source_checked)


class ConsentFormIn(BaseModel):
    message: str


@router.post("/programmes/{pid}/participants/{rid}/consent-request")
def consent_request(pid: str, rid: str, body: ConsentFormIn,
                    user=Depends(current_user)):
    programme_for_user(pid, user)
    st = get_store()
    with scoped(pid):
        p = st.get(rid)
        if not p or st.kind_of(rid) != "participant":
            raise HTTPException(404, "unknown participant")
        # Guardian contact is restricted to the safeguarding domain. This
        # route is already capability-gated to 'safeguarding' users, so run the
        # tool in that agent context — otherwise dispatch() would block every
        # human-initiated consent request.
        from ...runtime import AGENT
        token = AGENT.set("safeguarding")
        try:
            return _run(pid, d.send_guardian_form, p.get("guardian"), body.message)
        finally:
            AGENT.reset(token)


class EvidenceIn(BaseModel):
    evidence_id: str
    tournament: str = ""


@router.post("/programmes/{pid}/participants/{rid}/record-consent")
def record_consent(pid: str, rid: str, body: EvidenceIn,
                   user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.record_consent, rid, body.evidence_id)


@router.post("/programmes/{pid}/participants/{rid}/verify-consent")
def verify_consent(pid: str, rid: str, body: EvidenceIn,
                   user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.verify_guardian_consent, rid, body.evidence_id)


@router.post("/programmes/{pid}/participants/{rid}/approve")
def approve_participant(pid: str, rid: str, body: EvidenceIn,
                        user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.approve_participant, rid, body.tournament)


class FlagIn(BaseModel):
    concern: str


@router.post("/programmes/{pid}/participants/{rid}/flag")
def flag_participant(pid: str, rid: str, body: FlagIn,
                     user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.flag_record, rid, body.concern)


# -- venues --------------------------------------------------------------------

class VenueIn(BaseModel):
    name: str
    contact_id: str
    city: str = ""
    capacity: int | None = None


@router.post("/programmes/{pid}/venues")
def create_venue(pid: str, body: VenueIn, user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.save_venue, body.name, body.contact_id,
                body.city, body.capacity)


class VenuePatch(BaseModel):
    name: str | None = None
    contact_id: str | None = None
    city: str | None = None
    capacity: int | None = None


@router.patch("/programmes/{pid}/venues/{vid}")
def update_venue(pid: str, vid: str, body: VenuePatch,
                 user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.update_venue_details, vid,
                **body.model_dump(exclude_none=True))


class QuoteRequestIn(BaseModel):
    on_date: str


@router.post("/programmes/{pid}/venues/{vid}/quote-request")
def venue_quote_request(pid: str, vid: str, body: QuoteRequestIn,
                        user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.request_quote, vid, body.on_date)


class VenueQuoteIn(BaseModel):
    amount: float = Field(gt=0)
    evidence_id: str


@router.post("/programmes/{pid}/venues/{vid}/quote")
def record_venue_quote(pid: str, vid: str, body: VenueQuoteIn,
                       user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.record_venue_quote, vid, body.amount, body.evidence_id)


class BookingIn(BaseModel):
    on_date: str
    amount: float = Field(gt=0)
    tournament: str = ""


@router.post("/programmes/{pid}/venues/{vid}/booking")
def request_booking(pid: str, vid: str, body: BookingIn,
                    user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.confirm_booking, vid, body.on_date, body.amount,
                body.tournament or _first_tournament_ref(pid))


class BookingConfirmIn(BaseModel):
    evidence_id: str


@router.post("/programmes/{pid}/bookings/{bid}/confirm")
def confirm_booking_record(pid: str, bid: str, body: BookingConfirmIn,
                           user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.mark_booking_confirmed, bid, body.evidence_id)


class BookingCancelIn(BaseModel):
    reason: str


@router.post("/programmes/{pid}/bookings/{bid}/cancel")
def cancel_booking_record(pid: str, bid: str, body: BookingCancelIn,
                          user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.cancel_booking, bid, body.reason)


# -- workforce -----------------------------------------------------------------

class StaffCredentialIn(BaseModel):
    contact_id: str
    role: str
    document: str


@router.post("/programmes/{pid}/staff-credentials")
def staff_credential(pid: str, body: StaffCredentialIn,
                     user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.record_staff_credential, body.contact_id, body.role,
                body.document)


class VerifyCredentialIn(BaseModel):
    contact_id: str
    role: str
    credential_id: str = ""


@router.post("/programmes/{pid}/staff-credentials/verify")
def verify_staff_credential(pid: str, body: VerifyCredentialIn,
                            user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.verify_staff_qualification, body.contact_id, body.role,
                body.credential_id)


class AvailabilityIn(BaseModel):
    contact_id: str
    on_date: str
    role: str
    tournament: str = ""


@router.post("/programmes/{pid}/availability-requests")
def availability_request(pid: str, body: AvailabilityIn,
                         user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.request_availability, body.contact_id, body.on_date,
                body.role, body.tournament or _first_tournament_ref(pid))


class AssignIn(BaseModel):
    contact_id: str
    on_date: str
    role: str
    evidence_id: str
    tournament: str = ""
    match_id: str = ""


@router.post("/programmes/{pid}/assignments")
def assignment(pid: str, body: AssignIn, user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.assign_shift, body.contact_id, body.on_date, body.role,
                body.evidence_id, body.tournament or _first_tournament_ref(pid),
                body.match_id)


class AssignmentCancelIn(BaseModel):
    reason: str


@router.post("/programmes/{pid}/assignments/{aid}/cancel")
def cancel_assignment_record(pid: str, aid: str, body: AssignmentCancelIn,
                             user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.cancel_assignment, aid, body.reason)


# -- tournament ----------------------------------------------------------------

class TeamsIn(BaseModel):
    tournament: str = ""
    team_names: list[str]


@router.post("/programmes/{pid}/teams")
def create_teams(pid: str, body: TeamsIn, user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.create_teams, body.tournament or _first_tournament_ref(pid),
                body.team_names)


class TeamPatch(BaseModel):
    name: str | None = None
    organisation: str | None = None
    contact: str | None = None
    status: str | None = None


@router.patch("/programmes/{pid}/teams/{tid}")
def update_team(pid: str, tid: str, body: TeamPatch,
                user=Depends(current_user)):
    programme_for_user(pid, user)
    patch = body.model_dump(exclude_none=True)
    if not patch:
        raise HTTPException(400, "nothing to update")
    return _run(pid, d.update_team, tid, **patch)


class FixturesIn(BaseModel):
    tournament: str = ""
    start_date: str
    matches_per_day: int = 2


@router.post("/programmes/{pid}/fixtures")
def fixtures(pid: str, body: FixturesIn, user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.generate_fixtures,
                body.tournament or _first_tournament_ref(pid),
                body.start_date, body.matches_per_day)


class ScoreIn(BaseModel):
    score_a: int | None = None
    score_b: int | None = None
    runs_a: int | None = None
    runs_b: int | None = None
    simulated: bool = False
    source: str = ""
    evidence_id: str = ""


@router.post("/programmes/{pid}/matches/{mid}/score")
def record_match_score(pid: str, mid: str, body: ScoreIn,
                       user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.record_score, mid, body.score_a, body.score_b,
                body.runs_a, body.runs_b, body.simulated, body.source,
                body.evidence_id)


@router.post("/programmes/{pid}/matches/{mid}/verify-result")
def verify_result(pid: str, mid: str, user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.verify_match_result, mid)


class MatchUpdateIn(BaseModel):
    new_date: str | None = None
    slot: int | None = None
    status: str | None = None        # scheduled | in_progress | postponed | cancelled
    reason: str = ""


@router.post("/programmes/{pid}/matches/{mid}/update")
def update_match(pid: str, mid: str, body: MatchUpdateIn,
                 user=Depends(current_user)):
    """Reschedule, postpone or cancel a fixture. Completed/verified matches
    are immutable; cancelled matches drop out of coverage calculations."""
    programme_for_user(pid, user)
    return _run(pid, d.update_match, mid, body.new_date, body.slot,
                body.status, body.reason)


@router.post("/programmes/{pid}/tournament/bracket")
def generate_bracket(pid: str, user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.generate_bracket, _first_tournament_ref(pid))


# -- finance & procurement -----------------------------------------------------

class BudgetIn(BaseModel):
    label: str
    amount: float = Field(gt=0)


@router.post("/programmes/{pid}/budget-lines")
def budget_line(pid: str, body: BudgetIn, user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.create_budget, body.label, body.amount)


class ObligationIn(BaseModel):
    label: str
    amount: float = Field(gt=0)


@router.post("/programmes/{pid}/obligations")
def obligation(pid: str, body: ObligationIn, user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.create_obligation, body.label, body.amount)


class CommitmentIn(BaseModel):
    label: str
    amount: float = Field(gt=0)
    source_type: str = ""
    source_id: str = ""


@router.post("/programmes/{pid}/commitments")
def commitment(pid: str, body: CommitmentIn, user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.record_commitment, body.label, body.amount,
                body.source_type, body.source_id)


class InvoiceIn(BaseModel):
    supplier: str
    amount: float = Field(gt=0)


@router.post("/programmes/{pid}/invoices")
def invoice(pid: str, body: InvoiceIn, user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.record_invoice, body.supplier, body.amount)


class PaymentIn(BaseModel):
    amount: float = Field(gt=0)


@router.post("/programmes/{pid}/invoices/{iid}/payment")
def payment(pid: str, iid: str, body: PaymentIn, user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.execute_payment, iid, body.amount)


class SupplierQuoteIn(BaseModel):
    contact_id: str
    items: str


@router.post("/programmes/{pid}/supplier-quote-requests")
def supplier_quote_request(pid: str, body: SupplierQuoteIn,
                           user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.request_supplier_quote, body.contact_id, body.items)


class OrderLineIn(BaseModel):
    item: str
    quantity: float = Field(gt=0)
    unit: str = ""
    sport: str = ""


class OrderIn(BaseModel):
    supplier: str
    items: str
    amount: float = Field(gt=0)
    tournament: str = ""
    match_ids: list[str] = []
    expected_delivery: str = ""
    lines: list[OrderLineIn] = []


@router.post("/programmes/{pid}/orders")
def order(pid: str, body: OrderIn, user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.place_order, body.supplier, body.items, body.amount,
                body.tournament or _first_tournament_ref(pid),
                body.match_ids, body.expected_delivery,
                [ln.model_dump() for ln in body.lines])


class OrderStatusIn(BaseModel):
    status: str
    note: str = ""
    expected_delivery: str = ""
    received: str = ""
    verify_receipt: bool = False
    received_lines: list[OrderLineIn] = []


@router.post("/programmes/{pid}/orders/{oid}/status")
def order_status(pid: str, oid: str, body: OrderStatusIn,
                 user=Depends(current_user)):
    """Order lifecycle: confirmed, in_transit, delivered, partial, delayed,
    failed or cancelled — plus structured received quantities and human
    receipt verification."""
    programme_for_user(pid, user)
    return _run(pid, d.update_order_status, oid, body.status, body.note,
                body.expected_delivery, body.received, body.verify_receipt,
                [ln.model_dump() for ln in body.received_lines] or None)


class EquipmentRequirementIn(BaseModel):
    tournament: str = ""
    item: str
    quantity: float = Field(gt=0)
    unit: str = ""
    sport: str = ""
    match_id: str = ""
    mandatory: bool = True


@router.post("/programmes/{pid}/equipment-requirements")
def equipment_requirement(pid: str, body: EquipmentRequirementIn,
                          user=Depends(current_user)):
    """Declare a structured equipment requirement for a match or the whole
    tournament; readiness verifies ordered + delivered + receipt-checked
    quantities against it."""
    programme_for_user(pid, user)
    return _run(pid, d.record_equipment_requirement,
                body.tournament or _first_tournament_ref(pid), body.item,
                body.quantity, body.unit, body.sport, body.match_id,
                body.mandatory)


class PurchaseOrderIn(BaseModel):
    supplier: str
    items: str
    amount: float = Field(gt=0)


@router.post("/programmes/{pid}/purchase-orders")
def purchase_order(pid: str, body: PurchaseOrderIn,
                   user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.create_purchase_order, body.supplier, body.items,
                body.amount)


class ReconcileInvoiceIn(BaseModel):
    order_id: str


@router.post("/programmes/{pid}/invoices/{iid}/reconcile")
def reconcile_invoice(pid: str, iid: str, body: ReconcileInvoiceIn,
                      user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.reconcile_invoice, iid, body.order_id)


# -- safety & operations -------------------------------------------------------

class RiskAssessmentIn(BaseModel):
    tournament: str = ""
    hazards: list[dict]


@router.post("/programmes/{pid}/risk-assessments")
def risk_assessment(pid: str, body: RiskAssessmentIn,
                    user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.create_event_risk_assessment,
                body.tournament or _first_tournament_ref(pid), body.hazards)


class SafetyCheckIn(BaseModel):
    check: str
    status: str = ""
    note: str = ""
    tournament: str = ""


@router.post("/programmes/{pid}/safety-checks")
def safety_check(pid: str, body: SafetyCheckIn, user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.update_safety_check,
                body.tournament or _first_tournament_ref(pid),
                body.check, body.status, body.note)


@router.post("/programmes/{pid}/safety-checks/verify")
def verify_safety_check(pid: str, body: SafetyCheckIn,
                        user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.verify_safety_check,
                body.tournament or _first_tournament_ref(pid),
                body.check, body.note)


class MedicalQuoteRequestIn(BaseModel):
    contact_id: str
    on_date: str
    details: str = ""


@router.post("/programmes/{pid}/medical-quote-requests")
def medical_quote_request(pid: str, body: MedicalQuoteRequestIn,
                          user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.request_medical_quote, body.contact_id, body.on_date,
                body.details)


class MedicalBookingIn(BaseModel):
    contact_id: str
    on_date: str
    coverage: str = "First aid cover"
    evidence_id: str
    reference: str = ""
    tournament: str = ""


@router.post("/programmes/{pid}/medical-bookings")
def medical_booking(pid: str, body: MedicalBookingIn,
                    user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.record_medical_booking, body.contact_id, body.on_date,
                body.coverage, body.evidence_id, body.reference,
                body.tournament or _first_tournament_ref(pid))


class CredentialVerifyIn(BaseModel):
    booking_id: str
    note: str = ""


@router.post("/programmes/{pid}/medical-credentials/verify")
def medical_credentials_verify(pid: str, body: CredentialVerifyIn,
                               user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.verify_medical_credentials, body.booking_id, body.note)


class WeatherIn(BaseModel):
    city: str
    on_date: str = ""
    tournament: str = ""


@router.post("/programmes/{pid}/weather-checks")
def weather_check(pid: str, body: WeatherIn, user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.record_weather_check,
                body.tournament or _first_tournament_ref(pid), body.city,
                body.on_date)


class WeatherDecisionIn(BaseModel):
    on_date: str
    decision: str
    note: str = ""
    tournament: str = ""


@router.post("/programmes/{pid}/weather-decisions")
def weather_decision(pid: str, body: WeatherDecisionIn,
                     user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.record_weather_decision,
                body.tournament or _first_tournament_ref(pid), body.on_date,
                body.decision, body.note)


class EmergencyPlanIn(BaseModel):
    tournament: str = ""
    plan: dict


@router.post("/programmes/{pid}/emergency-plans")
def emergency_plan(pid: str, body: EmergencyPlanIn,
                   user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.create_emergency_response_plan,
                body.tournament or _first_tournament_ref(pid), body.plan)


class EmergencyContactsIn(BaseModel):
    tournament: str = ""
    contacts: list[dict]


@router.post("/programmes/{pid}/emergency-contacts")
def emergency_contacts(pid: str, body: EmergencyContactsIn,
                       user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.record_emergency_contacts,
                body.tournament or _first_tournament_ref(pid), body.contacts)


class IncidentIn(BaseModel):
    description: str
    tournament: str = ""
    severity: str = "minor"
    location: str = ""


@router.post("/programmes/{pid}/incidents")
def create_incident(pid: str, body: IncidentIn, user=Depends(current_user)):
    programme_for_user(pid, user)
    if body.severity == "minor":
        return _run(pid, d.record_incident, body.description,
                    body.tournament or _first_tournament_ref(pid))
    return _run(pid, d.escalate_safety_incident,
                body.tournament or _first_tournament_ref(pid), body.severity,
                body.location, body.description)


class IncidentActionIn(BaseModel):
    note: str = ""
    resolution: str = ""


@router.post("/programmes/{pid}/incidents/{iid}/acknowledge")
def acknowledge_incident(pid: str, iid: str, body: IncidentActionIn,
                         user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.acknowledge_incident, iid, body.note)


@router.post("/programmes/{pid}/incidents/{iid}/resolve")
def resolve_incident(pid: str, iid: str, body: IncidentActionIn,
                     user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.record_incident_resolution, iid, body.resolution or body.note)


@router.post("/programmes/{pid}/safety-signoff")
def safety_signoff(pid: str, user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.request_safety_signoff, _first_tournament_ref(pid))


class CheckinIn(BaseModel):
    person: str
    tournament: str = ""


@router.post("/programmes/{pid}/checkins")
def checkin(pid: str, body: CheckinIn, user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.record_checkin, body.person,
                body.tournament or _first_tournament_ref(pid))


class BroadcastIn(BaseModel):
    contact_ids: list[str]
    message: str


@router.post("/programmes/{pid}/broadcasts")
def broadcast(pid: str, body: BroadcastIn, user=Depends(current_user)):
    programme_for_user(pid, user)
    return _run(pid, d.broadcast_update, body.contact_ids, body.message)


def _first_tournament_ref(pid):
    st = get_store()
    with scoped(pid):
        ts = st.find("tournament")
        if ts:
            return ts[0].get("id") or ts[0].get("name")
        for kind in ("match", "team", "booking", "participant"):
            for row in st.find(kind):
                if row.get("tournament"):
                    return row["tournament"]
    return ""
