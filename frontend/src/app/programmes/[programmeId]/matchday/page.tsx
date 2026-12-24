"use client";

import { v1, type MatchReadiness, type ReadinessCheck, type TournamentReadiness } from "@/lib/api";
import {
  Badge, Button, Card, CardContent, EmptyState, ErrorState, PageHeader,
  Skeleton, StatusBadge, Table, THead, Td, Th,
} from "@/components/ui";
import { useQuery } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { Fragment, useState } from "react";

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

function CheckRow({ c }: { c: ReadinessCheck }) {
  return (
    <li className="flex items-start gap-3 rounded-md border border-slate-100 px-3 py-2 text-sm">
      <span className={`mt-1 h-2 w-2 shrink-0 rounded-full ${c.status === "pass" ? "bg-emerald-500" : c.mandatory ? "bg-red-500" : "bg-amber-500"}`} />
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium text-slate-800">{c.requirement}</span>
          {c.mandatory && <Badge className="bg-red-50 text-red-700 ring-red-600/20">mandatory</Badge>}
          <StatusBadge status={c.evidence_freshness ?? "missing"} />
        </div>
        <p className="mt-0.5 text-xs text-slate-500">
          {c.status === "pass" ? c.reason : `${c.reason} — ${c.recommended_action}`}
        </p>
        <p className="mt-0.5 text-[11px] text-slate-400">
          owner: {c.responsible_agent} · evidence: {c.required_evidence || "none"}
          {c.evidence_at ? ` · ${String(c.evidence_at).slice(0, 10)}` : ""}
        </p>
      </div>
    </li>
  );
}

function MatchDetail({ pid, matchId }: { pid: string; matchId: string }) {
  const q = useQuery({
    queryKey: ["matchday-match", pid, matchId],
    queryFn: () => v1.matchdayMatch(pid, matchId),
  });
  if (q.isLoading) return <Skeleton className="h-24" />;
  if (q.isError) return <ErrorState error={q.error} />;
  const r = q.data as MatchReadiness;
  const fails = r.checks.filter((c) => c.status === "fail");
  const passes = r.checks.filter((c) => c.status === "pass");
  return (
    <div className="space-y-3">
      {fails.length > 0 && (
        <div>
          <p className="mb-1 text-xs font-semibold uppercase tracking-wide text-red-600">Blockers ({fails.length})</p>
          <ul className="space-y-1.5">{fails.map((c) => <CheckRow key={c.key} c={c} />)}</ul>
        </div>
      )}
      <div>
        <p className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-400">Verified ({passes.length})</p>
        <ul className="grid gap-1.5 sm:grid-cols-2">{passes.map((c) => <CheckRow key={c.key} c={c} />)}</ul>
      </div>
    </div>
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

      <Card>
        <CardContent className="p-0">
          <Table>
            <THead><tr>
              <Th>Match</Th><Th>Date</Th><Th>Stage</Th><Th>Teams</Th><Th>Status</Th><Th>Blockers</Th><Th />
            </tr></THead>
            <tbody>
              {d.matches.map((m) => (
                <Fragment key={m.match_id}>
                  <tr className="border-b border-slate-100">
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
                      <Button size="sm" variant="ghost" onClick={() => setOpenMatch(openMatch === m.match_id ? null : m.match_id)}>
                        {openMatch === m.match_id ? "Hide" : "Inspect"}
                      </Button>
                    </Td>
                  </tr>
                  {openMatch === m.match_id && (
                    <tr className="bg-slate-50/60">
                      <td colSpan={7} className="px-4 py-3"><MatchDetail pid={pid} matchId={m.match_id} /></td>
                    </tr>
                  )}
                </Fragment>
              ))}
            </tbody>
          </Table>
        </CardContent>
      </Card>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card><CardContent className="p-4">
          <p className="mb-2 text-sm font-semibold text-slate-800">Staffing coverage</p>
          <p className="text-xs text-slate-500">{staffing.covered_matches ?? 0}/{staffing.total_matches ?? 0} matches fully staffed</p>
          {(staffing.gaps ?? []).length > 0 && (
            <ul className="mt-2 space-y-1 text-xs text-red-600">
              {(staffing.gaps ?? []).slice(0, 6).map((g, i) => <li key={i}>{String(g.reason)}</li>)}
            </ul>
          )}
        </CardContent></Card>

        <Card><CardContent className="p-4">
          <p className="mb-2 text-sm font-semibold text-slate-800">Medical coverage</p>
          {(medical.gaps ?? []).length === 0
            ? <p className="text-xs text-emerald-600">All match dates covered</p>
            : <ul className="space-y-1 text-xs text-red-600">
                {(medical.gaps ?? []).map((g, i) => <li key={i}>{String(g.date)}: {String(g.reason)}</li>)}
              </ul>}
        </CardContent></Card>

        <Card><CardContent className="p-4">
          <p className="mb-2 text-sm font-semibold text-slate-800">Venue confirmation</p>
          <p className="text-xs text-slate-500">Confirmed: {(venue.confirmed_dates ?? []).join(", ") || "none"}</p>
          <p className="text-xs text-slate-500">Match dates: {(venue.match_dates ?? []).join(", ") || "none"}</p>
        </CardContent></Card>

        <Card><CardContent className="p-4">
          <p className="mb-2 text-sm font-semibold text-slate-800">Weather & safeguarding</p>
          {(weatherSec.alerts ?? []).length > 0 && (
            <ul className="mb-2 space-y-1 text-xs text-amber-700">
              {(weatherSec.alerts ?? []).map((a, i) => <li key={i}>{String(a.date)}: {String(a.reason)}</li>)}
            </ul>
          )}
          <p className="text-xs text-slate-500">
            Participants: {safeguarding.total_participants ?? 0} total, {(safeguarding.uncleared_participants ?? []).length} uncleared
          </p>
          {(incidents.open_critical ?? []).length > 0 && (
            <p className="mt-1 text-xs font-medium text-red-600">{(incidents.open_critical ?? []).length} open critical incident(s)</p>
          )}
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
        </CardContent></Card>
      </div>
    </div>
  );
}

type Rec = Record<string, unknown>;
