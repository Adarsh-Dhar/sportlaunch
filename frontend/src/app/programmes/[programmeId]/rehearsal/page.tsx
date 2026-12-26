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

const SCENARIO_LABEL: Record<string, string> = Object.fromEntries(
  SCENARIOS.map((scenario) => [scenario.value, scenario.label])
);

// Which record references each scenario accepts. Only these fields are
// shown, so operators pick real records instead of guessing IDs.
const SCENARIO_FIELDS: Record<string, string[]> = {
  official_unavailable: ["tournament", "on_date", "match_id", "contact_id", "role"],
  venue_cancelled: ["tournament", "on_date", "booking_id", "venue_id"],
  medical_cancelled: ["tournament", "on_date", "booking_id"],
  weather_warning: ["tournament", "on_date", "alert"],
  supplier_delayed: ["tournament", "order_id", "today"],
};

const FIELD_LABELS: Record<string, string> = {
  tournament: "Tournament",
  on_date: "Match date",
  match_id: "Match",
  contact_id: "Official / contact",
  role: "Role",
  booking_id: "Booking",
  venue_id: "Venue",
  order_id: "Order",
  alert: "Alert",
  today: "As of date",
};

const FIELD_PLACEHOLDERS: Record<string, string> = {
  alert: "e.g. heavy rain, high wind, heat advisory",
};

const WEATHER_ALERTS = [
  "heavy rain",
  "high wind",
  "heat advisory",
  "lightning",
  "thunderstorm",
  "poor air quality",
];

const FIELD_KEYS = [
  "tournament",
  "on_date",
  "match_id",
  "contact_id",
  "role",
  "booking_id",
  "venue_id",
  "order_id",
  "alert",
  "today",
];

const EMPTY_FIELDS: Record<string, string> = Object.fromEntries(
  FIELD_KEYS.map((key) => [key, ""])
);

const RECORD_ID_FIELDS = new Set([
  "match_id",
  "contact_id",
  "booking_id",
  "venue_id",
  "order_id",
]);

type Suggestion = { value: string; label: string };

type ReadinessBlocker = {
  key?: string;
  requirement?: string;
  mandatory?: boolean;
  reason?: string;
  responsible_agent?: string;
  recommended_action?: string;
};

type ReadinessMatch = {
  match_id?: string;
  date?: string;
  slot?: number;
  stage?: string;
  team_a?: string;
  team_b?: string;
  match_status?: string;
  status?: string;
  blockers?: ReadinessBlocker[];
};

type Readiness = {
  status?: string;
  summary?: Rec;
  matches?: ReadinessMatch[];
};

function asReadiness(v: unknown): Readiness | null {
  return v && typeof v === "object" ? (v as Readiness) : null;
}

function readinessMatchLabel(m: ReadinessMatch): string {
  const teams = [m.team_a, m.team_b].filter(Boolean).join(" vs ");
  return (
    [m.date, teams || m.stage || "", m.match_id].filter(Boolean).join(" · ") ||
    "Match"
  );
}

function blockerId(b: ReadinessBlocker): string {
  return String(b.key ?? b.requirement ?? "");
}

function blockersByMatch(r: Readiness | null): Map<string, ReadinessBlocker[]> {
  const map = new Map<string, ReadinessBlocker[]>();
  for (const m of r?.matches ?? []) {
    map.set(String(m.match_id ?? ""), m.blockers ?? []);
  }
  return map;
}

function diffBlockers(base: Readiness | null, sim: Readiness | null) {
  const baseMap = blockersByMatch(base);
  const simMap = blockersByMatch(sim);
  const matchIds = new Set([...baseMap.keys(), ...simMap.keys()]);
  const introduced: { match: ReadinessMatch; blocker: ReadinessBlocker }[] = [];
  const resolved: { match: ReadinessMatch; blocker: ReadinessBlocker }[] = [];
  const matchById = new Map<string, ReadinessMatch>();
  for (const m of [...(base?.matches ?? []), ...(sim?.matches ?? [])]) {
    matchById.set(String(m.match_id ?? ""), m);
  }
  const hasBaselineDetail = base?.matches != null;
  for (const id of matchIds) {
    const baseKeys = new Set((baseMap.get(id) ?? []).map(blockerId));
    const simKeys = new Set((simMap.get(id) ?? []).map(blockerId));
    const match = matchById.get(id) ?? { match_id: id };
    for (const b of simMap.get(id) ?? []) {
      if (!baseKeys.has(blockerId(b))) introduced.push({ match, blocker: b });
    }
    if (hasBaselineDetail) {
      for (const b of baseMap.get(id) ?? []) {
        if (!simKeys.has(blockerId(b))) resolved.push({ match, blocker: b });
      }
    }
  }
  return { introduced, resolved, hasBaselineDetail };
}

function SummaryChips({ r }: { r: Readiness | null }) {
  const s = r?.summary;
  if (!s) return null;
  const chips: [string, unknown][] = [
    ["GO", s.go],
    ["AT RISK", s.at_risk],
    ["NO GO", s.no_go],
    ["blockers", s.blockers],
    ["critical", s.critical_blockers],
  ];
  return (
    <p className="mt-1 text-xs text-slate-500">
      {chips
        .filter(([, v]) => typeof v === "number")
        .map(([label, v]) => `${v} ${label.toLowerCase()}`)
        .join(" · ")}
    </p>
  );
}

function recLabel(r: Rec, keys: string[]): string {
  const parts = keys
    .map((k) => r[k])
    .filter((v): v is string => typeof v === "string" && v.length > 0);
  const date = typeof r.date === "string" ? r.date : "";
  const when = [date, typeof r.on_date === "string" ? r.on_date : ""]
    .filter(Boolean)
    .join(" ");
  const text = parts.join(" · ");
  return [when, text].filter(Boolean).join(" — ") || String(r.id ?? "");
}

function uniqueStrings(values: unknown[]): string[] {
  return [...new Set(values.filter((v): v is string => typeof v === "string" && v.length > 0))];
}

function SuggestField({
  fieldKey,
  value,
  onChange,
  options,
  listId,
}: {
  fieldKey: string;
  value: string;
  onChange: (v: string) => void;
  options?: Suggestion[];
  listId: string;
}) {
  const isDate = fieldKey === "on_date" || fieldKey === "today";
  const label = FIELD_LABELS[fieldKey] ?? fieldKey.replace(/_/g, " ");
  const inputId = `${listId}-input`;

  if (RECORD_ID_FIELDS.has(fieldKey)) {
    return (
      <div>
        <label htmlFor={inputId} className="mb-1 block text-xs font-medium text-slate-500">
          {label}
        </label>
        <Select
          id={inputId}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          className="w-full"
        >
          <option value="">Any / not specified</option>
          {(options ?? []).map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </Select>
      </div>
    );
  }

  return (
    <div>
      <label htmlFor={inputId} className="mb-1 block text-xs font-medium text-slate-500">
        {label}
      </label>
      <Input
        id={inputId}
        list={options?.length ? listId : undefined}
        type={isDate ? "date" : "text"}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={FIELD_PLACEHOLDERS[fieldKey]}
      />
      {options?.length ? (
        <datalist id={listId}>
          {options.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </datalist>
      ) : null}
    </div>
  );
}

export default function RehearsalPage() {
  const { programmeId: pid } = useParams<{ programmeId: string }>();
  const qc = useQueryClient();
  const [name, setName] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [kind, setKind] = useState("official_unavailable");
  const [fields, setFields] = useState<Record<string, string>>({ ...EMPTY_FIELDS });
  const [compare, setCompare] = useState<Rec | null>(null);
  const [lastPlan, setLastPlan] = useState<Rec | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const visibleFields = SCENARIO_FIELDS[kind] ?? [];

  const resetSimulation = () => {
    setFields({ ...EMPTY_FIELDS });
    setCompare(null);
    setLastPlan(null);
  };

  const list = useQuery({ queryKey: ["rehearsals", pid], queryFn: () => v1.rehearsals(pid) });
  const detail = useQuery({
    queryKey: ["rehearsal", pid, selected],
    queryFn: () => v1.rehearsal(pid, selected!),
    enabled: !!selected,
  });

  // Record suggestions for the inject form — fetched lazily per scenario.
  const tQ = useQuery({
    queryKey: ["rehearsal-suggest-tournament", pid],
    queryFn: () => v1.tournament(pid),
    enabled: !!selected,
  });
  const vQ = useQuery({
    queryKey: ["rehearsal-suggest-venues", pid],
    queryFn: () => v1.venues(pid),
    enabled: !!selected && kind === "venue_cancelled",
  });
  const wfQ = useQuery({
    queryKey: ["rehearsal-suggest-workforce", pid],
    queryFn: () => v1.workforce(pid),
    enabled: !!selected && kind === "official_unavailable",
  });
  const cQ = useQuery({
    queryKey: ["rehearsal-suggest-contacts", pid],
    queryFn: () => v1.contacts(pid),
    enabled: !!selected && kind === "official_unavailable",
  });
  const pQ = useQuery({
    queryKey: ["rehearsal-suggest-procurement", pid],
    queryFn: () => v1.procurement(pid),
    enabled: !!selected && kind === "supplier_delayed",
  });
  const sQ = useQuery({
    queryKey: ["rehearsal-suggest-safety", pid],
    queryFn: () => v1.safety(pid),
    enabled: !!selected && kind === "medical_cancelled",
  });

  const tournamentRecord = tQ.data?.tournament as Rec | null | undefined;
  const tournamentRef =
    (tournamentRecord
      ? String(
          tournamentRecord.id ??
            tournamentRecord.name ??
            tournamentRecord.canonical_name ??
            ""
        )
      : "") || String(tQ.data?.matches?.[0]?.tournament ?? "");

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ["rehearsals", pid] });
    qc.invalidateQueries({ queryKey: ["rehearsal", pid, selected] });
  };

  const create = useMutation({
    mutationFn: () => v1.createRehearsal(pid, name || "Rehearsal"),
    onSuccess: (r) => {
      setSelected(String(r.id));
      resetSimulation();
      invalidate();
    },
  });
  const discard = useMutation({
    mutationFn: (rid: string) => v1.discardRehearsal(pid, rid),
    onSuccess: () => {
      setSelected(null);
      setCompare(null);
      resetSimulation();
      setNotice("Rehearsal discarded — the snapshot was dropped and no live records were affected.");
      invalidate();
    },
  });
  const inject = useMutation({
    mutationFn: () => {
      const payload = Object.fromEntries(
        visibleFields
          .map((field) => [field, fields[field] ?? ""] as const)
          .filter(([, value]) => value.trim() !== "")
      );
      return v1.injectRehearsalDisruption(pid, selected!, { kind, ...payload });
    },
    onSuccess: () => {
      setFields({ ...EMPTY_FIELDS });
      invalidate();
    },
  });
  const rehearse = useMutation({
    mutationFn: (did: string) => v1.rehearseRecovery(pid, selected!, did),
    onSuccess: (r) => { setLastPlan(r.plan); invalidate(); },
  });
  const doCompare = useMutation({
    mutationFn: () =>
      v1.compareRehearsal(pid, selected!, tournamentRef || undefined),
    onSuccess: setCompare,
  });

  const rows = (list.data ?? []).filter((r) => r.status !== "discarded");
  const rec = detail.data;
  const timeline = Array.isArray(rec?.timeline) ? (rec.timeline as Rec[]) : [];
  const injectedDisruptions = timeline.flatMap((event, index) => {
    if (event.event !== "disruption_injected") return [];
    const kind = String(event.kind ?? "");
    return [{
      id: String(event.disruption_id ?? `event-${index}`),
      kind,
      label: SCENARIO_LABEL[kind] ?? kind,
    }];
  });
  const hasRehearsed =
    !!lastPlan || timeline.some((event) => event.event === "recovery_rehearsed");

  const baselineReadiness = compare ? asReadiness(compare.baseline_readiness) : null;
  const rehearsedReadiness = compare ? asReadiness(compare.rehearsed_readiness) : null;
  const liveReadiness = compare ? asReadiness(compare.live_readiness) : null;
  const blockerDiff = compare
    ? diffBlockers(baselineReadiness, rehearsedReadiness)
    : null;

  const steps = [
    { label: "Snapshot", done: !!selected },
    { label: "Inject", done: injectedDisruptions.length > 0 },
    { label: "Recover", done: hasRehearsed },
    { label: "Compare", done: !!compare },
    { label: "Discard", done: false },
  ];
  const currentStep = steps.findIndex((s) => !s.done);

  const STEP_HINTS = [
    "Pick a rehearsal below (or create one) to snapshot the current programme state.",
    "Choose a scenario and reference real programme records — nothing is sent or booked.",
    "Generate a recovery plan and rehearse its approvals inside the snapshot.",
    "Compare the simulated outcome against live readiness for the same tournament.",
    "Discard the rehearsal when you are done — the snapshot is dropped entirely.",
  ];

  // -- suggestion lists -------------------------------------------------------
  const matches = tQ.data?.matches ?? [];
  const teamName = new Map(
    (tQ.data?.teams ?? []).map((t) => [String(t.id), String(t.name ?? t.id)])
  );
  const matchLabel = (m: Rec) => {
    const teams = [m.team_a, m.team_b]
      .map((id) => teamName.get(String(id)) ?? String(id ?? ""))
      .filter(Boolean)
      .join(" vs ");
    return [m.date, m.slot ? `slot ${m.slot}` : "", teams || String(m.stage ?? "")]
      .filter(Boolean)
      .join(" · ");
  };

  const venueName = new Map(
    (vQ.data?.venues ?? []).map((v) => [String(v.id), String(v.name ?? v.id)])
  );

  const venueBookingOptions = (vQ.data?.bookings ?? []).map((b) => ({
    value: String(b.id),
    label:
      recLabel(b, ["venue", "date", "status"]) +
      (venueName.get(String(b.venue)) ? ` (${venueName.get(String(b.venue))})` : "") ||
      String(b.id),
  }));
  const medicalBookingOptions = (sQ.data?.medical_bookings ?? []).map((b) => ({
    value: String(b.id),
    label: recLabel(b, ["provider", "service", "on_date", "date", "status"]) || String(b.id),
  }));

  const suggestions: Record<string, Suggestion[]> = {
    tournament: uniqueStrings([
      ...(tQ.data?.tournament ? [String((tQ.data.tournament as Rec).name ?? (tQ.data.tournament as Rec).id)] : []),
      ...matches.map((m) => m.tournament),
    ]).map((t) => ({ value: t, label: t })),
    on_date: uniqueStrings(matches.map((m) => m.date)).map((d) => ({
      value: d,
      label: d,
    })),
    match_id: matches.map((m) => ({
      value: String(m.id),
      label: matchLabel(m) || String(m.id),
    })),
    contact_id: (cQ.data ?? []).map((c) => ({
      value: String(c.id),
      label: String(c.name ?? c.id),
    })),
    role: uniqueStrings([
      ...(wfQ.data?.assignments ?? []).map((a) => a.role),
      ...(wfQ.data?.gaps?.needs ?? []).map((n) => n.role),
    ]).map((r) => ({ value: r, label: r })),
    booking_id:
      kind === "venue_cancelled"
        ? venueBookingOptions
        : kind === "medical_cancelled"
          ? medicalBookingOptions
          : [],
    venue_id: (vQ.data?.venues ?? []).map((v) => ({
      value: String(v.id),
      label: String(v.name ?? v.id),
    })),
    order_id: (pQ.data?.orders ?? []).map((o) => ({
      value: String(o.id),
      label: recLabel(o, ["item", "description", "supplier", "status"]) || String(o.id),
    })),
    alert: WEATHER_ALERTS.map((a) => ({ value: a, label: a })),
    today: [],
  };

  return (
    <div className="space-y-5">
      <PageHeader
        title="Rehearsal Mode"
        description="Simulate disruptions against an isolated snapshot. Nothing here sends email, books venues or touches live records."
        actions={<Badge className="bg-violet-50 text-violet-700 ring-violet-600/20">SIMULATED</Badge>}
      />

      {notice && (
        <div className="flex items-start gap-2 rounded-md border border-emerald-200 bg-emerald-50 p-3 text-sm text-emerald-800">
          <Check size={16} className="mt-0.5 shrink-0" />
          <span className="flex-1">{notice}</span>
          <button
            type="button"
            onClick={() => setNotice(null)}
            className="text-emerald-600 hover:text-emerald-800"
            aria-label="Dismiss"
          >
            ×
          </button>
        </div>
      )}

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
                  <Td><Button size="sm" variant="ghost" onClick={() => { setSelected(String(r.id)); resetSimulation(); }}>Open</Button></Td>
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
            {currentStep >= 0 && currentStep < STEP_HINTS.length && (
              <p className="mt-3 text-xs text-slate-500">
                Step {currentStep + 1} — {STEP_HINTS[currentStep]}
              </p>
            )}
          </CardContent></Card>

          <Card className="border-violet-200"><CardContent className="p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <p className="text-sm font-semibold text-slate-800">{String(rec.name)} <Badge className="ml-1 bg-violet-50 text-violet-700">simulated</Badge></p>
                <p className="text-xs text-slate-500">Snapshot of {((rec.snapshot_kinds as string[]) ?? []).length} record kinds. Timeline events: {((rec.timeline as Rec[]) ?? []).length}</p>
              </div>
              <div className="flex flex-col items-end gap-1">
                <div className="flex gap-2">
                  <Button size="sm" variant="secondary" onClick={() => doCompare.mutate()} disabled={doCompare.isPending || !tournamentRef} title={tournamentRef ? `Compare ${tournamentRef}` : "No tournament found for comparison"}>Compare vs live</Button>
                  <Button size="sm" variant="danger" onClick={() => { if (confirm("Discard this rehearsal? The snapshot will be dropped.")) discard.mutate(selected); }}>Discard rehearsal</Button>
                </div>
                {!tournamentRef && <span className="text-[11px] text-slate-400">No tournament found for comparison.</span>}
              </div>
            </div>
          </CardContent></Card>

          <Card><CardContent className="p-4">
            <p className="mb-1 text-sm font-semibold text-slate-800">Inject a simulated disruption</p>
            <p className="mb-3 text-xs text-slate-500">
              Pick a scenario, then reference real records from the dropdowns — or leave fields blank to affect every match on the date.
            </p>
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              <div>
                <label className="mb-1 block text-xs font-medium text-slate-500">Scenario</label>
                <Select value={kind} onChange={(e) => setKind(e.target.value)} aria-label="Scenario" className="w-full">
                  {SCENARIOS.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
                </Select>
              </div>
              {visibleFields.map((f) => (
                <SuggestField
                  key={f}
                  fieldKey={f}
                  value={fields[f] ?? ""}
                  onChange={(v) => setFields({ ...fields, [f]: v })}
                  options={suggestions[f]}
                  listId={`rehearsal-${pid}-${f}`}
                />
              ))}
            </div>
            <div className="mt-3 flex items-center gap-3">
              <Button onClick={() => inject.mutate()} disabled={inject.isPending}>Inject disruption</Button>
              {inject.isError && <span className="text-xs text-red-600">{(inject.error as Error).message}</span>}
            </div>
            {injectedDisruptions.length > 0 && (
              <ul className="mt-3 space-y-1.5">
                {injectedDisruptions.map((d) => (
                  <li key={d.id} className="flex flex-wrap items-center gap-2 rounded bg-violet-50/60 px-2 py-1.5 text-xs">
                    <Badge>{d.label}</Badge>
                    <span className="text-slate-500">{d.id}</span>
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
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                <p className="text-sm font-semibold text-slate-800">Simulation vs live</p>
                <Badge className="bg-violet-50 text-violet-700 ring-violet-600/20">simulated</Badge>
              </div>

              <div className="grid gap-3 sm:grid-cols-3">
                <div className="rounded-md border border-slate-200 bg-slate-50 p-3">
                  <p className="text-xs font-semibold uppercase text-slate-500">Original readiness</p>
                  <p className="mt-1"><StatusBadge status={baselineReadiness?.status ?? "n/a"} /></p>
                  <SummaryChips r={baselineReadiness} />
                </div>
                <div className="rounded-md border border-violet-200 bg-violet-50 p-3">
                  <p className="text-xs font-semibold uppercase text-violet-600">Simulated readiness</p>
                  <p className="mt-1"><StatusBadge status={rehearsedReadiness?.status ?? "n/a"} /></p>
                  <SummaryChips r={rehearsedReadiness} />
                </div>
                <div className="rounded-md border border-blue-200 bg-blue-50 p-3">
                  <p className="text-xs font-semibold uppercase text-blue-600">Live readiness</p>
                  <p className="mt-1"><StatusBadge status={String(compare.live_readiness_status ?? liveReadiness?.status ?? "n/a")} /></p>
                  <SummaryChips r={liveReadiness ?? { summary: compare.live_summary as Rec | undefined }} />
                </div>
              </div>

              {blockerDiff && (blockerDiff.introduced.length > 0 || blockerDiff.resolved.length > 0 || (rehearsedReadiness?.matches?.length ?? 0) > 0) && (
                <div className="mt-4 grid gap-3 lg:grid-cols-2">
                  <div className="rounded-md border border-red-200 bg-red-50/50 p-3">
                    <p className="text-xs font-semibold uppercase text-red-600">
                      Newly introduced blockers ({blockerDiff.introduced.length})
                    </p>
                    {blockerDiff.introduced.length === 0 ? (
                      <p className="mt-2 text-xs text-slate-500">None — the simulation introduced no new blockers.</p>
                    ) : (
                      <ul className="mt-2 space-y-1.5">
                        {blockerDiff.introduced.map((d, i) => (
                          <li key={`new-${i}`} className="rounded bg-white/70 px-2 py-1.5 text-xs">
                            <span className="font-medium text-slate-700">{String(d.blocker.requirement ?? d.blocker.key)}</span>
                            {d.blocker.mandatory && <Badge className="ml-1.5 bg-red-50 text-red-700 ring-red-600/20">mandatory</Badge>}
                            <p className="text-slate-500">{readinessMatchLabel(d.match)}{d.blocker.reason ? ` — ${d.blocker.reason}` : ""}</p>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                  <div className="rounded-md border border-emerald-200 bg-emerald-50/50 p-3">
                    <p className="text-xs font-semibold uppercase text-emerald-600">
                      Resolved blockers ({blockerDiff.resolved.length})
                    </p>
                    {!blockerDiff.hasBaselineDetail ? (
                      <p className="mt-2 text-xs text-slate-500">Baseline detail unavailable for rehearsals created before per-match readiness was recorded.</p>
                    ) : blockerDiff.resolved.length === 0 ? (
                      <p className="mt-2 text-xs text-slate-500">None — no baseline blockers were cleared by the rehearsal.</p>
                    ) : (
                      <ul className="mt-2 space-y-1.5">
                        {blockerDiff.resolved.map((d, i) => (
                          <li key={`res-${i}`} className="rounded bg-white/70 px-2 py-1.5 text-xs">
                            <span className="font-medium text-slate-700">{String(d.blocker.requirement ?? d.blocker.key)}</span>
                            <p className="text-slate-500">{readinessMatchLabel(d.match)}{d.blocker.reason ? ` — ${d.blocker.reason}` : ""}</p>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                </div>
              )}

              {(rehearsedReadiness?.matches?.length ?? 0) > 0 && (
                <div className="mt-4">
                  <p className="mb-2 text-xs font-semibold uppercase text-slate-500">Match readiness transitions</p>
                  <Table><THead><tr><Th>Match</Th><Th>Original</Th><Th>Simulated</Th><Th>Live</Th></tr></THead>
                    <tbody>
                      {(rehearsedReadiness?.matches ?? []).map((m) => {
                        const baseMatch = (baselineReadiness?.matches ?? []).find(
                          (b) => String(b.match_id) === String(m.match_id)
                        );
                        const liveMatch = (liveReadiness?.matches ?? []).find(
                          (l) => String(l.match_id) === String(m.match_id)
                        );
                        return (
                          <tr key={String(m.match_id)} className="border-b border-slate-100">
                            <Td className="text-xs">{readinessMatchLabel(m)}</Td>
                            <Td><StatusBadge status={baseMatch?.status ?? "n/a"} /></Td>
                            <Td><StatusBadge status={m.status} /></Td>
                            <Td><StatusBadge status={liveMatch?.status ?? "n/a"} /></Td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </Table>
                </div>
              )}

              {((compare.recovery_plans as Rec[]) ?? []).length > 0 && (
                <div className="mt-4">
                  <p className="mb-2 text-xs font-semibold uppercase text-slate-500">Recovery consequences</p>
                  <ul className="space-y-1 text-xs text-slate-600">
                    {((compare.recovery_plans as Rec[]) ?? []).map((p) => (
                      <li key={String(p.id)} className="flex flex-wrap items-center gap-2 rounded bg-slate-50 px-2 py-1">
                        <span className="font-medium">plan {String(p.id)}</span>
                        <StatusBadge status={String(p.status)} />
                        <span>{((p.executed as string[]) ?? []).length} action(s) executed in simulation</span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              <p className="mt-3 text-[11px] text-slate-400">{String(compare.note ?? "")}</p>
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
