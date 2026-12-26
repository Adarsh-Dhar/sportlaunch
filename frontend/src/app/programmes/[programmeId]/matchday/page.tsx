"use client";

import { v1, type TournamentReadiness } from "@/lib/api";
import {
  Card, CardContent, EmptyState, ErrorState, PageHeader,
  Skeleton, Table, THead, Td, Th,
} from "@/components/ui";
import MatchDetailDrawer from "@/components/matchday/MatchDetailDrawer";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useMemo, useState } from "react";

const STATUS_STYLE: Record<string, string> = {
  GO: "bg-emerald-50 text-emerald-700 ring-emerald-600/20",
  AT_RISK: "bg-amber-50 text-amber-700 ring-amber-600/20",
  NO_GO: "bg-red-50 text-red-700 ring-red-600/20",
};

function ReadinessPill({ status }: { status: string }) {
  return (
    <span className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-bold ring-1 ring-inset ${STATUS_STYLE[status] ?? "bg-slate-100 text-slate-600 ring-slate-500/20"}`}>
      {status.replace(/_/g, " ")}
    </span>
  );
}

const AGENT_ROUTE: Record<string, string> = {
  community: "community",
  venue: "venues",
  sponsorship: "sponsorship",
  tournament: "tournament",
  workforce: "workforce",
  safeguarding: "participants",
  procurement: "procurement",
  finance: "finance",
  operations: "operations",
  impact: "reports",
  safety: "safety",
};

function blockerHref(pid: string, agent: string): string {
  return `/programmes/${pid}/${AGENT_ROUTE[agent] ?? "matchday"}`;
}

type BlockerGroup = {
  key: string;
  requirement: string;
  recommended_action?: string;
  responsible_agent: string;
  mandatory: boolean;
  matches: number;
  firstMatch: string;
};

function CriticalBlockers({
  pid,
  matches,
  onInspect,
}: {
  pid: string;
  matches: TournamentReadiness["matches"];
  onInspect: (matchId: string) => void;
}) {
  const groups = useMemo(() => {
    const map = new Map<string, BlockerGroup>();
    for (const m of matches) {
      for (const b of m.blockers ?? []) {
        const key = `${b.requirement}|${b.recommended_action ?? ""}`;
        const existing = map.get(key);
        if (existing) {
          existing.matches += 1;
        } else {
          map.set(key, {
            key,
            requirement: b.requirement,
            recommended_action: b.recommended_action,
            responsible_agent: b.responsible_agent,
            mandatory: b.mandatory,
            matches: 1,
            firstMatch: m.match_id,
          });
        }
      }
    }
    return [...map.values()].sort(
      (a, b) => Number(b.mandatory) - Number(a.mandatory) || b.matches - a.matches
    );
  }, [matches]);

  if (!groups.length) {
    return (
      <Card className="border-emerald-200">
        <CardContent className="p-4 text-sm text-emerald-700">
          No readiness blockers — every scheduled match passes its mandatory checks.
        </CardContent>
      </Card>
    );
  }

  return (
    <Card>
      <CardContent className="p-0">
        <div className="border-b border-slate-100 px-5 py-3">
          <p className="text-sm font-semibold text-slate-800">
            Critical blockers requiring attention
          </p>
          <p className="text-xs text-slate-500">
            {groups.length} unique blocker{groups.length === 1 ? "" : "s"} across {matches.length} match{matches.length === 1 ? "" : "es"}
          </p>
        </div>
        <ul className="divide-y divide-slate-100">
          {groups.slice(0, 12).map((g) => (
            <li key={g.key} className="flex flex-col gap-2 px-5 py-3 sm:flex-row sm:items-center sm:justify-between">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-sm font-medium text-slate-800">{g.requirement}</span>
                  {g.mandatory && (
                    <span className="rounded bg-red-50 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-red-700 ring-1 ring-inset ring-red-600/20">
                      mandatory
                    </span>
                  )}
                  <span className="text-xs text-slate-400">
                    {g.matches} match{g.matches === 1 ? "" : "es"} · owner: {g.responsible_agent}
                  </span>
                </div>
                {g.recommended_action && (
                  <p className="mt-0.5 text-xs text-slate-500">{g.recommended_action}</p>
                )}
              </div>
              <div className="flex shrink-0 items-center gap-2">
                <Link
                  href={blockerHref(pid, g.responsible_agent)}
                  className="text-xs font-medium text-brand-600 hover:underline"
                >
                  Open {g.responsible_agent} →
                </Link>
                <button
                  type="button"
                  onClick={() => onInspect(g.firstMatch)}
                  className="text-xs font-medium text-slate-500 hover:text-slate-800 hover:underline"
                >
                  Inspect match
                </button>
              </div>
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}

export default function MatchdayPage() {
  const { programmeId: pid } = useParams<{ programmeId: string }>();
  const [openMatch, setOpenMatch] = useState<string | null>(null);
  const q = useQuery({
    queryKey: ["matchday", pid],
    queryFn: () => v1.matchdayTournament(pid),
    refetchInterval: 15_000,
  });

  if (q.isLoading) return <Skeleton className="h-96" />;
  if (q.isError) return <ErrorState error={q.error} />;
  const d = q.data as TournamentReadiness;
  const s = d.sections ?? {};
  const staffing = (s.staffing ?? {}) as { gaps?: Rec[]; covered_matches?: number; total_matches?: number };
  const medical = (s.medical ?? {}) as { gaps?: Rec[] };
  const weatherSec = (s.weather ?? {}) as { alerts?: Rec[] };
  const safeguarding = (s.safeguarding ?? {}) as { uncleared_participants?: string[]; total_participants?: number };
  const approvals = (s.approvals ?? {}) as { pending?: Rec[] };
  const incidents = (s.incidents ?? {}) as { open_critical?: Rec[] };
  const equipment = (s.equipment ?? {}) as { orders?: Rec[] };
  const venue = (s.venue ?? {}) as { confirmed_dates?: string[]; match_dates?: string[] };

  return (
    <div className="space-y-5">
      <PageHeader
        title="Matchday Control Tower"
        description={`${d.tournament} — deterministic readiness across ${d.summary.total} match(es). Mandatory safety failures force NO_GO.`}
        actions={<ReadinessPill status={d.status} />}
      />

      {/* 1. Tournament readiness summary */}
      <div className="grid gap-3 sm:grid-cols-4">
        {[
          { label: "GO", value: d.summary.go, cls: "text-emerald-600" },
          { label: "AT RISK", value: d.summary.at_risk, cls: "text-amber-600" },
          { label: "NO GO", value: d.summary.no_go, cls: "text-red-600" },
          { label: "Critical blockers", value: d.summary.critical_blockers, cls: "text-red-700" },
        ].map((x) => (
          <Card key={x.label}><CardContent className="p-4">
            <p className="text-xs uppercase tracking-wide text-slate-400">{x.label}</p>
            <p className={`mt-1 text-2xl font-semibold ${x.cls}`}>{x.value}</p>
          </CardContent></Card>
        ))}
      </div>

      {!d.matches.length && <EmptyState title="No matches scheduled" hint="Generate fixtures from the Tournament page first." />}

      {/* 2. Critical blockers */}
      {d.matches.length > 0 && (
        <CriticalBlockers pid={pid} matches={d.matches} onInspect={setOpenMatch} />
      )}

      {/* 3. Upcoming match table */}
      {d.matches.length > 0 && (
        <Card>
          <CardContent className="p-0">
            <Table>
              <THead><tr>
                <Th>Match</Th><Th>Date</Th><Th>Stage</Th><Th>Teams</Th><Th>Status</Th><Th>Blockers</Th><Th />
              </tr></THead>
              <tbody>
                {d.matches.map((m) => (
                  <tr key={m.match_id} className="border-b border-slate-100">
                    <Td className="font-mono text-xs">{m.match_id}</Td>
                    <Td>{m.date}</Td>
                    <Td>{m.stage}</Td>
                    <Td>{m.team_a} v {m.team_b}</Td>
                    <Td><ReadinessPill status={m.status} /></Td>
                    <Td className="max-w-xs text-xs text-slate-500">
                      {m.blockers.length
                        ? m.blockers.slice(0, 3).map((b) => b.requirement).join("; ") + (m.blockers.length > 3 ? "…" : "")
                        : "—"}
                    </Td>
                    <Td>
                      <button
                        type="button"
                        onClick={() => setOpenMatch(m.match_id)}
                        className="text-xs font-medium text-brand-600 hover:underline"
                      >
                        Inspect
                      </button>
                    </Td>
                  </tr>
                ))}
              </tbody>
            </Table>
          </CardContent>
        </Card>
      )}

      {/* 4 + 5. Staffing, medical, venue, equipment */}
      <div className="grid gap-4 lg:grid-cols-2">
        <Card><CardContent className="p-4">
          <p className="mb-2 text-sm font-semibold text-slate-800">Staffing coverage</p>
          <p className="text-xs text-slate-500">{staffing.covered_matches ?? 0}/{staffing.total_matches ?? 0} matches fully staffed</p>
          {(staffing.gaps ?? []).length > 0 && (
            <ul className="mt-2 space-y-1 text-xs text-red-600">
              {(staffing.gaps ?? []).slice(0, 6).map((g, i) => <li key={i}>{String(g.reason)}</li>)}
            </ul>
          )}
          <Link href={`/programmes/${pid}/workforce`} className="mt-2 inline-block text-xs font-medium text-brand-600 hover:underline">
            Open workforce →
          </Link>
        </CardContent></Card>

        <Card><CardContent className="p-4">
          <p className="mb-2 text-sm font-semibold text-slate-800">Medical coverage</p>
          {(medical.gaps ?? []).length === 0
            ? <p className="text-xs text-emerald-600">All match dates covered</p>
            : <ul className="space-y-1 text-xs text-red-600">
                {(medical.gaps ?? []).map((g, i) => <li key={i}>{String(g.date)}: {String(g.reason)}</li>)}
              </ul>}
          <Link href={`/programmes/${pid}/safety`} className="mt-2 inline-block text-xs font-medium text-brand-600 hover:underline">
            Open safety &amp; medical →
          </Link>
        </CardContent></Card>

        <Card><CardContent className="p-4">
          <p className="mb-2 text-sm font-semibold text-slate-800">Venue confirmation</p>
          <p className="text-xs text-slate-500">Confirmed: {(venue.confirmed_dates ?? []).join(", ") || "none"}</p>
          <p className="text-xs text-slate-500">Match dates: {(venue.match_dates ?? []).join(", ") || "none"}</p>
          <Link href={`/programmes/${pid}/venues`} className="mt-2 inline-block text-xs font-medium text-brand-600 hover:underline">
            Open venues →
          </Link>
        </CardContent></Card>

        <Card><CardContent className="p-4">
          <p className="mb-2 text-sm font-semibold text-slate-800">Equipment & approvals</p>
          <p className="text-xs text-slate-500">{(equipment.orders ?? []).length} procurement order(s) on file</p>
          {(approvals.pending ?? []).length > 0 && (
            <ul className="mt-2 space-y-1 text-xs text-amber-700">
              {(approvals.pending ?? []).slice(0, 6).map((a) => (
                <li key={String(a.id)}>{String(a.tool)} (tier {String(a.tier)}) — {String(a.agent)}</li>
              ))}
            </ul>
          )}
          <Link href={`/programmes/${pid}/approvals`} className="mt-2 inline-block text-xs font-medium text-brand-600 hover:underline">
            Open approvals →
          </Link>
        </CardContent></Card>

        {(weatherSec.alerts ?? []).length > 0 && (
          <Card><CardContent className="p-4">
            <p className="mb-2 text-sm font-semibold text-slate-800">Weather alerts</p>
            <ul className="space-y-1 text-xs text-amber-700">
              {(weatherSec.alerts ?? []).map((a, i) => <li key={i}>{String(a.date)}: {String(a.reason)}</li>)}
            </ul>
          </CardContent></Card>
        )}

        <Card><CardContent className="p-4">
          <p className="mb-2 text-sm font-semibold text-slate-800">Safeguarding & incidents</p>
          <p className="text-xs text-slate-500">
            Participants: {safeguarding.total_participants ?? 0} total, {(safeguarding.uncleared_participants ?? []).length} uncleared
          </p>
          {(incidents.open_critical ?? []).length > 0 && (
            <p className="mt-1 text-xs font-medium text-red-600">{(incidents.open_critical ?? []).length} open critical incident(s)</p>
          )}
          <Link href={`/programmes/${pid}/participants`} className="mt-2 inline-block text-xs font-medium text-brand-600 hover:underline">
            Open participants →
          </Link>
        </CardContent></Card>
      </div>

      {/* Match detail drawer */}
      <MatchDetailDrawer
        pid={pid}
        matchId={openMatch}
        onClose={() => setOpenMatch(null)}
      />
    </div>
  );
}

type Rec = Record<string, unknown>;
