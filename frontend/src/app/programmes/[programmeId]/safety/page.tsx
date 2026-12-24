"use client";

import { v1, type Rec } from "@/lib/api";
import { RecordTable, Tabs } from "@/components/records";
import { ActionDrawer, type RowAction } from "@/components/actions";
import {
  Button, Card, CardContent, ErrorState, Input, PageHeader, Select, Skeleton, StatusBadge, Textarea,
} from "@/components/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";

const CHECK_LABELS: Record<string, string> = {
  risk_assessment: "Risk assessment",
  first_aid_cover: "First aid cover",
  venue_documents: "Venue documents",
  weather: "Weather",
  emergency_plan: "Emergency plan",
  emergency_contacts: "Emergency contacts",
  safeguarding_clearance: "Safeguarding clearance",
  staffing: "Staffing",
};
const CHECK_KEYS = Object.keys(CHECK_LABELS);

function parseJson<T>(text: string, fallback: T): T {
  if (!text.trim()) return fallback;
  try { return JSON.parse(text) as T; } catch { throw new Error("Invalid JSON"); }
}

export default function SafetyPage() {
  const { programmeId: pid } = useParams<{ programmeId: string }>();
  const [tab, setTab] = useState("readiness");
  const [selectedIncident, setSelectedIncident] = useState<Rec | null>(null);
  const [selectedCred, setSelectedCred] = useState<Rec | null>(null);
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["safety", pid], queryFn: () => v1.safety(pid), refetchInterval: 20_000 });
  const contacts = useQuery({ queryKey: ["contacts", pid], queryFn: () => v1.contacts(pid), refetchInterval: 30_000 });

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ["safety", pid] });
    qc.invalidateQueries({ queryKey: ["operations", pid] });
  };

  const [checkForm, setCheckForm] = useState({ check: "first_aid_cover", status: "pending_verification", note: "" });
  const updateCheck = useMutation({
    mutationFn: () => v1.updateSafetyCheck(pid, checkForm.check, checkForm.status, checkForm.note),
    onSuccess: invalidate,
  });
  const verifyCheck = useMutation({
    mutationFn: (check: string) => v1.verifySafetyCheck(pid, check),
    onSuccess: invalidate,
  });
  const signoff = useMutation({ mutationFn: () => v1.safetySignoff(pid), onSuccess: invalidate });

  const [weatherForm, setWeatherForm] = useState({ city: "", on_date: "" });
  const weatherCheck = useMutation({
    mutationFn: () => v1.weatherCheck(pid, weatherForm.city, weatherForm.on_date),
    onSuccess: invalidate,
  });
  const [decisionForm, setDecisionForm] = useState({ on_date: "", decision: "proceed", note: "" });
  const weatherDecision = useMutation({
    mutationFn: () => v1.weatherDecision(pid, decisionForm.on_date, decisionForm.decision, decisionForm.note),
    onSuccess: invalidate,
  });

  const [riskForm, setRiskForm] = useState({ hazard: "", likelihood: "medium", severity: "medium", controls: "", residual_risk: "", owner: "" });
  const addRisk = useMutation({
    mutationFn: () => v1.riskAssessment(pid, [{
      hazard: riskForm.hazard, likelihood: riskForm.likelihood, severity: riskForm.severity,
      controls: riskForm.controls, residual_risk: riskForm.residual_risk, owner: riskForm.owner,
    }]),
    onSuccess: () => {
      setRiskForm({ hazard: "", likelihood: "medium", severity: "medium", controls: "", residual_risk: "", owner: "" });
      invalidate();
    },
  });

  const [medQuoteForm, setMedQuoteForm] = useState({ contact_id: "", on_date: "", details: "" });
  const medQuote = useMutation({
    mutationFn: () => v1.medicalQuoteRequest(pid, medQuoteForm.contact_id, medQuoteForm.on_date, medQuoteForm.details),
    onSuccess: invalidate,
  });
  const [medBookForm, setMedBookForm] = useState({ contact_id: "", on_date: "", coverage: "First aid cover", evidence_id: "", reference: "" });
  const medBook = useMutation({
    mutationFn: () => v1.medicalBooking(pid, {
      contact_id: medBookForm.contact_id, on_date: medBookForm.on_date,
      coverage: medBookForm.coverage, evidence_id: medBookForm.evidence_id,
      reference: medBookForm.reference,
    }),
    onSuccess: invalidate,
  });
  const [incidentForm, setIncidentForm] = useState({ description: "", severity: "minor", location: "" });
  const addIncident = useMutation({
    mutationFn: () => v1.createIncident(pid, {
      description: incidentForm.description, severity: incidentForm.severity,
      location: incidentForm.location,
    }),
    onSuccess: () => {
      setIncidentForm({ description: "", severity: "minor", location: "" });
      invalidate();
    },
  });

  const [planJson, setPlanJson] = useState("");
  const [contactsJson, setContactsJson] = useState("");
  const savePlan = useMutation({
    mutationFn: () => v1.emergencyPlan(pid, parseJson<Record<string, unknown>>(planJson, {})),
    onSuccess: () => { setPlanJson(""); invalidate(); },
  });
  const saveContacts = useMutation({
    mutationFn: () => v1.emergencyContacts(pid, parseJson<Record<string, unknown>[]>(contactsJson, [])),
    onSuccess: () => { setContactsJson(""); invalidate(); },
  });

  if (q.isLoading) return <Skeleton className="h-72" />;
  if (q.isError) return <ErrorState error={q.error} />;
  const d = q.data!;
  const rawChecklist = d.checklist ?? {};
  const checklist = Object.entries(rawChecklist).filter(
    (e): e is [string, string] => typeof e[1] === "string",
  );
  const staffingGaps = Array.isArray((rawChecklist as Record<string, unknown>).staffing_gaps)
    ? ((rawChecklist as Record<string, unknown>).staffing_gaps as string[])
    : [];
  const missing = d.readiness_plan?.missing ?? [];
  const medContacts = contacts.data ?? [];

  const incidentActions: RowAction[] = [
    {
      key: "ack", label: "Acknowledge",
      fields: [{ name: "note", label: "Note", type: "textarea" }],
      run: (v, r) => v1.acknowledgeIncident(pid, String(r.id), v.note ?? ""),
      disabled: (r) => ["acknowledged", "resolved", "closed"].includes(String(r.status ?? "")),
    },
    {
      key: "resolve", label: "Record resolution",
      fields: [{ name: "resolution", label: "Resolution", type: "textarea", required: true }],
      run: (v, r) => v1.resolveIncident(pid, String(r.id), v.resolution ?? ""),
      disabled: (r) => ["resolved", "closed"].includes(String(r.status ?? "")),
    },
  ];

  const credActions: RowAction[] = [
    {
      key: "verify", label: "Verify credentials",
      fields: [{ name: "note", label: "Verification note" }],
      run: (v, r) => v1.verifyMedicalCredentials(pid, String(r.booking ?? r.booking_id ?? r.id ?? ""), v.note ?? ""),
    },
  ];

  return (
    <div>
      <PageHeader
        title="Safety & Medical Readiness"
        description="The backend's safety readiness calculation is the source of truth."
        actions={
          <Button size="sm" onClick={() => signoff.mutate()} disabled={signoff.isPending}>
            {signoff.isPending ? "Requesting…" : "Request safety sign-off"}
          </Button>
        }
      />
      {signoff.isError && <ErrorState error={signoff.error} className="mb-4" />}
      {signoff.isSuccess && <p className="mb-4 text-sm text-emerald-700">Sign-off requested — a human decision is recorded in Approvals.</p>}
      <Tabs
        active={tab}
        onChange={setTab}
        tabs={[
          { key: "readiness", label: "Readiness" },
          { key: "risks", label: "Risk assessments", count: d.risk_assessments.length },
          { key: "medical", label: "Medical", count: d.medical_bookings.length + d.medical_credentials.length },
          { key: "incidents", label: "Incidents", count: d.incidents.length },
          { key: "signoffs", label: "Sign-offs", count: d.signoffs.length },
        ]}
      />

      {tab === "readiness" && (
        <div className="space-y-4">
          <Card>
            <CardContent className="p-4">
              <p className="mb-3 text-sm font-semibold text-slate-800">Safety checklist</p>
              <ul className="grid gap-2 sm:grid-cols-2">
                {checklist.map(([check, status]) => (
                  <li key={check} className="flex items-center justify-between gap-2 rounded-md border border-slate-100 px-3 py-2 text-sm">
                    <span>{CHECK_LABELS[check] ?? check.replace(/_/g, " ")}</span>
                    <span className="flex items-center gap-2">
                      <StatusBadge status={status} />
                      {status !== "verified" && (
                        <Button size="sm" variant="ghost" onClick={() => verifyCheck.mutate(check)} disabled={verifyCheck.isPending}>
                          Verify
                        </Button>
                      )}
                    </span>
                  </li>
                ))}
                {!checklist.length && <li className="text-sm text-slate-400">No tournament yet.</li>}
              </ul>
              {staffingGaps.length > 0 && (
                <div className="mt-3 rounded-md border border-amber-200 bg-amber-50 p-3">
                  <p className="mb-1 text-xs font-semibold text-amber-800">Staffing gaps ({staffingGaps.length})</p>
                  <ul className="max-h-40 space-y-0.5 overflow-y-auto text-xs text-amber-900">
                    {staffingGaps.map((g, i) => <li key={i}>{g}</li>)}
                  </ul>
                </div>
              )}
              <div className="mt-3 flex flex-wrap items-end gap-2 border-t border-slate-100 pt-3">
                <Select value={checkForm.check} onChange={(e) => setCheckForm({ ...checkForm, check: e.target.value })} aria-label="Check">
                  {CHECK_KEYS.map((k) => <option key={k} value={k}>{CHECK_LABELS[k]}</option>)}
                </Select>
                <Select value={checkForm.status} onChange={(e) => setCheckForm({ ...checkForm, status: e.target.value })} aria-label="Status">
                  {["pending_verification", "in_progress", "not_started", "blocked"].map((s) => <option key={s} value={s}>{s.replace(/_/g, " ")}</option>)}
                </Select>
                <Input className="w-56" placeholder="Note" value={checkForm.note} onChange={(e) => setCheckForm({ ...checkForm, note: e.target.value })} />
                <Button size="sm" variant="secondary" disabled={updateCheck.isPending} onClick={() => updateCheck.mutate()}>Update check</Button>
                {updateCheck.isError && <span className="text-xs text-red-600">{(updateCheck.error as Error).message}</span>}
              </div>
            </CardContent>
          </Card>
          {missing.length > 0 && (
            <Card className="border-red-200">
              <CardContent className="p-4">
                <p className="mb-2 text-sm font-semibold text-red-700">Blocking issues ({missing.length})</p>
                <ul className="space-y-1 text-xs text-slate-600">
                  {missing.map((m, i) => <li key={i} className="rounded bg-red-50 px-2 py-1">{m}</li>)}
                </ul>
              </CardContent>
            </Card>
          )}
          <div className="grid gap-4 lg:grid-cols-2">
            <Card>
              <CardContent className="p-4">
                <p className="mb-2 text-sm font-semibold text-slate-800">Weather</p>
                <div className="mb-3 flex flex-wrap items-end gap-2">
                  <Input className="w-36" placeholder="City" value={weatherForm.city} onChange={(e) => setWeatherForm({ ...weatherForm, city: e.target.value })} />
                  <Input className="w-40" type="date" value={weatherForm.on_date} onChange={(e) => setWeatherForm({ ...weatherForm, on_date: e.target.value })} aria-label="Date" />
                  <Button size="sm" variant="secondary" disabled={!weatherForm.city.trim() || weatherCheck.isPending}
                    onClick={() => weatherCheck.mutate()}>Record check</Button>
                </div>
                <div className="flex flex-wrap items-end gap-2 border-t border-slate-100 pt-3">
                  <Input className="w-40" type="date" value={decisionForm.on_date} onChange={(e) => setDecisionForm({ ...decisionForm, on_date: e.target.value })} aria-label="Decision date" />
                  <Select value={decisionForm.decision} onChange={(e) => setDecisionForm({ ...decisionForm, decision: e.target.value })} aria-label="Decision">
                    {["proceed", "postpone", "cancel"].map((s) => <option key={s} value={s}>{s}</option>)}
                  </Select>
                  <Input className="w-48" placeholder="Note" value={decisionForm.note} onChange={(e) => setDecisionForm({ ...decisionForm, note: e.target.value })} />
                  <Button size="sm" disabled={!decisionForm.on_date || weatherDecision.isPending}
                    onClick={() => weatherDecision.mutate()}>Record decision</Button>
                </div>
                {(weatherCheck.isError || weatherDecision.isError) && (
                  <p className="mt-2 text-xs text-red-600">{((weatherCheck.error ?? weatherDecision.error) as Error)?.message}</p>
                )}
                <div className="mt-3">
                  <RecordTable rows={d.weather_checks} columns={["on_date", "condition", "retrieved_at", "decision"]} emptyTitle="No weather checks" />
                </div>
              </CardContent>
            </Card>
            <Card>
              <CardContent className="p-4">
                <p className="mb-2 text-sm font-semibold text-slate-800">Emergency plan & contacts</p>
                <Textarea className="mb-2 h-24 font-mono text-xs" placeholder='Plan JSON, e.g. {"location":"…","entrance":"…","coordinator":"…"}'
                  value={planJson} onChange={(e) => setPlanJson(e.target.value)} />
                <Button size="sm" variant="secondary" className="mb-3" disabled={!planJson.trim() || savePlan.isPending}
                  onClick={() => savePlan.mutate()}>Save plan</Button>
                {savePlan.isError && <p className="mb-2 text-xs text-red-600">{(savePlan.error as Error).message}</p>}
                <Textarea className="mb-2 h-24 font-mono text-xs" placeholder='Contacts JSON array, e.g. [{"name":"…","role":"event_lead","phone_or_email":"…"}]'
                  value={contactsJson} onChange={(e) => setContactsJson(e.target.value)} />
                <Button size="sm" variant="secondary" disabled={!contactsJson.trim() || saveContacts.isPending}
                  onClick={() => saveContacts.mutate()}>Save contacts</Button>
                {saveContacts.isError && <p className="mt-2 text-xs text-red-600">{(saveContacts.error as Error).message}</p>}
                <div className="mt-3">
                  <RecordTable rows={d.emergency_contacts} columns={["name", "role", "phone", "verified"]} emptyTitle="No emergency contacts" />
                </div>
              </CardContent>
            </Card>
          </div>
        </div>
      )}

      {tab === "risks" && (
        <div className="space-y-4">
          <Card><CardContent className="p-4">
            <p className="mb-3 text-sm font-semibold text-slate-800">Add hazard</p>
            <div className="grid gap-2 sm:grid-cols-3">
              <Input placeholder="Hazard" value={riskForm.hazard} onChange={(e) => setRiskForm({ ...riskForm, hazard: e.target.value })} />
              <Select value={riskForm.likelihood} onChange={(e) => setRiskForm({ ...riskForm, likelihood: e.target.value })} aria-label="Likelihood">
                {["low", "medium", "high"].map((s) => <option key={s}>{s}</option>)}
              </Select>
              <Select value={riskForm.severity} onChange={(e) => setRiskForm({ ...riskForm, severity: e.target.value })} aria-label="Severity">
                {["low", "medium", "high"].map((s) => <option key={s}>{s}</option>)}
              </Select>
              <Input className="sm:col-span-3" placeholder="Controls" value={riskForm.controls} onChange={(e) => setRiskForm({ ...riskForm, controls: e.target.value })} />
              <Input placeholder="Residual risk" value={riskForm.residual_risk} onChange={(e) => setRiskForm({ ...riskForm, residual_risk: e.target.value })} />
              <Input placeholder="Owner" value={riskForm.owner} onChange={(e) => setRiskForm({ ...riskForm, owner: e.target.value })} />
            </div>
            <Button size="sm" className="mt-3" disabled={!riskForm.hazard.trim() || addRisk.isPending}
              onClick={() => addRisk.mutate()}>Add to assessment</Button>
            {addRisk.isError && <span className="ml-2 text-xs text-red-600">{(addRisk.error as Error).message}</span>}
          </CardContent></Card>
          <RecordTable rows={d.risk_assessments} columns={["title", "severity", "status", "owner", "hazards"]} emptyTitle="No risk assessments" />
        </div>
      )}

      {tab === "medical" && (
        <div className="space-y-4">
          <Card><CardContent className="p-4">
            <p className="mb-3 text-sm font-semibold text-slate-800">Medical coverage actions</p>
            <div className="grid gap-3 lg:grid-cols-2">
              <div className="space-y-2 rounded-md border border-slate-100 p-3">
                <p className="text-xs font-semibold uppercase text-slate-400">Request medical quote</p>
                <Select value={medQuoteForm.contact_id} onChange={(e) => setMedQuoteForm({ ...medQuoteForm, contact_id: e.target.value })} aria-label="Medical provider">
                  <option value="">Provider contact…</option>
                  {medContacts.map((c) => <option key={String(c.id)} value={String(c.id)}>{String(c.name ?? c.id)}</option>)}
                </Select>
                <Input type="date" value={medQuoteForm.on_date} onChange={(e) => setMedQuoteForm({ ...medQuoteForm, on_date: e.target.value })} aria-label="Date" />
                <Input placeholder="Details" value={medQuoteForm.details} onChange={(e) => setMedQuoteForm({ ...medQuoteForm, details: e.target.value })} />
                <Button size="sm" variant="secondary" disabled={!medQuoteForm.contact_id || !medQuoteForm.on_date || medQuote.isPending}
                  onClick={() => medQuote.mutate()}>Request quote</Button>
                {medQuote.isError && <p className="text-xs text-red-600">{(medQuote.error as Error).message}</p>}
              </div>
              <div className="space-y-2 rounded-md border border-slate-100 p-3">
                <p className="text-xs font-semibold uppercase text-slate-400">Record medical booking</p>
                <Select value={medBookForm.contact_id} onChange={(e) => setMedBookForm({ ...medBookForm, contact_id: e.target.value })} aria-label="Medical provider">
                  <option value="">Provider contact…</option>
                  {medContacts.map((c) => <option key={String(c.id)} value={String(c.id)}>{String(c.name ?? c.id)}</option>)}
                </Select>
                <Input type="date" value={medBookForm.on_date} onChange={(e) => setMedBookForm({ ...medBookForm, on_date: e.target.value })} aria-label="Date" />
                <Input placeholder="Coverage" value={medBookForm.coverage} onChange={(e) => setMedBookForm({ ...medBookForm, coverage: e.target.value })} />
                <Input placeholder="Evidence id" value={medBookForm.evidence_id} onChange={(e) => setMedBookForm({ ...medBookForm, evidence_id: e.target.value })} />
                <Input placeholder="Reference" value={medBookForm.reference} onChange={(e) => setMedBookForm({ ...medBookForm, reference: e.target.value })} />
                <Button size="sm" variant="secondary" disabled={!medBookForm.contact_id || !medBookForm.on_date || !medBookForm.evidence_id || medBook.isPending}
                  onClick={() => medBook.mutate()}>Record booking</Button>
                {medBook.isError && <p className="text-xs text-red-600">{(medBook.error as Error).message}</p>}
              </div>
            </div>
          </CardContent></Card>
          <RecordTable rows={d.medical_bookings} columns={["provider", "on_date", "amount", "status", "tournament"]} emptyTitle="No medical bookings" />
          <RecordTable rows={d.medical_credentials} columns={["booking", "provider", "credential", "verified", "expires_at"]}
            onRowClick={setSelectedCred} emptyTitle="No credentials" />
          <RecordTable rows={d.medical_quotes} columns={["provider", "on_date", "amount", "status"]} emptyTitle="No quotes" />
        </div>
      )}

      {tab === "incidents" && (
        <div className="space-y-4">
          <Card><CardContent className="p-4">
            <p className="mb-3 text-sm font-semibold text-slate-800">Report incident</p>
            <div className="flex flex-wrap items-end gap-2">
              <Input className="w-72" placeholder="Description" value={incidentForm.description}
                onChange={(e) => setIncidentForm({ ...incidentForm, description: e.target.value })} />
              <Select value={incidentForm.severity} onChange={(e) => setIncidentForm({ ...incidentForm, severity: e.target.value })} aria-label="Severity">
                {["minor", "moderate", "major", "critical"].map((s) => <option key={s}>{s}</option>)}
              </Select>
              <Input className="w-40" placeholder="Location" value={incidentForm.location}
                onChange={(e) => setIncidentForm({ ...incidentForm, location: e.target.value })} />
              <Button size="sm" disabled={!incidentForm.description.trim() || addIncident.isPending}
                onClick={() => addIncident.mutate()}>Report</Button>
              {addIncident.isError && <span className="text-xs text-red-600">{(addIncident.error as Error).message}</span>}
            </div>
          </CardContent></Card>
          <RecordTable rows={d.incidents} columns={["title", "severity", "status", "tournament", "reported_at", "resolved_at"]}
            onRowClick={setSelectedIncident} emptyTitle="No incidents" />
        </div>
      )}
      {tab === "signoffs" && <RecordTable rows={d.signoffs} columns={["tournament", "event_date", "approved_by", "approved_at", "evidence_reviewed"]} emptyTitle="No sign-offs" />}

      <ActionDrawer
        key={`incident-${String(selectedIncident?.id ?? "none")}`}
        row={selectedIncident}
        title={selectedIncident ? `Incident · ${String(selectedIncident.id)}` : undefined}
        actions={incidentActions}
        onClose={() => setSelectedIncident(null)}
        onDone={invalidate}
      />
      <ActionDrawer
        key={`cred-${String(selectedCred?.id ?? "none")}`}
        row={selectedCred}
        title={selectedCred ? `Medical credential · ${String(selectedCred.id)}` : undefined}
        actions={credActions}
        onClose={() => setSelectedCred(null)}
        onDone={invalidate}
      />
    </div>
  );
}
