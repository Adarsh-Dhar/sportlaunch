"use client";

import { v1, type AgentStatus } from "@/lib/api";
import {
  Card, CardContent, EmptyState, ErrorState, PageHeader, Skeleton, StatusBadge, fmtDate,
} from "@/components/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useParams } from "next/navigation";

const STATUS_ORDER = ["running", "waiting", "blocked", "failed", "pending", "done", "idle"];

export default function AgentsPage() {
  const { programmeId: pid } = useParams<{ programmeId: string }>();
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["agents", pid], queryFn: () => v1.agents(pid), refetchInterval: 8_000 });
  const control = useMutation({
    mutationFn: ({ name, paused }: { name: string; paused: boolean }) =>
      v1.agentControl(pid, name, paused, paused ? "Paused from Agents page" : "Resumed from Agents page"),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["agents", pid] }),
  });

  if (q.isLoading) return <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">{Array.from({ length: 6 }).map((_, i) => <Skeleton key={i} className="h-36" />)}</div>;
  if (q.isError) return <ErrorState error={q.error} />;

  const agents = [...(q.data ?? [])].sort(
    (a, b) => STATUS_ORDER.indexOf(a.status) - STATUS_ORDER.indexOf(b.status),
  );

  return (
    <div>
      <PageHeader title="AI Agents" description="The Programme Director and eleven specialists working this programme." />
      {!agents.length ? (
        <Card><EmptyState title="No agents" hint="Agents appear once a programme has been created." /></Card>
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {agents.map((a: AgentStatus) => (
            <Link key={a.name} href={`/programmes/${pid}/agents/${a.name}`}>
              <Card className="h-full transition-shadow hover:shadow-md">
                <CardContent className="p-4">
                  <div className="mb-2 flex items-start justify-between gap-2">
                    <div>
                      <p className="text-sm font-semibold capitalize text-slate-900">{a.name}</p>
                      <p className="text-xs text-slate-500">{a.role}</p>
                    </div>
                    <div className="flex items-center gap-2">
                      {a.paused && <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-amber-800">paused</span>}
                      <StatusBadge status={a.paused ? "paused" : a.status} />
                    </div>
                  </div>
                  <dl className="space-y-1 text-xs text-slate-600">
                    <div className="flex justify-between"><dt>Tasks</dt><dd>{a.task_count} ({a.running_tasks} running)</dd></div>
                    <div className="flex justify-between"><dt>Pending approvals</dt><dd>{a.pending_approvals}</dd></div>
                    <div className="flex justify-between"><dt>Open questions</dt><dd>{a.open_questions}</dd></div>
                    <div className="flex justify-between"><dt>Last activity</dt><dd>{fmtDate(a.last_activity)}</dd></div>
                  </dl>
                  {a.current_objective && (
                    <p className="mt-2 line-clamp-2 text-xs text-slate-500">{a.current_objective}</p>
                  )}
                  {a.last_error && <p className="mt-1 line-clamp-2 text-xs text-red-600">{a.last_error}</p>}
                  <button
                    className="mt-3 text-xs font-medium text-slate-500 underline-offset-2 hover:text-slate-800 hover:underline"
                    onClick={(e) => {
                      e.preventDefault();
                      e.stopPropagation();
                      control.mutate({ name: a.name, paused: !a.paused });
                    }}
                  >
                    {control.isPending ? "Working…" : a.paused ? "Resume agent" : "Pause agent"}
                  </button>
                  {control.isError && <p className="mt-1 text-xs text-red-600">{(control.error as Error).message}</p>}
                </CardContent>
              </Card>
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}
