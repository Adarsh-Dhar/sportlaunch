"use client";

import { v1, type Rec } from "@/lib/api";
import { RecordTable, Tabs } from "@/components/records";
import { ActionDrawer, type RowAction } from "@/components/actions";
import {
  Button, Card, CardContent, EmptyState, ErrorState, Input, PageHeader, Select, Skeleton,
} from "@/components/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";

// Must match the stage vocabulary written by the domain tools
// (save_sponsor / submit_application / record_interest / record_pledge).
const STAGES = ["identified", "proposal_sent", "interest_expressed", "agreement_signed", "money_received", "declined"];

export default function SponsorshipPage() {
  const { programmeId: pid } = useParams<{ programmeId: string }>();
  const [tab, setTab] = useState("pipeline");
  const [selected, setSelected] = useState<Rec | null>(null);
  const qc = useQueryClient();
  const sponsors = useQuery({ queryKey: ["sponsors", pid], queryFn: () => v1.sponsors(pid), refetchInterval: 15_000 });
  const outreach = useQuery({ queryKey: ["outreach", pid], queryFn: () => v1.outreach(pid), refetchInterval: 15_000 });
  const contacts = useQuery({ queryKey: ["contacts", pid], queryFn: () => v1.contacts(pid), refetchInterval: 30_000 });

  const [form, setForm] = useState({ name: "", contact_id: "", fit_reason: "" });
  const createSponsor = useMutation({
    mutationFn: () => v1.createSponsor(pid, { name: form.name, contact_id: form.contact_id, fit_reason: form.fit_reason }),
    onSuccess: () => {
      setForm({ name: "", contact_id: "", fit_reason: "" });
      qc.invalidateQueries({ queryKey: ["sponsors", pid] });
    },
  });

  if (sponsors.isLoading) return <Skeleton className="h-72" />;
  if (sponsors.isError) return <ErrorState error={sponsors.error} />;

  const rows = sponsors.data ?? [];
  const byStage = STAGES.map((s) => ({ stage: s, rows: rows.filter((r) => String(r.stage ?? "prospected") === s) }));
  const sponsorContacts = contacts.data ?? [];

  const actions: RowAction[] = [
    {
      key: "edit", label: "Edit prospect",
      fields: [
        { name: "name", label: "Name", defaultValue: String(selected?.name ?? ""), required: true },
        { name: "contact_id", label: "Contact id", defaultValue: String(selected?.contact ?? "") },
        { name: "fit_reason", label: "Fit reason", type: "textarea", defaultValue: String(selected?.fit ?? selected?.fit_reason ?? "") },
      ],
      run: (v, r) => v1.updateSponsor(pid, String(r.id), {
        name: v.name || undefined,
        contact_id: v.contact_id || undefined,
        fit_reason: v.fit_reason || undefined,
      }),
      hint: "Stage progression stays with the proposal / interest / pledge actions so the pipeline keeps its evidence trail.",
    },
    {
      key: "proposal", label: "Submit proposal",
      fields: [{ name: "proposal_text", label: "Proposal text", type: "textarea", required: true }],
      run: (v, r) => v1.sponsorProposal(pid, String(r.id), v.proposal_text ?? ""),
      hint: "Moves the sponsor to proposal stage (approval-gated outbound).",
    },
    {
      key: "interest", label: "Record interest",
      fields: [{ name: "evidence_id", label: "Inbound reply / evidence id", required: true }],
      run: (v, r) => v1.sponsorInterest(pid, String(r.id), v.evidence_id ?? ""),
    },
    {
      key: "pledge", label: "Record pledge",
      fields: [
        { name: "amount", label: "Amount", type: "number", required: true },
        { name: "money_received", label: "Money received?", type: "select", options: ["no", "yes"], defaultValue: "no" },
      ],
      run: (v, r) => v1.sponsorPledge(pid, String(r.id), Number(v.amount), v.money_received === "yes"),
      hint: "Human decision — records a funding commitment.",
    },
    {
      key: "deliverable", label: "Track deliverable",
      fields: [
        { name: "item", label: "Deliverable item", required: true },
        { name: "delivered", label: "Delivered?", type: "select", options: ["no", "yes"], defaultValue: "no" },
      ],
      run: (v, r) => v1.sponsorDeliverable(pid, String(r.id), v.item ?? "", v.delivered === "yes"),
    },
  ];

  return (
    <div>
      <PageHeader title="Sponsors & Grants" description="Funding pipeline from prospect to received." />
      <Tabs
        active={tab}
        onChange={setTab}
        tabs={[
          { key: "pipeline", label: "Pipeline", count: rows.length },
          { key: "outreach", label: "Communications", count: outreach.data?.outbound.length },
        ]}
      />

      {tab === "pipeline" && (
        <div className="space-y-4">
          <Card><CardContent className="flex flex-wrap items-end gap-2 p-3">
            <Input className="w-48" placeholder="Sponsor name" value={form.name}
              onChange={(e) => setForm({ ...form, name: e.target.value })} />
            <Select value={form.contact_id} onChange={(e) => setForm({ ...form, contact_id: e.target.value })} aria-label="Sponsor contact">
              <option value="">Contact…</option>
              {sponsorContacts.map((c) => <option key={String(c.id)} value={String(c.id)}>{String(c.name ?? c.id)}</option>)}
            </Select>
            <Input className="w-64" placeholder="Fit reason" value={form.fit_reason}
              onChange={(e) => setForm({ ...form, fit_reason: e.target.value })} />
            <Button size="sm" disabled={!form.name.trim() || !form.contact_id || createSponsor.isPending}
              onClick={() => createSponsor.mutate()}>Add sponsor</Button>
            {createSponsor.isError && <span className="text-xs text-red-600">{(createSponsor.error as Error).message}</span>}
          </CardContent></Card>
          {byStage.filter((g) => g.rows.length).map((g) => (
            <Card key={g.stage}>
              <CardContent className="p-0">
                <p className="border-b border-slate-100 px-4 py-2 text-xs font-semibold uppercase text-slate-500">
                  {g.stage} ({g.rows.length})
                </p>
                <table className="w-full text-sm">
                  <tbody>
                    {g.rows.map((r, i) => (
                      <tr key={String(r.id ?? i)} onClick={() => setSelected(r)}
                        className="cursor-pointer border-b border-slate-50 last:border-0 hover:bg-slate-50">
                        <td className="px-4 py-2 font-medium text-slate-800">{String(r.name ?? r.id)}</td>
                        <td className="px-4 py-2 text-slate-600">{String(r.amount ?? r.asked ?? "—")}</td>
                        <td className="px-4 py-2 text-xs text-slate-400">{String(r.fit_reason ?? r.notes ?? "")}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </CardContent>
            </Card>
          ))}
          {!rows.length && <Card><EmptyState title="No sponsors yet" hint="Add a sponsor above or let the Sponsorship agent discover and qualify funders." /></Card>}
        </div>
      )}

      {tab === "outreach" && outreach.data && (
        <div className="space-y-6">
          <RecordTable rows={outreach.data.outbound} columns={["text", "source"]} emptyTitle="No outreach sent" />
          <RecordTable rows={outreach.data.inbound} columns={["text", "source"]} emptyTitle="No replies" />
        </div>
      )}

      <ActionDrawer
        key={String(selected?.id ?? "none")}
        row={selected}
        title={selected ? `Sponsor · ${String(selected.name ?? selected.id)}` : undefined}
        actions={actions}
        onClose={() => setSelected(null)}
        onDone={() => qc.invalidateQueries({ queryKey: ["sponsors", pid] })}
      />
    </div>
  );
}
