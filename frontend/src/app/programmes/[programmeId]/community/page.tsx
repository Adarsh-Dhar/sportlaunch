"use client";

import { v1, type Rec } from "@/lib/api";
import { RecordTable, Tabs } from "@/components/records";
import {
  Button, Card, CardContent, ErrorState, Input, PageHeader, Select, Skeleton,
} from "@/components/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";

const STAGES = ["identified", "contacted", "interested", "declined"];

export default function CommunityPage() {
  const { programmeId: pid } = useParams<{ programmeId: string }>();
  const [tab, setTab] = useState("organisations");
  const [selected, setSelected] = useState<Rec | null>(null);
  const qc = useQueryClient();

  const orgs = useQuery({ queryKey: ["orgs", pid], queryFn: () => v1.organisations(pid), refetchInterval: 15_000 });
  const contacts = useQuery({ queryKey: ["contacts", pid], queryFn: () => v1.contacts(pid), refetchInterval: 15_000 });
  const outreach = useQuery({ queryKey: ["outreach", pid], queryFn: () => v1.outreach(pid), refetchInterval: 15_000 });

  const [orgForm, setOrgForm] = useState({ name: "", category: "ngo", city: "" });
  const addOrg = useMutation({
    mutationFn: () => v1.createOrganisation(pid, orgForm.name, orgForm.category, orgForm.city),
    onSuccess: () => { setOrgForm({ name: "", category: "ngo", city: "" }); qc.invalidateQueries({ queryKey: ["orgs", pid] }); },
  });
  const [contactForm, setContactForm] = useState({ name: "", email: "", role: "representative", category: "representative" });
  const addContact = useMutation({
    mutationFn: () => v1.createContact(pid, contactForm.name, contactForm.category, contactForm.email, contactForm.role),
    onSuccess: () => { setContactForm({ name: "", email: "", role: "representative", category: "representative" }); qc.invalidateQueries({ queryKey: ["contacts", pid] }); },
  });
  const stage = useMutation({
    mutationFn: ({ oid, s, ev }: { oid: string; s: string; ev: string }) => v1.setOrgStage(pid, oid, s, ev),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["orgs", pid] }),
  });
  const updateOrg = useMutation({
    mutationFn: ({ oid, body }: { oid: string; body: Record<string, unknown> }) => v1.updateOrganisation(pid, oid, body),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["orgs", pid] }),
  });

  const loading = orgs.isLoading || contacts.isLoading || outreach.isLoading;
  const error = orgs.error || contacts.error || outreach.error;

  return (
    <div>
      <PageHeader title="Community & CRM" description="Organisations, adult contacts and outreach pipeline." />
      <Tabs
        active={tab}
        onChange={setTab}
        tabs={[
          { key: "organisations", label: "Organisations", count: orgs.data?.length },
          { key: "contacts", label: "Contacts", count: contacts.data?.length },
          { key: "outreach", label: "Outreach" },
        ]}
      />
      {loading && <Skeleton className="h-72" />}
      {error && <ErrorState error={error} />}

      {tab === "organisations" && !loading && (
        <div className="space-y-4">
          <Card><CardContent className="flex flex-wrap items-end gap-2 p-3">
            <Input className="w-56" placeholder="Organisation name" value={orgForm.name} onChange={(e) => setOrgForm({ ...orgForm, name: e.target.value })} />
            <Select value={orgForm.category} onChange={(e) => setOrgForm({ ...orgForm, category: e.target.value })}>
              {["ngo", "school", "venue", "sponsor", "coach", "umpire", "volunteer", "medical", "supplier"].map((c) => <option key={c}>{c}</option>)}
            </Select>
            <Input className="w-40" placeholder="City" value={orgForm.city} onChange={(e) => setOrgForm({ ...orgForm, city: e.target.value })} />
            <Button size="sm" disabled={!orgForm.name.trim() || addOrg.isPending} onClick={() => addOrg.mutate()}>Add</Button>
            {addOrg.isError && <span className="text-xs text-red-600">{(addOrg.error as Error).message}</span>}
          </CardContent></Card>
          <RecordTable
            rows={orgs.data ?? []}
            columns={["name", "category", "city", "stage", "contact", "teams"]}
            onRowClick={setSelected}
            emptyHint="Organisations are discovered by the Community agent or added manually."
          />
        </div>
      )}

      {tab === "contacts" && !loading && (
        <div className="space-y-4">
          <Card><CardContent className="flex flex-wrap items-end gap-2 p-3">
            <Input className="w-48" placeholder="Name" value={contactForm.name} onChange={(e) => setContactForm({ ...contactForm, name: e.target.value })} />
            <Input className="w-56" placeholder="Email" type="email" value={contactForm.email} onChange={(e) => setContactForm({ ...contactForm, email: e.target.value })} />
            <Select value={contactForm.role} onChange={(e) => setContactForm({ ...contactForm, role: e.target.value })}>
              <option value="representative">Representative</option>
              <option value="guardian">Guardian</option>
            </Select>
            <Button size="sm" disabled={!contactForm.name.trim() || !contactForm.email.includes("@") || addContact.isPending} onClick={() => addContact.mutate()}>Add</Button>
            {addContact.isError && <span className="text-xs text-red-600">{(addContact.error as Error).message}</span>}
          </CardContent></Card>
          <RecordTable
            rows={contacts.data ?? []}
            columns={["name", "email", "role", "category", "opted_out", "organisation"]}
            onRowClick={setSelected}
            emptyHint="Only adult representatives and guardians may be contacts."
          />
        </div>
      )}

      {tab === "outreach" && !loading && outreach.data && (
        <div className="space-y-6">
          <section>
            <h2 className="mb-2 text-sm font-semibold text-slate-700">Campaigns</h2>
            <RecordTable rows={outreach.data.campaigns} columns={["subject", "status", "recipients", "max_messages", "expires_at"]} emptyTitle="No campaigns" />
          </section>
          <section>
            <h2 className="mb-2 text-sm font-semibold text-slate-700">Outbound messages</h2>
            <RecordTable rows={outreach.data.outbound} columns={["text", "source", "task"]} emptyTitle="Nothing sent yet" />
          </section>
          <section>
            <h2 className="mb-2 text-sm font-semibold text-slate-700">Inbound replies</h2>
            <RecordTable rows={outreach.data.inbound} columns={["text", "source", "task"]} emptyTitle="No replies yet" />
          </section>
          <section>
            <h2 className="mb-2 text-sm font-semibold text-slate-700">Follow-ups due</h2>
            <RecordTable rows={outreach.data.followups} columns={["note", "due", "done", "contact"]} emptyTitle="No follow-ups" />
          </section>
        </div>
      )}

      {selected && (
        <StagePanel
          row={selected}
          onClose={() => setSelected(null)}
          onStage={(s, ev) => stage.mutate({ oid: String(selected.id), s, ev })}
          stageBusy={stage.isPending}
          stageError={stage.isError ? (stage.error as Error).message : null}
          onUpdate={tab === "organisations" ? (body: Record<string, unknown>) => updateOrg.mutate({ oid: String(selected.id), body }) : undefined}
          updateBusy={updateOrg.isPending}
          updateError={updateOrg.isError ? (updateOrg.error as Error).message : null}
        />
      )}
    </div>
  );
}

function StagePanel({ row, onClose, onStage, stageBusy, stageError, onUpdate, updateBusy, updateError }: {
  row: Rec; onClose: () => void;
  onStage: (stage: string, evidence: string) => void;
  stageBusy: boolean; stageError: string | null;
  onUpdate?: (body: Record<string, unknown>) => void;
  updateBusy: boolean; updateError: string | null;
}) {
  const [s, setS] = useState(String(row.stage ?? "identified"));
  const [ev, setEv] = useState("");
  const [edit, setEdit] = useState({
    name: String(row.name ?? ""),
    category: String(row.category ?? ""),
    city: String(row.city ?? ""),
  });
  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-slate-900/30" onClick={onClose}>
      <div className="h-full w-full max-w-md overflow-y-auto bg-white p-5 shadow-xl" onClick={(e) => e.stopPropagation()}>
        <div className="mb-3 flex items-center justify-between">
          <h3 className="text-sm font-semibold">{String(row.name ?? row.id)}</h3>
          <button onClick={onClose} className="text-slate-400 hover:text-slate-700">✕</button>
        </div>
        <dl className="mb-4 space-y-1 text-sm">
          {Object.entries(row).filter(([k]) => !["id", "programme_id", "created", "data"].includes(k)).map(([k, v]) => (
            <div key={k} className="flex gap-2">
              <dt className="w-28 shrink-0 text-xs uppercase text-slate-400">{k.replace(/_/g, " ")}</dt>
              <dd className="text-slate-700">{typeof v === "object" ? JSON.stringify(v) : String(v ?? "—")}</dd>
            </div>
          ))}
        </dl>
        {onUpdate && (
          <div className="mb-4 border-t border-slate-100 pt-3">
            <p className="mb-2 text-xs font-semibold uppercase text-slate-400">Edit organisation</p>
            <div className="space-y-2">
              <Input value={edit.name} onChange={(e) => setEdit({ ...edit, name: e.target.value })} placeholder="Name" aria-label="Organisation name" />
              <Select value={edit.category} onChange={(e) => setEdit({ ...edit, category: e.target.value })} aria-label="Organisation category">
                {["ngo", "school", "venue", "sponsor", "coach", "umpire", "volunteer", "medical", "supplier"].map((c) => <option key={c}>{c}</option>)}
              </Select>
              <Input value={edit.city} onChange={(e) => setEdit({ ...edit, city: e.target.value })} placeholder="City" aria-label="Organisation city" />
              <Button
                size="sm"
                variant="secondary"
                disabled={updateBusy || !edit.name.trim()}
                onClick={() => onUpdate({ name: edit.name.trim(), category: edit.category, city: edit.city.trim() })}
              >
                Save details
              </Button>
              {updateError && <p className="text-xs text-red-600">{updateError}</p>}
            </div>
          </div>
        )}
        <div className="border-t border-slate-100 pt-3">
          <p className="mb-2 text-xs font-semibold uppercase text-slate-400">Pipeline stage</p>
          <div className="flex gap-2">
            <Select value={s} onChange={(e) => setS(e.target.value)}>
              {STAGES.map((x) => <option key={x}>{x}</option>)}
            </Select>
            <Input className="flex-1" placeholder="Evidence reply id (required for interested/declined)" value={ev} onChange={(e) => setEv(e.target.value)} />
          </div>
          <Button size="sm" className="mt-2" disabled={stageBusy} onClick={() => onStage(s, ev)}>Update stage</Button>
          {stageError && <p className="mt-1 text-xs text-red-600">{stageError}</p>}
        </div>
      </div>
    </div>
  );
}
