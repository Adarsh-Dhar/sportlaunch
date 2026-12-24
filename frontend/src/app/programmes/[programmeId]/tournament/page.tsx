"use client";

import { v1 } from "@/lib/api";
import { RecordTable, Tabs } from "@/components/records";
import { Card, CardContent, EmptyState, ErrorState, PageHeader, Skeleton } from "@/components/ui";
import { useQuery } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";

export default function TournamentPage() {
  const { programmeId: pid } = useParams<{ programmeId: string }>();
  const [tab, setTab] = useState("overview");
  const q = useQuery({ queryKey: ["tournament", pid], queryFn: () => v1.tournament(pid), refetchInterval: 15_000 });

  if (q.isLoading) return <Skeleton className="h-72" />;
  if (q.isError) return <ErrorState error={q.error} />;
  const d = q.data!;
  const standings = (d.standings ?? []) as Record<string, unknown>[];

  return (
    <div>
      <PageHeader
        title="Tournament"
        description={d.tournament ? String(d.tournament.name ?? d.tournament.id) : d.tournament_ref ?? "No tournament yet"}
      />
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
                <EmptyState title="No fixtures yet" hint="The Tournament Director creates teams and the fixture schedule." />
              ) : (
                <p className="text-sm text-slate-600">{d.matches.length} matches across {new Set(d.matches.map((m) => m.date)).size} match days.</p>
              )}
            </CardContent>
          </Card>
        </div>
      )}
      {tab === "teams" && <RecordTable rows={d.teams} columns={["name", "organisation", "contact", "status", "tournament"]} emptyTitle="No teams" />}
      {tab === "fixtures" && <RecordTable rows={d.matches} columns={["date", "time", "home", "away", "venue", "status", "score_a", "score_b"]} emptyTitle="No fixtures" />}
      {tab === "standings" && (
        standings.length ? (
          <RecordTable rows={standings as never[]} columns={["team", "played", "won", "drawn", "lost", "gf", "ga", "gd", "points"]} />
        ) : <Card><EmptyState title="No standings" hint="Standings are computed by the backend once results are recorded." /></Card>
      )}
    </div>
  );
}
