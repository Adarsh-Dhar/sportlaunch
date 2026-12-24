"use client";

import { v1, type MatrixMatch, type Rec, type StaffingNeed } from "@/lib/api";
import { RecordTable, Tabs } from "@/components/records";
import { ActionDrawer, type RowAction } from "@/components/actions";
import {
  Button, Card, CardContent, ErrorState, Input, PageHeader, Select, Skeleton, StatusBadge,
} from "@/components/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";

const ROLES = ["referee", "assistant_referee", "umpire", "scorer", "first_aid", "event_lead", "volunteer"];

export default function WorkforcePage() {
  const { programmeId: pid } = useParams<{ programmeId: string }>();
  const [tab, setTab] = useState("matrix");
  const [selected, setSelected] = useState<{ kind: "assignment" | "credential"; row: Rec } | null>(null);
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["workforce", pid], queryFn: () => v1.workforce(pid), refetchInterval: 15_000 });

  const [credForm, setCredForm] = useState({ contact_id: "", role: "referee", document: "" });
  const addCredential = useMutation({
    mutationFn: () => v1.staffCredential(pid, credForm.contact_id, credForm.role, credForm.document),
    onSuccess: () => {
      setCredForm({ contact_id: "", role: "referee", document: "" });
      qc.invalidateQueries({ queryKey: ["workforce", pid] });
    },
  });
  const [availForm, setAvailForm] = useState({ contact_id: "", on_date: "", role: "referee", tournament: "" });
  const requestAvail = useMutation({
    mutationFn: () => v1.availabilityRequest(pid, availForm.contact_id, availForm.on_date, availForm.role, availForm.tournament),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["workforce", pid] }),
  });
  const [assignForm, setAssignForm] = useState({ contact_id: "", on_date: "", role: "referee", evidence_id: "", tournament: "", match_id: "" });
  const assign = useMutation({
    mutationFn: () => v1.assignShift(pid, {
      contact_id: assignForm.contact_id, on_date: assignForm.on_date, role: assignForm.role,
      evidence_id: assignForm.evidence_id, tournament: assignForm.tournament || undefined,
      match_id: assignForm.match_id || undefined,
    }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["workforce", pid] }),
  });

  if (q.isLoading) return <Skeleton className="h-72" />;
  if (q.isError) return <ErrorState error={q.error} />;
  const d = q.data!;
  const needs: StaffingNeed[] = d.gaps?.needs ?? [];
  const gapList = needs.filter((n) => n.deficit > 0);
  const matrixMatches: MatrixMatch[] = d.matrix?.matches ?? [];
  const roles = [...new Set(matrixMatches.flatMap((m) => Object.keys(m.required_roles ?? {})))];
  const staffOptions = d.staff.map((s) => ({ id: String(s.id ?? s.contact ?? ""), name: String(s.name ?? s.contact ?? "") })).filter((s) => s.id);

  const assignmentActions: RowAction[] = [
    {
      key: "cancel", label: "Cancel assignment",
      fields: [{ name: "reason", label: "Reason", type: "textarea", required: true }],
      run: (v, r) => v1.cancelAssignment(pid, String(r.id), v.reason ?? ""),
      disabled: (r) => ["cancelled", "completed"].includes(String(r.status ?? "")),
    },
  ];
  const credentialActions: RowAction[] = [
    {
      key: "verify", label: "Verify qualification",
      fields: [
        { name: "role", label: "Role", type: "select", options: ROLES, defaultValue: String(selected?.row.role ?? "referee") },
        { name: "credential_id", label: "Credential id (optional)" },
      ],
      run: (v, r) => v1.verifyStaffCredential(pid, String(r.contact ?? r.contact_id ?? ""), v.role ?? "referee", v.credential_id ?? ""),
      hint: "Human verification that the qualification is genuine and current.",
    },
  ];

  const drawer = selected && (
    <ActionDrawer
      key={`${selected.kind}-${String(selected.row.id)}`}
      row={selected.row}
      title={selected.kind === "assignment" ? `Assignment · ${String(selected.row.id)}` : `Credential · ${String(selected.row.id)}`}
      actions={selected.kind === "assignment" ? assignmentActions : credentialActions}
      onClose={() => setSelected(null)}
      onDone={() => qc.invalidateQueries({ queryKey: ["workforce", pid] })}
    />
  );

  return (
    <div>
      <PageHeader
        title="Workforce & Volunteers"
        description={`${d.assignments.length} assignments · ${gapList.length} staffing gaps`}
      />
      <Tabs
        active={tab}
        onChange={setTab}
        tabs={[
          { key: "matrix", label: "Staffing matrix" },
          { key: "directory", label: "Staff directory", count: d.staff.length },
          { key: "credentials", label: "Qualifications", count: d.credentials.length },
          { key: "assignments", label: "Assignments", count: d.assignments.length },
          { key: "availability", label: "Availability", count: d.availability_requests.length },
        ]}
      />

      {tab === "matrix" && (
        <div className="space-y-4">
          <Card><CardContent className="p-4">
            <p className="mb-3 text-sm font-semibold text-slate-800">Staffing actions</p>
            <div className="grid gap-3 lg:grid-cols-3">
              <div className="space-y-2 rounded-md border border-slate-100 p-3">
                <p className="text-xs font-semibold uppercase text-slate-400">Request availability</p>
                <Select value={availForm.contact_id} onChange={(e) => setAvailForm({ ...availForm, contact_id: e.target.value })} aria-label="Staff member">
                  <option value="">Staff member…</option>
                  {staffOptions.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
                </Select>
                <Input type="date" value={availForm.on_date} onChange={(e) => setAvailForm({ ...availForm, on_date: e.target.value })} aria-label="Date" />
                <Select value={availForm.role} onChange={(e) => setAvailForm({ ...availForm, role: e.target.value })} aria-label="Role">
                  {ROLES.map((r) => <option key={r} value={r}>{r.replace(/_/g, " ")}</option>)}
                </Select>
                <Button size="sm" variant="secondary" disabled={!availForm.contact_id || !availForm.on_date || requestAvail.isPending}
                  onClick={() => requestAvail.mutate()}>Request</Button>
                {requestAvail.isError && <p className="text-xs text-red-600">{(requestAvail.error as Error).message}</p>}
              </div>
              <div className="space-y-2 rounded-md border border-slate-100 p-3">
                <p className="text-xs font-semibold uppercase text-slate-400">Record credential</p>
                <Select value={credForm.contact_id} onChange={(e) => setCredForm({ ...credForm, contact_id: e.target.value })} aria-label="Staff member">
                  <option value="">Staff member…</option>
                  {staffOptions.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
                </Select>
                <Select value={credForm.role} onChange={(e) => setCredForm({ ...credForm, role: e.target.value })} aria-label="Role">
                  {ROLES.map((r) => <option key={r} value={r}>{r.replace(/_/g, " ")}</option>)}
                </Select>
                <Input placeholder="Document / certificate" value={credForm.document}
                  onChange={(e) => setCredForm({ ...credForm, document: e.target.value })} />
                <Button size="sm" variant="secondary" disabled={!credForm.contact_id || !credForm.document.trim() || addCredential.isPending}
                  onClick={() => addCredential.mutate()}>Record</Button>
                {addCredential.isError && <p className="text-xs text-red-600">{(addCredential.error as Error).message}</p>}
              </div>
              <div className="space-y-2 rounded-md border border-slate-100 p-3">
                <p className="text-xs font-semibold uppercase text-slate-400">Assign shift</p>
                <Select value={assignForm.contact_id} onChange={(e) => setAssignForm({ ...assignForm, contact_id: e.target.value })} aria-label="Staff member">
                  <option value="">Staff member…</option>
                  {staffOptions.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
                </Select>
                <Input type="date" value={assignForm.on_date} onChange={(e) => setAssignForm({ ...assignForm, on_date: e.target.value })} aria-label="Date" />
                <Select value={assignForm.role} onChange={(e) => setAssignForm({ ...assignForm, role: e.target.value })} aria-label="Role">
                  {ROLES.map((r) => <option key={r} value={r}>{r.replace(/_/g, " ")}</option>)}
                </Select>
                <Input placeholder="Evidence (availability reply) id" value={assignForm.evidence_id}
                  onChange={(e) => setAssignForm({ ...assignForm, evidence_id: e.target.value })} />
                <Button size="sm" variant="secondary" disabled={!assignForm.contact_id || !assignForm.on_date || !assignForm.evidence_id || assign.isPending}
                  onClick={() => assign.mutate()}>Assign</Button>
                {assign.isError && <p className="text-xs text-red-600">{(assign.error as Error).message}</p>}
              </div>
            </div>
          </CardContent></Card>
          {gapList.length ? (
            <Card className="border-amber-200">
              <CardContent className="p-4">
                <p className="mb-2 text-sm font-semibold text-amber-800">Open staffing gaps ({gapList.length})</p>
                <ul className="max-h-80 space-y-1 overflow-y-auto text-xs text-slate-600">
                  {gapList.map((n, i) => (
                    <li key={i} className="rounded bg-amber-50 px-2 py-1">
                      {n.date} · {n.role.replace(/_/g, " ")}: need {n.needed}, covered {n.covered_by.length}
                      {n.candidates?.length ? ` — candidates: ${n.candidates.slice(0, 3).map((c) => c.name).join(", ")}` : ""}
                    </li>
                  ))}
                </ul>
              </CardContent>
            </Card>
          ) : (
            <Card><CardContent className="p-4"><StatusBadge status="verified" /> <span className="ml-2 text-sm text-slate-600">All match-day roles covered.</span></CardContent></Card>
          )}

          {matrixMatches.length > 0 && roles.length > 0 && (
            <Card>
              <CardContent className="p-0">
                <div className="overflow-x-auto">
                  <table className="w-full text-xs">
                    <thead className="border-b border-slate-200 bg-slate-50/60">
                      <tr>
                        <th className="px-3 py-2 text-left font-semibold uppercase text-slate-500">Match</th>
                        <th className="px-3 py-2 text-left font-semibold uppercase text-slate-500">Date</th>
                        {roles.map((r) => (
                          <th key={r} className="px-3 py-2 text-center font-semibold uppercase text-slate-500">{r.replace(/_/g, " ")}</th>
                        ))}
                        <th className="px-3 py-2 text-left font-semibold uppercase text-slate-500">Status</th>
                      </tr>
                    </thead>
                    <tbody>
                      {matrixMatches.map((m) => {
                        const req = m.required_roles ?? {};
                        const asg = m.assigned ?? {};
                        const complete = Object.entries(req).every(([r, n]) => (asg[r]?.length ?? 0) >= n);
                        return (
                          <tr key={m.match_id} className="border-b border-slate-100 last:border-0">
                            <td className="px-3 py-2 text-slate-700">
                              <span className="font-medium">{m.team_a} vs {m.team_b}</span>
                              <span className="ml-1 font-mono text-[10px] text-slate-400">{m.match_id}</span>
                            </td>
                            <td className="px-3 py-2 text-slate-500">{m.date}</td>
                            {roles.map((r) => {
                              const need = req[r] ?? 0;
                              const have = asg[r]?.length ?? 0;
                              if (!need) return <td key={r} className="px-3 py-2 text-center text-slate-300">—</td>;
                              const ok = have >= need;
                              return (
                                <td key={r} className={`px-3 py-2 text-center font-medium ${ok ? "text-emerald-700" : have > 0 ? "text-amber-600" : "text-red-600"}`}>
                                  {have}/{need}
                                </td>
                              );
                            })}
                            <td className="px-3 py-2">{complete ? <StatusBadge status="verified" /> : <StatusBadge status="blocked" />}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </CardContent>
            </Card>
          )}
        </div>
      )}
      {tab === "directory" && <RecordTable rows={d.staff} columns={["name", "role", "phone", "email", "status"]} emptyTitle="No staff" />}
      {tab === "credentials" && (
        <RecordTable rows={d.credentials} columns={["contact", "qualification", "role", "verified", "expires_at"]}
          onRowClick={(row) => setSelected({ kind: "credential", row })} emptyTitle="No credentials" />
      )}
      {tab === "assignments" && (
        <RecordTable rows={d.assignments} columns={["contact", "match", "date", "role", "status"]}
          onRowClick={(row) => setSelected({ kind: "assignment", row })} emptyTitle="No assignments" />
      )}
      {tab === "availability" && <RecordTable rows={d.availability_requests} columns={["contact", "date", "role", "status", "response"]} emptyTitle="No availability requests" />}
      {drawer}
    </div>
  );
}
