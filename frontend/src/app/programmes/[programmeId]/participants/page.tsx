"use client";

import { v1, type Rec } from "@/lib/api";
import { RecordTable, Tabs } from "@/components/records";
import { ActionDrawer, type RowAction } from "@/components/actions";
import {
  Button, Card, CardContent, EmptyState, ErrorState, Input, PageHeader, Select, Skeleton, StatusBadge,
} from "@/components/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";

export default function ParticipantsPage() {
  const { programmeId: pid } = useParams<{ programmeId: string }>();
  const [tab, setTab] = useState("register");
  const [selected, setSelected] = useState<Rec | null>(null);
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["participants", pid], queryFn: () => v1.participants(pid), refetchInterval: 15_000 });
  const contacts = useQuery({ queryKey: ["contacts", pid], queryFn: () => v1.contacts(pid), refetchInterval: 30_000 });

  const [form, setForm] = useState({ synthetic_name: "", dob: "", team: "", guardian_contact_id: "", tournament: "" });
  const register = useMutation({
    mutationFn: () => v1.registerParticipant(pid, { ...form, tournament: form.tournament || undefined }),
    onSuccess: () => {
      setForm({ synthetic_name: "", dob: "", team: "", guardian_contact_id: "", tournament: "" });
      qc.invalidateQueries({ queryKey: ["participants", pid] });
    },
  });

  if (q.isLoading) return <Skeleton className="h-72" />;
  if (q.isError) return <ErrorState error={q.error} />;
  const { participants, consents, flags } = q.data!;
  const consentsRestricted = !Array.isArray(consents);
  const flagsRestricted = !Array.isArray(flags);
  const consentsRows = consentsRestricted ? [] : consents;
  const flagsRows = flagsRestricted ? [] : flags;
  const flagsCount = flagsRestricted ? (flags as { count: number }).count : flagsRows.length;

  const cleared = participants.filter(
    (p) => p.approved && p.consent === "verified" && p.dob_verified_at,
  ).length;

  const guardians = (contacts.data ?? []).filter((c) => c.role === "guardian");

  const actions: RowAction[] = [
    {
      key: "age-check", label: "Run age check",
      fields: [
        { name: "on_date", label: "On date (blank = first match date)", type: "date" },
        { name: "under", label: "Under age", type: "number", defaultValue: 16 },
      ],
      run: (v) => v1.participantAgeCheck(pid, String(selected?.id), v.on_date ?? "", Number(v.under) || 16),
      hint: "Records eligibility for one match date; approval needs every match date.",
    },
    {
      key: "verify-age", label: "Verify date of birth",
      fields: [{ name: "source_checked", label: "Source checked (e.g. birth certificate sighted)", required: true }],
      run: (v) => v1.verifyParticipantAge(pid, String(selected?.id), v.source_checked ?? ""),
    },
    {
      key: "consent-request", label: "Request guardian consent",
      fields: [{ name: "message", label: "Message to guardian", type: "textarea", required: true }],
      run: (v) => v1.participantConsentRequest(pid, String(selected?.id), v.message ?? ""),
      hint: "Sends the consent form; creates an outbound approval.",
    },
    {
      key: "record-consent", label: "Record consent reply",
      fields: [{ name: "evidence_id", label: "Inbound reply / evidence id", required: true }],
      run: (v) => v1.recordParticipantConsent(pid, String(selected?.id), v.evidence_id ?? ""),
    },
    {
      key: "verify-consent", label: "Verify guardian consent",
      fields: [{ name: "evidence_id", label: "Evidence id", required: true }],
      run: (v) => v1.verifyParticipantConsent(pid, String(selected?.id), v.evidence_id ?? ""),
    },
    {
      key: "approve", label: "Approve participant",
      fields: [{ name: "tournament", label: "Tournament (blank = registered)", type: "text" }],
      run: (v) => v1.approveParticipant(pid, String(selected?.id), v.tournament ?? ""),
      hint: "Requires verified DOB, consent and age checks on every match date.",
    },
    {
      key: "flag", label: "Flag for review",
      fields: [{ name: "concern", label: "Concern", type: "textarea", required: true }],
      run: (v) => v1.flagParticipant(pid, String(selected?.id), v.concern ?? ""),
    },
  ];

  return (
    <div>
      <PageHeader
        title="Participants & Safeguarding"
        description={`${participants.length} registered · ${cleared} fully cleared · ${flagsCount} open flags`}
      />
      {(consentsRestricted || flagsRestricted) && (
        <p className="mb-3 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
          Safeguarding details (dates of birth, guardian contacts, consent evidence) are
          restricted. Ask a platform admin to grant the safeguarding capability to view them.
        </p>
      )}
      <Tabs
        active={tab}
        onChange={setTab}
        tabs={[
          { key: "register", label: "Participant register", count: participants.length },
          { key: "consents", label: "Guardian consent", count: consentsRestricted ? (consents as { count: number }).count : consentsRows.length },
          { key: "flags", label: "Safeguarding exceptions", count: flagsCount },
        ]}
      />

      {tab === "register" && (
        <div className="space-y-4">
          <Card><CardContent className="flex flex-wrap items-end gap-2 p-3">
            <Input className="w-44" placeholder="Synthetic name" value={form.synthetic_name}
              onChange={(e) => setForm({ ...form, synthetic_name: e.target.value })} />
            <Input className="w-36" type="date" placeholder="Date of birth" value={form.dob}
              onChange={(e) => setForm({ ...form, dob: e.target.value })} />
            <Input className="w-28" placeholder="Team" value={form.team}
              onChange={(e) => setForm({ ...form, team: e.target.value })} />
            <Select value={form.guardian_contact_id}
              onChange={(e) => setForm({ ...form, guardian_contact_id: e.target.value })} aria-label="Guardian">
              <option value="">Guardian contact…</option>
              {guardians.map((g) => <option key={String(g.id)} value={String(g.id)}>{String(g.name ?? g.id)}</option>)}
            </Select>
            <Input className="w-36" placeholder="Tournament (optional)" value={form.tournament}
              onChange={(e) => setForm({ ...form, tournament: e.target.value })} />
            <Button size="sm" disabled={!form.synthetic_name.trim() || !form.dob || !form.team.trim() || !form.guardian_contact_id || register.isPending}
              onClick={() => register.mutate()}>Register</Button>
            {register.isError && <span className="text-xs text-red-600">{(register.error as Error).message}</span>}
          </CardContent></Card>
          <RecordTable
            rows={participants}
            columns={["synthetic_name", "team", "tournament", "consent", "approved", "age_check", "dob_verified_at"]}
            onRowClick={setSelected}
            emptyTitle="No participants"
            emptyHint="Register a participant above or let the Safeguarding agent do it once teams exist. Every approval and consent verification is a human decision."
          />
        </div>
      )}
      {tab === "consents" && (
        consentsRestricted ? (
          <Card><EmptyState title="Consent records restricted" hint="Requires the safeguarding capability." /></Card>
        ) : (
          <RecordTable rows={consentsRows} columns={["participant", "guardian", "status", "verified_at", "evidence"]} emptyTitle="No consent records" />
        )
      )}
      {tab === "flags" && (
        flagsRestricted ? (
          <Card><EmptyState title="Safeguarding exceptions restricted" hint="Requires the safeguarding capability." /></Card>
        ) : flagsRows.length ? (
          <div className="space-y-2">
            {flagsRows.map((f, i) => (
              <Card key={String(f.id ?? i)} className="border-amber-200">
                <CardContent className="p-3 text-sm">
                  <StatusBadge status="blocked" /> <span className="ml-2 text-slate-700">{String(f.concern ?? "")}</span>
                  <p className="mt-1 text-xs text-slate-400">participant {String(f.participant ?? "—")}</p>
                </CardContent>
              </Card>
            ))}
          </div>
        ) : <Card><EmptyState title="No safeguarding exceptions" /></Card>
      )}

      <ActionDrawer
        key={String(selected?.id ?? "none")}
        row={selected}
        title={selected ? `Participant · ${String(selected.synthetic_name ?? selected.id)}` : undefined}
        actions={actions}
        onClose={() => setSelected(null)}
        onDone={() => qc.invalidateQueries({ queryKey: ["participants", pid] })}
      />
    </div>
  );
}
