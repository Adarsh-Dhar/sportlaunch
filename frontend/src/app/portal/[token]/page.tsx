"use client";

import { api } from "@/lib/api";
import { Card, CardContent, EmptyState, ErrorState, Skeleton, StatusBadge } from "@/components/ui";
import { useQuery } from "@tanstack/react-query";
import { useParams } from "next/navigation";

interface PublicMatch {
  id: string;
  stage?: string;
  date?: string;
  slot?: number;
  status?: string;
  team_a?: string;
  team_b?: string;
  score_a?: number | null;
  score_b?: number | null;
  score_verified?: boolean;
}

interface PublicTournament {
  name: string;
  sport?: string;
  start_date?: string;
  end_date?: string;
  status?: string;
  venues?: { name: string; city?: string; dates?: string[] }[];
  fixtures: PublicMatch[];
  groups?: { name: string; teams: string[] }[];
  standings?: { team: string; played: number; won: number; drawn: number; lost: number; points: number; for: number; against: number }[];
}

export default function PublicTournamentPage() {
  const { token } = useParams<{ token: string }>();
  const q = useQuery({
    queryKey: ["public-tournament", token],
    queryFn: () => api.get<PublicTournament>(`/api/v1/public/tournaments/${token}`),
    retry: false,
  });

  if (q.isLoading) return <div className="mx-auto max-w-4xl p-6"><Skeleton className="h-96" /></div>;
  if (q.isError) {
    return (
      <div className="mx-auto max-w-4xl p-6">
        <Card><CardContent className="p-8">
          <ErrorState error={q.error} />
          <p className="mt-3 text-sm text-slate-500">This link may be invalid or the tournament portal may have been revoked.</p>
        </CardContent></Card>
      </div>
    );
  }
  const t = q.data!;

  return (
    <div className="mx-auto max-w-4xl space-y-6 p-6">
      <header className="border-b border-slate-200 pb-4">
        <p className="text-xs font-semibold uppercase tracking-widest text-brand-600">SportLaunch Tournament</p>
        <h1 className="mt-1 text-2xl font-semibold text-slate-900">{t.name}</h1>
        <p className="mt-1 text-sm text-slate-500">
          {[t.sport, t.start_date && `from ${t.start_date}`, t.end_date && `to ${t.end_date}`].filter(Boolean).join(" · ")}
        </p>
      </header>

      {(t.venues ?? []).length > 0 && (
        <Card><CardContent className="p-4">
          <p className="mb-2 text-sm font-semibold text-slate-800">Venues</p>
          <ul className="space-y-1 text-sm text-slate-600">
            {(t.venues ?? []).map((v) => (
              <li key={v.name}>{v.name}{v.city ? ` — ${v.city}` : ""}{v.dates?.length ? ` (${v.dates.join(", ")})` : ""}</li>
            ))}
          </ul>
        </CardContent></Card>
      )}

      {(t.groups ?? []).length > 0 && (
        <Card><CardContent className="p-4">
          <p className="mb-2 text-sm font-semibold text-slate-800">Groups</p>
          <div className="grid gap-3 sm:grid-cols-2">
            {(t.groups ?? []).map((g) => (
              <div key={g.name}>
                <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">{g.name}</p>
                <ul className="mt-1 space-y-0.5 text-sm text-slate-600">
                  {g.teams.map((team) => <li key={team}>{team}</li>)}
                </ul>
              </div>
            ))}
          </div>
        </CardContent></Card>
      )}

      <Card><CardContent className="p-0">
        <div className="border-b border-slate-100 px-4 py-3">
          <p className="text-sm font-semibold text-slate-800">Fixtures</p>
        </div>
        {!t.fixtures.length && <EmptyState title="No fixtures yet" />}
        <ul className="divide-y divide-slate-100">
          {t.fixtures.map((m) => (
            <li key={m.id} className="flex flex-wrap items-center gap-3 px-4 py-2.5 text-sm">
              <span className="w-24 text-xs text-slate-400">{m.date ?? "—"}</span>
              <span className="w-28 text-xs text-slate-500">{m.stage ?? ""}</span>
              <span className="flex-1 font-medium text-slate-800">
                {m.team_a} <span className="text-slate-400">v</span> {m.team_b}
              </span>
              {m.score_verified ? (
                <span className="font-semibold text-slate-900">{m.score_a} – {m.score_b}</span>
              ) : m.status === "completed" ? (
                <span className="text-xs text-slate-400">result pending verification</span>
              ) : (
                <StatusBadge status={m.status ?? "scheduled"} />
              )}
            </li>
          ))}
        </ul>
      </CardContent></Card>

      {(t.standings ?? []).length > 0 && (
        <Card><CardContent className="p-0">
          <div className="border-b border-slate-100 px-4 py-3">
            <p className="text-sm font-semibold text-slate-800">Standings</p>
          </div>
          <table className="w-full text-sm">
            <thead className="border-b border-slate-200 bg-slate-50/60">
              <tr>
                {["Team", "P", "W", "D", "L", "Pts", "+/-"].map((h) => (
                  <th key={h} className="px-3 py-2 text-left text-xs font-semibold uppercase text-slate-500">{h}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {t.standings!.map((r) => (
                <tr key={r.team} className="border-b border-slate-100">
                  <td className="px-3 py-2 font-medium text-slate-800">{r.team}</td>
                  <td className="px-3 py-2">{r.played}</td>
                  <td className="px-3 py-2">{r.won}</td>
                  <td className="px-3 py-2">{r.drawn}</td>
                  <td className="px-3 py-2">{r.lost}</td>
                  <td className="px-3 py-2 font-semibold">{r.points}</td>
                  <td className="px-3 py-2">{r.for - r.against}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </CardContent></Card>
      )}

      <p className="text-center text-xs text-slate-400">
        Powered by SportLaunch · scores shown only after official verification
      </p>
    </div>
  );
}
