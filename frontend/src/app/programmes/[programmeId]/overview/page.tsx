"use client";

import { v1, type Overview } from "@/lib/api";
import {
  Badge, Card, CardContent, CardHeader, CardTitle, EmptyState, ErrorState,
  PageHeader, Skeleton, StatusBadge, fmtDate, fmtMoney,
} from "@/components/ui";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useParams } from "next/navigation";
import NextActionPanel from "@/components/programme/NextActionPanel";
import ProgrammeProgress from "@/components/programme/ProgrammeProgress";

function Metric({ label, value, sub }: { label: string; value: React.ReactNode; sub?: string }) {
  return (
    <Card>
      <CardContent className="p-4">
        <p className="text-xs font-medium uppercase tracking-wide text-slate-400">{label}</p>
        <p className="mt-1 text-2xl font-semibold text-slate-900">{value}</p>
        {sub && <p className="mt-0.5 text-xs text-slate-500">{sub}</p>}
      </CardContent>
    </Card>
  );
}

export default function OverviewPage() {
  const { programmeId: pid } = useParams<{ programmeId: string }>();
  const q = useQuery({ queryKey: ["overview", pid], queryFn: () => v1.overview(pid), refetchInterval: 10_000 });

  if (q.isLoading) {
    return (
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {Array.from({ length: 8 }).map((_, i) => <Skeleton key={i} className="h-24" />)}
      </div>
    );
  }
  if (q.isError) return <ErrorState error={q.error} />;
  const o: Overview = q.data!;
  const p = o.programme;
  const tasks = o.tasks ?? {};
  const budget = o.budget ?? {};
  const safetyChecks = Object.entries(o.safety?.checks ?? {});

  return (
    <div>
      <PageHeader
        title={p.goal || p.id}
        description={
          <span className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-xs">{p.id}</span>
            {p.mode && <StatusBadge status={p.mode} />}
            {o.running && <StatusBadge status="running" />}
          </span>
        }
      />

      <div className="mb-6">
        <ProgrammeProgress pid={pid} overview={o} />
      </div>

      <div className="mb-6">
        <NextActionPanel pid={pid} overview={o} />
      </div>

      <div className="mb-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Metric label="Tasks done" value={`${tasks.done ?? 0}/${Object.values(tasks).reduce((a, b) => a + b, 0)}`}
          sub={`${tasks.running ?? 0} running · ${tasks.blocked ?? 0} blocked · ${tasks.waiting ?? 0} waiting`} />
        <Metric label="Pending approvals" value={o.pending_approvals} sub={`${o.pending_questions} open questions`} />
        <Metric label="Budget" value={fmtMoney(budget.budget ?? null)}
          sub={budget.remaining != null ? `${fmtMoney(budget.remaining)} remaining · ${fmtMoney(budget.committed)} committed` : undefined} />
        <Metric label="Teams / matches" value={`${o.teams} / ${o.matches}`} />
        <Metric label="AI agents" value={Object.keys(o.agents ?? {}).length}
          sub={`${Object.values(o.agents ?? {}).reduce((a, b) => a + b, 0)} tasks assigned`} />
        <Metric label="Safety readiness"
          value={o.safety?.readiness?.startsWith("ready") ? "Ready" : "Blocked"}
          sub={o.safety?.readiness ?? "no tournament"} />
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader className="flex items-center justify-between">
            <CardTitle>Agent activity</CardTitle>
            <Link href={`/programmes/${pid}/agents`} className="text-xs text-brand-600 hover:underline">View all</Link>
          </CardHeader>
          <CardContent className="p-0">
            <table className="w-full text-sm">
              <tbody>
                {Object.entries(o.agents ?? {}).map(([agent, count]) => (
                  <tr key={agent} className="border-b border-slate-100 last:border-0">
                    <td className="px-4 py-2 capitalize text-slate-700">{agent}</td>
                    <td className="px-4 py-2 text-right text-slate-500">{count} task{count === 1 ? "" : "s"}</td>
                  </tr>
                ))}
                {!Object.keys(o.agents ?? {}).length && (
                  <tr><td className="px-4 py-6"><EmptyState title="No agent tasks yet" hint="Start or resume the programme to create tasks." /></td></tr>
                )}
              </tbody>
            </table>
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="flex items-center justify-between">
            <CardTitle>Safety checklist</CardTitle>
            <Link href={`/programmes/${pid}/activity`} className="text-xs text-brand-600 hover:underline">Activity</Link>
          </CardHeader>
          <CardContent>
            {safetyChecks.length ? (
              <ul className="space-y-1.5">
                {safetyChecks.map(([check, status]) => (
                  <li key={check} className="flex items-center justify-between text-sm">
                    <span className="capitalize text-slate-700">{check.replace(/_/g, " ")}</span>
                    <StatusBadge status={status} />
                  </li>
                ))}
              </ul>
            ) : (
              <EmptyState title="No safety checks" hint="Safety checks appear once a tournament exists." />
            )}
          </CardContent>
        </Card>
      </div>

      <Card className="mt-4">
        <CardHeader>
          <CardTitle>Recent activity</CardTitle>
        </CardHeader>
        <CardContent className="p-0">
          <ActivityList items={o.recent_activity?.slice(0, 15) ?? []} />
        </CardContent>
      </Card>
    </div>
  );
}

export function ActivityList({ items }: { items: Overview["recent_activity"] }) {
  if (!items.length) return <EmptyState title="No activity yet" />;
  return (
    <ul className="divide-y divide-slate-100">
      {items.map((a, i) => (
        <li key={i} className="flex items-start gap-3 px-4 py-2.5 text-sm">
          <Badge className="mt-0.5 shrink-0">{a.kind}</Badge>
          <div className="min-w-0 flex-1">
            <p className="truncate text-slate-700">{a.text || a.tool || a.source || "—"}</p>
            <p className="text-xs text-slate-400">
              {fmtDate(a.at)}
              {a.agent ? ` · ${a.agent}` : ""}
              {a.status ? ` · ${a.status}` : ""}
            </p>
          </div>
        </li>
      ))}
    </ul>
  );
}
