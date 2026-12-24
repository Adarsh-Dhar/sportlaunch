"use client";

import { v1, type Rec } from "@/lib/api";
import {
  Badge, Button, Card, CardContent, EmptyState, ErrorState, Input, PageHeader,
  Select, Skeleton, StatusBadge, Table, THead, Td, Th, Textarea,
} from "@/components/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";

const SCENARIOS = [
  { value: "official_unavailable", label: "Official unavailable" },
  { value: "venue_cancelled", label: "Venue cancelled" },
  { value: "medical_cancelled", label: "Medical provider cancelled" },
  { value: "weather_warning", label: "Weather warning" },
  { value: "supplier_delayed", label: "Supplier delivery delayed" },
];

const SCENARIO_LABEL: Record<string, string> = Object.fromEntries(SCENARIOS.map((s) => [s.value, s.label]));

function actionKey(alt: Rec, i: number) {
  return `${alt.key}:${i}`;
}

function PlanCard({ pid, plan, onChanged }: { pid: string; plan: Rec; onChanged: () => void }) {
  const [busy, setBusy] = useState("");
  const [approvals, setApprovals] = useState<Record<string, string>>({});
  const alternatives = (plan.alternatives as Rec[]) ?? [];
  const executed = (plan.executed as Record<string, Rec>) ?? {};

  const act = async (fn: () => Promise<unknown>, key: string) => {
    setBusy(key);
    try { await fn(); onChanged(); } finally { setBusy(""); }
  };

  return (
    <Card>
      <CardContent className="space-y-3 p-4">
        <div className="flex items-center justify-between">
          <p className="text-sm font-semibold text-slate-800">Recovery plan</p>
          <StatusBadge status={String(plan.status)} />
        </div>
        {alternatives.map((alt) => (
          <div key={String(alt.key)} className="rounded-md border border-slate-200 p-3">
            <div className="flex flex-wrap items-center gap-2">
              <p className="text-sm font-medium text-slate-800">{String(alt.summary)}</p>
              <Badge>{String(alt.responsible_agent ?? "")}</Badge>
              {Number(alt.estimated_budget_delta) !== 0 && (
                <Badge className="bg-slate-100">Δ ₹{Number(alt.estimated_budget_delta).toLocaleString("en-IN")}</Badge>
              )}
              {Number(alt.estimated_schedule_delta_days) !== 0 && (
                <Badge className="bg-slate-100">Δ {String(alt.estimated_schedule_delta_days)}d</Badge>
              )}
            </div>
            <ul className="mt-2 space-y-1.5">
              {((alt.actions as Rec[]) ?? []).map((a, i) => {
                const key = actionKey(alt, i);
                const done = executed[key];
                return (
                  <li key={key} className="flex flex-wrap items-center gap-2 rounded bg-slate-50 px-2 py-1.5 text-xs">
                    <code className="rounded bg-slate-200 px-1">{String(a.type)}</code>
                    <span className="text-slate-600">{JSON.stringify({ ...a, type: undefined }).slice(0, 120)}</span>
                    {done ? (
                      <StatusBadge status={String(done.status ?? (done.ok ? "done" : "failed"))} />
                    ) : approvals[key] ? (
                      <span className="ml-auto flex gap-1">
                        <Button size="sm" disabled={busy === key}
                          onClick={() => act(() => v1.decideRecovery(pid, approvals[key], true), key)}>
                          Approve
                        </Button>
                        <Button size="sm" variant="danger" disabled={busy === key}
                          onClick={() => act(() => v1.decideRecovery(pid, approvals[key], false), key)}>
                          Reject
                        </Button>
                      </span>
                    ) : (
                      <span className="ml-auto">
                        <Button size="sm" variant="secondary" disabled={busy === key}
                          onClick={() => act(async () => {
                            const a = await v1.requestRecoveryApproval(pid, String(plan.id), key);
                            setApprovals((m) => ({ ...m, [key]: String(a.id) }));
                          }, key)}>
                          Request approval
                        </Button>
                      </span>
                    )}
                  </li>
                );
              })}
            </ul>
          </div>
        ))}
        <p className="text-[11px] text-slate-400">
          Approval-gated: bookings, payments and communications always require a human decision. Executed actions are idempotent.
        </p>
      </CardContent>
    </Card>
  );
}

export default function DisruptionsPage() {
  const { programmeId: pid } = useParams<{ programmeId: string }>();
  const qc = useQueryClient();
  const [kind, setKind] = useState("official_unavailable");
  const [form, setForm] = useState({ tournament: "", on_date: "", match_id: "", contact_id: "", role: "", booking_id: "", venue_id: "", order_id: "", alert: "", description: "" });
  const [selected, setSelected] = useState<string | null>(null);

  const list = useQuery({ queryKey: ["disruptions", pid], queryFn: () => v1.disruptions(pid), refetchInterval: 15_000 });
  const detail = useQuery({
    queryKey: ["disruption", pid, selected],
    queryFn: () => v1.disruption(pid, selected!),
    enabled: !!selected,
  });
  const plans = useQuery({
    queryKey: ["recovery-plans", pid, selected],
    queryFn: () => v1.recoveryPlans(pid, selected ?? undefined),
    enabled: !!selected,
  });

  const report = useMutation({
    mutationFn: () => v1.reportDisruption(pid, { kind, ...form }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["disruptions", pid] }); },
  });
  const genPlan = useMutation({
    mutationFn: (did: string) => v1.disruptionPlan(pid, did),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["recovery-plans", pid] }),
  });

  const rows = list.data ?? [];
  const d = detail.data;

  return (
    <div className="space-y-5">
      <PageHeader title="Disruptions & Recovery" description="Report real-world disruptions, trace affected matches and approve recovery actions." />

      <Card><CardContent className="p-4">
        <p className="mb-3 text-sm font-semibold text-slate-800">Report a disruption</p>
        <div className="grid gap-2 sm:grid-cols-3">
          <Select value={kind} onChange={(e) => setKind(e.target.value)} aria-label="Scenario">
            {SCENARIOS.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
          </Select>
          {(["tournament", "on_date", "match_id", "contact_id", "role", "booking_id", "venue_id", "order_id", "alert"] as const).map((f) => (
            <Input key={f} placeholder={f.replace(/_/g, " ")} value={form[f]}
              onChange={(e) => setForm({ ...form, [f]: e.target.value })} />
          ))}
        </div>
        <Textarea className="mt-2" rows={2} placeholder="Description (optional)" value={form.description}
          onChange={(e) => setForm({ ...form, description: e.target.value })} />
        <div className="mt-2 flex items-center gap-3">
          <Button onClick={() => report.mutate()} disabled={report.isPending}>Report disruption</Button>
          {report.isError && <span className="text-xs text-red-600">{(report.error as Error).message}</span>}
        </div>
      </CardContent></Card>

      {list.isLoading && <Skeleton className="h-48" />}
      {list.isError && <ErrorState error={list.error} />}
      {!list.isLoading && !rows.length && (
        <EmptyState title="No disruptions reported" hint="Use the form above to inject a scenario such as an official cancellation." />
      )}

      {rows.length > 0 && (
        <Card><CardContent className="p-0">
          <Table><THead><tr><Th>Scenario</Th><Th>Reported</Th><Th>Severity</Th><Th>Affected matches</Th><Th>Status</Th><Th /></tr></THead>
            <tbody>
              {rows.map((r) => (
                <tr key={String(r.id)} className={`border-b border-slate-100 ${selected === r.id ? "bg-brand-50/50" : ""}`}>
                  <Td>{SCENARIO_LABEL[String(r.scenario)] ?? String(r.scenario ?? r.kind)}</Td>
                  <Td className="text-xs">{String(r.reported_at ?? r.created ?? "").slice(0, 16).replace("T", " ")}</Td>
                  <Td><Badge>{String(r.severity)}</Badge></Td>
                  <Td className="text-xs">{((r.affected_matches as Rec[]) ?? []).length} match(es)</Td>
                  <Td><StatusBadge status={String(r.status)} /></Td>
                  <Td><Button size="sm" variant="ghost" onClick={() => setSelected(String(r.id))}>Open</Button></Td>
                </tr>
              ))}
            </tbody>
          </Table>
        </CardContent></Card>
      )}

      {selected && d && (
        <div className="space-y-4">
          <Card><CardContent className="p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <p className="text-sm font-semibold text-slate-800">{SCENARIO_LABEL[String(d.scenario)] ?? String(d.label)}</p>
                <p className="text-xs text-slate-500">{String(d.description ?? "")}</p>
              </div>
              <div className="flex gap-2">
                <StatusBadge status={String(d.status)} />
                <Button size="sm" onClick={() => genPlan.mutate(String(d.id))} disabled={genPlan.isPending}>
                  {genPlan.isPending ? "Planning…" : "Generate recovery plan"}
                </Button>
              </div>
            </div>
            {((d.affected_now as Rec[]) ?? (d.affected_matches as Rec[]) ?? []).length > 0 && (
              <ul className="mt-3 space-y-1 text-xs text-slate-600">
                {(((d.affected_now as Rec[]) ?? d.affected_matches) as Rec[]).map((m) => (
                  <li key={String(m.match_id)} className="rounded bg-slate-50 px-2 py-1">
                    {String(m.match_id)} — {String(m.date)} {String(m.team_a)} v {String(m.team_b)}
                  </li>
                ))}
              </ul>
            )}
          </CardContent></Card>

          {(plans.data ?? []).map((p) => (
            <PlanCard key={String(p.id)} pid={pid} plan={p}
              onChanged={() => { qc.invalidateQueries({ queryKey: ["recovery-plans", pid] }); qc.invalidateQueries({ queryKey: ["matchday", pid] }); }} />
          ))}
          {plans.data && !plans.data.length && !genPlan.isPending && (
            <p className="text-sm text-slate-400">No recovery plan yet — generate one to see deterministic alternatives.</p>
          )}
        </div>
      )}
    </div>
  );
}
