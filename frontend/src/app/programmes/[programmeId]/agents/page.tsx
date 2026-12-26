"use client";

import { v1, type AgentStatus } from "@/lib/api";
import {
  Card, CardContent, EmptyState, ErrorState, PageHeader, Skeleton, StatusBadge, fmtDate,
} from "@/components/ui";
import AgentOverview from "@/components/ai-workspace/AgentOverview";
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
      <AgentOverview agents={agents} />
      {!agents.length ? (
        <Card><EmptyState title="No agents" hint="Agents appear once a programme has been created." /></Card>
      ) : (
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {agents.map((a: AgentStatus) => (
            <Link key={a.name} href={`/programmes/${pid}/agents/${a.name}`}>
              <Card className="h-full transition-shadow hover:shadow-md">
                <CardContent className="p-4">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <p className="truncate text-sm font-semibold capitalize text-slate-900">{a.name}</p>
                      <p className="truncate text-xs text-slate-500">{a.role}</p>
                    </div>
                    <div className="flex shrink-0 items-center gap-1.5">
                      {a.paused && <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-amber-800">paused</span>}
                      <StatusBadge status={a.paused ? "paused" : a.status} />
                    </div>
                  </div>

                  {(a.current_task || a.current_objective) && (
                    <p className="mt-2 line-clamp-2 text-xs text-slate-600">
                      <span className="font-medium text-slate-500">Now: </span>
                      {a.current_objective || a.current_task}
                    </p>
                  )}

                  <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-xs text-slate-500">
                    <span>{a.task_count} task{a.task_count === 1 ? "" : "s"} · {a.running_tasks} running</span>
                    {a.pending_approvals > 0 && <span className="text-amber-600">{a.pending_approvals} approval{a.pending_approvals === 1 ? "" : "s"}</span>}
                    {a.open_questions > 0 && <span className="text-amber-600">{a.open_questions} question{a.open_questions === 1 ? "" : "s"}</span>}
                  </div>

                  <div className="mt-2 flex items-center justify-between gap-2">
                    <span className="text-[11px] text-slate-400">last activity {fmtDate(a.last_activity)}</span>
                    <button
                      className="text-xs font-medium text-slate-500 underline-offset-2 hover:text-slate-800 hover:underline"
                      onClick={(e) => {
                        e.preventDefault();
                        e.stopPropagation();
                        control.mutate({ name: a.name, paused: !a.paused });
                      }}
                    >
                      {control.isPending ? "Working…" : a.paused ? "Resume agent" : "Pause agent"}
                    </button>
                  </div>
                  {a.last_error && <p className="mt-1 line-clamp-2 text-xs text-red-600">{a.last_error}</p>}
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
