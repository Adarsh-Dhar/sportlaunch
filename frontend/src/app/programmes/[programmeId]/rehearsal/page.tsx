"use client";

import { v1, type Rec } from "@/lib/api";
import {
  Badge, Button, Card, CardContent, EmptyState, ErrorState, Input, PageHeader,
  Select, Skeleton, StatusBadge, Table, THead, Td, Th,
} from "@/components/ui";
import { Check } from "lucide-react";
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

export default function RehearsalPage() {
  const { programmeId: pid } = useParams<{ programmeId: string }>();
  const qc = useQueryClient();
  const [name, setName] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [kind, setKind] = useState("official_unavailable");
  const [fields, setFields] = useState({ tournament: "", on_date: "", match_id: "", contact_id: "", role: "", booking_id: "", venue_id: "", order_id: "", alert: "" });
  const [compare, setCompare] = useState<Rec | null>(null);
  const [lastPlan, setLastPlan] = useState<Rec | null>(null);
  const [disruptions, setDisruptions] = useState<Rec[]>([]);

  const list = useQuery({ queryKey: ["rehearsals", pid], queryFn: () => v1.rehearsals(pid) });
  const detail = useQuery({
    queryKey: ["rehearsal", pid, selected],
    queryFn: () => v1.rehearsal(pid, selected!),
    enabled: !!selected,
  });

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ["rehearsals", pid] });
    qc.invalidateQueries({ queryKey: ["rehearsal", pid, selected] });
  };

  const create = useMutation({
    mutationFn: () => v1.createRehearsal(pid, name || "Rehearsal"),
    onSuccess: (r) => { setSelected(String(r.id)); setDisruptions([]); setCompare(null); setLastPlan(null); invalidate(); },
  });
  const discard = useMutation({
    mutationFn: (rid: string) => v1.discardRehearsal(pid, rid),
    onSuccess: () => { setSelected(null); setCompare(null); invalidate(); },
  });
  const inject = useMutation({
    mutationFn: () => v1.injectRehearsalDisruption(pid, selected!, { kind, ...fields }),
    onSuccess: (r) => { setDisruptions((ds) => [...ds, r.disruption]); invalidate(); },
  });
  const rehearse = useMutation({
    mutationFn: (did: string) => v1.rehearseRecovery(pid, selected!, did),
    onSuccess: (r) => { setLastPlan(r.plan); invalidate(); },
  });
  const doCompare = useMutation({
    mutationFn: () => v1.compareRehearsal(pid, selected!),
    onSuccess: setCompare,
  });

  const rows = (list.data ?? []).filter((r) => r.status !== "discarded");
  const rec = detail.data;

  const steps = [
    { label: "Snapshot", done: !!selected },
    { label: "Inject", done: disruptions.length > 0 },
    { label: "Recover", done: !!lastPlan },
    { label: "Compare", done: !!compare },
    { label: "Discard", done: false },
  ];
  const currentStep = steps.findIndex((s) => !s.done);

  return (
    <div className="space-y-5">
      <PageHeader
        title="Rehearsal Mode"
        description="Simulate disruptions against an isolated snapshot. Nothing here sends email, books venues or touches live records."
        actions={<Badge className="bg-violet-50 text-violet-700 ring-violet-600/20">SIMULATED</Badge>}
      />

      <Card><CardContent className="flex flex-wrap items-end gap-3 p-4">
        <div>
          <label className="mb-1 block text-xs font-medium text-slate-500">Rehearsal name</label>
          <Input className="w-64" value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Matchday dry run" />
        </div>
        <Button onClick={() => create.mutate()} disabled={create.isPending}>
          {create.isPending ? "Snapshotting…" : "Create rehearsal from programme"}
        </Button>
        {create.isError && <span className="text-xs text-red-600">{(create.error as Error).message}</span>}
      </CardContent></Card>

      {list.isLoading && <Skeleton className="h-40" />}
      {list.isError && <ErrorState error={list.error} />}
      {!list.isLoading && !rows.length && (
        <EmptyState title="No rehearsals" hint="Create one to snapshot the current programme state." />
      )}

      {rows.length > 0 && (
        <Card><CardContent className="p-0">
          <Table><THead><tr><Th>Name</Th><Th>Created</Th><Th>Status</Th><Th /></tr></THead>
            <tbody>
              {rows.map((r) => (
                <tr key={String(r.id)} className={`border-b border-slate-100 ${selected === r.id ? "bg-brand-50/50" : ""}`}>
                  <Td className="font-medium">{String(r.name)}</Td>
                  <Td className="text-xs">{String(r.created_at ?? "").slice(0, 16).replace("T", " ")}</Td>
                  <Td><StatusBadge status={String(r.status)} /></Td>
                  <Td><Button size="sm" variant="ghost" onClick={() => { setSelected(String(r.id)); setDisruptions([]); setCompare(null); setLastPlan(null); }}>Open</Button></Td>
                </tr>
              ))}
            </tbody>
          </Table>
        </CardContent></Card>
      )}

      {selected && rec && (
        <div className="space-y-4">
          {/* Guided rehearsal steps */}
          <Card><CardContent className="p-4">
            <ol className="flex flex-wrap items-center gap-y-2">
              {steps.map((s, i) => {
                const state = s.done ? "done" : i === currentStep ? "current" : "todo";
                return (
                  <li key={s.label} className="flex items-center">
                    {i > 0 && <span className={`mx-2 h-px w-6 ${state !== "todo" ? "bg-violet-400" : "bg-slate-200"}`} />}
                    <span className={`flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-medium ${
                      state === "done"
                        ? "bg-emerald-50 text-emerald-700"
                        : state === "current"
                          ? "bg-violet-100 text-violet-800 ring-1 ring-inset ring-violet-300"
                          : "bg-slate-100 text-slate-400"
                    }`}>
                      {s.done ? <Check size={12} /> : <span>{i + 1}</span>}
                      {s.label}
                    </span>
                  </li>
                );
              })}
            </ol>
          </CardContent></Card>

          <Card className="border-violet-200"><CardContent className="p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <p className="text-sm font-semibold text-slate-800">{String(rec.name)} <Badge className="ml-1 bg-violet-50 text-violet-700">simulated</Badge></p>
                <p className="text-xs text-slate-500">Snapshot of {((rec.snapshot_kinds as string[]) ?? []).length} record kinds. Timeline events: {((rec.timeline as Rec[]) ?? []).length}</p>
              </div>
              <div className="flex gap-2">
                <Button size="sm" variant="secondary" onClick={() => doCompare.mutate()} disabled={doCompare.isPending}>Compare vs live</Button>
                <Button size="sm" variant="danger" onClick={() => { if (confirm("Discard this rehearsal? The snapshot will be dropped.")) discard.mutate(selected); }}>Discard rehearsal</Button>
              </div>
            </div>
          </CardContent></Card>

          <Card><CardContent className="p-4">
            <p className="mb-3 text-sm font-semibold text-slate-800">Inject a simulated disruption</p>
            <div className="grid gap-2 sm:grid-cols-4">
              <Select value={kind} onChange={(e) => setKind(e.target.value)} aria-label="Scenario">
                {SCENARIOS.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
              </Select>
              {(["tournament", "on_date", "match_id", "contact_id", "role", "booking_id", "venue_id", "order_id", "alert"] as const).map((f) => (
                <Input key={f} placeholder={f.replace(/_/g, " ")} value={fields[f]}
                  onChange={(e) => setFields({ ...fields, [f]: e.target.value })} />
              ))}
            </div>
            <div className="mt-2 flex items-center gap-3">
              <Button onClick={() => inject.mutate()} disabled={inject.isPending}>Inject disruption</Button>
              {inject.isError && <span className="text-xs text-red-600">{(inject.error as Error).message}</span>}
            </div>
            {disruptions.length > 0 && (
              <ul className="mt-3 space-y-1.5">
                {disruptions.map((d) => (
                  <li key={String(d.id)} className="flex flex-wrap items-center gap-2 rounded bg-violet-50/60 px-2 py-1.5 text-xs">
                    <Badge>{String(d.label ?? d.scenario)}</Badge>
                    <span className="text-slate-500">{String(d.id)}</span>
                    <Button size="sm" variant="secondary" className="ml-auto"
                      disabled={rehearse.isPending}
                      onClick={() => rehearse.mutate(String(d.id))}>
                      Generate &amp; rehearse recovery
                    </Button>
                  </li>
                ))}
              </ul>
            )}
          </CardContent></Card>

          {compare && (
            <Card><CardContent className="p-4">
              <p className="mb-2 text-sm font-semibold text-slate-800">Simulation vs live</p>
              <div className="grid gap-3 sm:grid-cols-2 text-sm">
                <div className="rounded-md bg-violet-50 p-3">
                  <p className="mb-1 text-xs font-semibold uppercase text-violet-600">Rehearsed (simulated)</p>
                  <p>Status: <StatusBadge status={String((compare.rehearsed_readiness as Rec | undefined)?.status ?? "n/a")} /></p>
                  <p className="mt-1 text-xs text-slate-500">{JSON.stringify((compare.rehearsed_readiness as Rec | undefined)?.summary ?? {})}</p>
                </div>
                <div className="rounded-md bg-slate-50 p-3">
                  <p className="mb-1 text-xs font-semibold uppercase text-slate-500">Live programme</p>
                  <p>Status: <StatusBadge status={String(compare.live_readiness_status ?? "n/a")} /></p>
                  <p className="mt-1 text-xs text-slate-500">{JSON.stringify(compare.live_summary ?? {})}</p>
                </div>
              </div>
              {((compare.recovery_plans as Rec[]) ?? []).length > 0 && (
                <ul className="mt-3 space-y-1 text-xs text-slate-600">
                  {((compare.recovery_plans as Rec[]) ?? []).map((p) => (
                    <li key={String(p.id)} className="flex items-center gap-2 rounded bg-slate-50 px-2 py-1">
                      plan {String(p.id)} — {String(p.status)} · executed: {((p.executed as string[]) ?? []).length}
                    </li>
                  ))}
                </ul>
              )}
              <p className="mt-2 text-[11px] text-slate-400">{String(compare.note ?? "")}</p>
            </CardContent></Card>
          )}

          {lastPlan && (
            <Card><CardContent className="p-4">
              <p className="mb-2 text-sm font-semibold text-slate-800">Latest simulated recovery plan</p>
              {(((lastPlan.alternatives as Rec[]) ?? [])).map((alt) => (
                <div key={String(alt.key)} className="mb-2 rounded-md border border-slate-200 p-2 text-xs">
                  <span className="font-medium">{String(alt.summary)}</span>
                  <span className="ml-2 text-slate-400">({((alt.actions as Rec[]) ?? []).length} action(s), simulated)</span>
                </div>
              ))}
            </CardContent></Card>
          )}
        </div>
      )}
    </div>
  );
}
