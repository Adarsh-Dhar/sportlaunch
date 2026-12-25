"use client";

import { v1, type Rec } from "@/lib/api";
import { RecordTable, Tabs } from "@/components/records";
import { ActionDrawer, type RowAction } from "@/components/actions";
import {
  Button, Card, CardContent, EmptyState, ErrorState, Input, PageHeader, Skeleton,
} from "@/components/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";

export default function TournamentPage() {
  const { programmeId: pid } = useParams<{ programmeId: string }>();
  const [tab, setTab] = useState("overview");
  const [selected, setSelected] = useState<Rec | null>(null);
  const [selKind, setSelKind] = useState<"match" | "team" | null>(null);
  const pick = (kind: "match" | "team") => (r: Rec) => { setSelected(r); setSelKind(kind); };
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["tournament", pid], queryFn: () => v1.tournament(pid), refetchInterval: 15_000 });

  const [teamsForm, setTeamsForm] = useState({ names: "", tournament: "" });
  const createTeams = useMutation({
    mutationFn: () => v1.createTeams(pid, teamsForm.names.split(",").map((s) => s.trim()).filter(Boolean), teamsForm.tournament),
    onSuccess: () => {
      setTeamsForm({ names: "", tournament: "" });
      qc.invalidateQueries({ queryKey: ["tournament", pid] });
    },
  });
  const [fixturesForm, setFixturesForm] = useState({ start_date: "", matches_per_day: "2", tournament: "" });
  const fixtures = useMutation({
    mutationFn: () => v1.generateFixtures(pid, fixturesForm.start_date, Number(fixturesForm.matches_per_day) || 2, fixturesForm.tournament),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["tournament", pid] }),
  });
  const bracket = useMutation({
    mutationFn: () => v1.generateBracket(pid),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["tournament", pid] }),
  });

  if (q.isLoading) return <Skeleton className="h-72" />;
  if (q.isError) return <ErrorState error={q.error} />;
  const d = q.data!;
  const standings = (d.standings ?? []) as Record<string, unknown>[];
  const tref = d.tournament_ref ?? "";

  const matchActions: RowAction[] = [
    {
      key: "score", label: "Record score",
      fields: [
        { name: "score_a", label: "Score A", type: "number" },
        { name: "score_b", label: "Score B", type: "number" },
        { name: "runs_a", label: "Runs A", type: "number" },
        { name: "runs_b", label: "Runs B", type: "number" },
        { name: "source", label: "Source (scoreboard / manual)", type: "select", options: ["manual", "scoreboard"], defaultValue: "manual" },
        { name: "evidence_id", label: "Evidence id (scoreboard photo etc.)" },
      ],
      run: (v, r) => v1.recordMatchScore(pid, String(r.id), {
        score_a: v.score_a ? Number(v.score_a) : null,
        score_b: v.score_b ? Number(v.score_b) : null,
        runs_a: v.runs_a ? Number(v.runs_a) : null,
        runs_b: v.runs_b ? Number(v.runs_b) : null,
        source: v.source || "manual",
        evidence_id: v.evidence_id || "",
      }),
    },
    {
      key: "verify", label: "Verify result",
      fields: [],
      run: (_v, r) => v1.verifyMatchResult(pid, String(r.id)),
      hint: "Human confirmation that the recorded result is official (approval-gated).",
      disabled: (r) => r.verified === true || r.result_verified === true,
    },
    {
      key: "reschedule", label: "Reschedule / postpone / cancel",
      fields: [
        { name: "new_date", label: "New date", type: "date" },
        { name: "slot", label: "Time slot", type: "number", placeholder: "e.g. 1 or 2" },
        { name: "status", label: "Status", type: "select", options: ["scheduled", "in_progress", "postponed", "cancelled"] },
        { name: "reason", label: "Reason", type: "textarea" },
      ],
      run: (v, r) => v1.updateMatch(pid, String(r.id), {
        new_date: v.new_date || undefined,
        slot: v.slot !== "" && v.slot != null ? Number(v.slot) : undefined,
        status: v.status || undefined,
        reason: v.reason || "",
      }),
      hint: "Postponed/cancelled matches drop out of venue, medical, staffing and weather coverage. Completed matches are immutable.",
      disabled: (r) => r.status === "completed" || Boolean(r.result_verified_by),
    },
  ];

  const teamActions: RowAction[] = [
    {
      key: "edit", label: "Edit team",
      fields: [
        { name: "name", label: "Team name", defaultValue: String(selected?.name ?? ""), required: true },
        { name: "organisation", label: "Organisation", defaultValue: String(selected?.organisation ?? "") },
        { name: "contact", label: "Contact id", defaultValue: String(selected?.contact ?? "") },
        { name: "status", label: "Status", type: "select", options: ["active", "withdrawn", "inactive"], defaultValue: String(selected?.status ?? "active") },
      ],
      run: (v, r) => v1.updateTeam(pid, String(r.id), {
        name: v.name || undefined,
        organisation: v.organisation || undefined,
        contact: v.contact || undefined,
        status: v.status || undefined,
      }),
    },
  ];

  return (
    <div>
      <PageHeader
        title="Tournament"
        description={d.tournament ? String(d.tournament.name ?? d.tournament.id) : tref || "No tournament yet"}
        actions={
          <Button size="sm" variant="secondary" onClick={() => bracket.mutate()} disabled={bracket.isPending || !tref}>
            {bracket.isPending ? "Generating…" : "Generate bracket"}
          </Button>
        }
      />
      {bracket.isError && <ErrorState error={bracket.error} className="mb-4" />}
      <Tabs
        active={tab}
        onChange={setTab}
        tabs={[
          { key: "overview", label: "Overview" },
          { key: "teams", label: "Teams", count: d.teams.length },
          { key: "fixtures", label: "Fixtures", count: d.matches.length },
          { key: "standings", label: "Standings", count: standings.length },
        ]}
      />

      {tab === "overview" && (
        <div className="grid gap-4 sm:grid-cols-3">
          {[
            ["Teams", d.teams.length],
            ["Fixtures", d.matches.length],
            ["Standings rows", standings.length],
          ].map(([k, v]) => (
            <Card key={k as string}><CardContent className="p-4 text-center">
              <p className="text-2xl font-semibold">{v}</p>
              <p className="text-xs text-slate-500">{k}</p>
            </CardContent></Card>
          ))}
          <Card className="sm:col-span-3">
            <CardContent className="p-4">
              {!d.matches.length ? (
                <EmptyState title="No fixtures yet" hint="Create teams and generate fixtures below, or let the Tournament Director do it." />
              ) : (
                <p className="text-sm text-slate-600">{d.matches.length} matches across {new Set(d.matches.map((m) => m.date)).size} match days.</p>
              )}
            </CardContent>
          </Card>
        </div>
      )}
      {tab === "teams" && (
        <div className="space-y-4">
          <Card><CardContent className="flex flex-wrap items-end gap-2 p-3">
            <Input className="w-80" placeholder="Team names, comma separated (e.g. Hawks, Cobras)" value={teamsForm.names}
              onChange={(e) => setTeamsForm({ ...teamsForm, names: e.target.value })} />
            <Input className="w-40" placeholder="Tournament (optional)" value={teamsForm.tournament}
              onChange={(e) => setTeamsForm({ ...teamsForm, tournament: e.target.value })} />
            <Button size="sm" disabled={!teamsForm.names.trim() || createTeams.isPending}
              onClick={() => createTeams.mutate()}>Create teams</Button>
            {createTeams.isError && <span className="text-xs text-red-600">{(createTeams.error as Error).message}</span>}
          </CardContent></Card>
          <RecordTable rows={d.teams} columns={["name", "organisation", "contact", "status", "tournament"]}
            onRowClick={pick("team")} emptyTitle="No teams" />
        </div>
      )}
      {tab === "fixtures" && (
        <div className="space-y-4">
          <Card><CardContent className="flex flex-wrap items-end gap-2 p-3">
            <Input className="w-40" type="date" value={fixturesForm.start_date}
              onChange={(e) => setFixturesForm({ ...fixturesForm, start_date: e.target.value })} aria-label="Start date" />
            <Input className="w-32" type="number" min={1} placeholder="Matches/day" value={fixturesForm.matches_per_day}
              onChange={(e) => setFixturesForm({ ...fixturesForm, matches_per_day: e.target.value })} />
            <Input className="w-40" placeholder="Tournament (optional)" value={fixturesForm.tournament}
              onChange={(e) => setFixturesForm({ ...fixturesForm, tournament: e.target.value })} />
            <Button size="sm" disabled={!fixturesForm.start_date || fixtures.isPending}
              onClick={() => fixtures.mutate()}>Generate fixtures</Button>
            {fixtures.isError && <span className="text-xs text-red-600">{(fixtures.error as Error).message}</span>}
          </CardContent></Card>
          <RecordTable rows={d.matches} columns={["date", "time", "home", "away", "venue", "status", "score_a", "score_b"]}
            onRowClick={pick("match")} emptyTitle="No fixtures" />
        </div>
      )}
      {tab === "standings" && (
        standings.length ? (
          <RecordTable rows={standings as never[]} columns={["team", "played", "won", "drawn", "lost", "gf", "ga", "gd", "points"]} />
        ) : <Card><EmptyState title="No standings" hint="Standings are computed by the backend once results are recorded." /></Card>
      )}

      {selected && selKind === "match" && (
        <ActionDrawer
          key={String(selected.id ?? "none")}
          row={selected}
          title={`Match · ${String(selected.team_a ?? "")} vs ${String(selected.team_b ?? "")}`}
          actions={matchActions}
          onClose={() => { setSelected(null); setSelKind(null); }}
          onDone={() => qc.invalidateQueries({ queryKey: ["tournament", pid] })}
        />
      )}
      {selected && selKind === "team" && (
        <ActionDrawer
          key={String(selected.id ?? "none")}
          row={selected}
          title={`Team · ${String(selected.name ?? selected.id)}`}
          actions={teamActions}
          onClose={() => { setSelected(null); setSelKind(null); }}
          onDone={() => qc.invalidateQueries({ queryKey: ["tournament", pid] })}
        />
      )}
    </div>
  );
}
