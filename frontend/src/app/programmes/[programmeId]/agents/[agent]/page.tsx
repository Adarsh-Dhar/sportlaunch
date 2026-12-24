"use client";

import { v1, type AgentStatus, type Task } from "@/lib/api";
import {
  Badge, Card, CardContent, CardHeader, CardTitle, EmptyState, ErrorState,
  PageHeader, Skeleton, StatusBadge, } from "@/components/ui";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useParams } from "next/navigation";

export default function AgentDetailPage() {
  const { programmeId: pid, agent: agentName } = useParams<{ programmeId: string; agent: string }>();
  const agents = useQuery({ queryKey: ["agents", pid], queryFn: () => v1.agents(pid), refetchInterval: 8_000 });
  const tasks = useQuery({
    queryKey: ["tasks", pid, "agent", agentName],
    queryFn: () => v1.tasks(pid, { agent: agentName }),
    refetchInterval: 8_000,
  });

  if (agents.isLoading || tasks.isLoading) return <Skeleton className="h-64" />;
  if (agents.isError) return <ErrorState error={agents.error} />;
  if (tasks.isError) return <ErrorState error={tasks.error} />;

  const agent = (agents.data ?? []).find((a: AgentStatus) => a.name === agentName);
  const list = tasks.data ?? [];

  return (
    <div>
      <PageHeader
        title={agent ? `${agent.role} (${agent.name})` : agentName}
        description={agent?.current_objective ?? undefined}
        actions={agent && <StatusBadge status={agent.status} />}
      />

      {agent && (
        <div className="mb-5 grid gap-3 sm:grid-cols-4">
          {[
            ["Tasks", agent.task_count],
            ["Running", agent.running_tasks],
            ["Pending approvals", agent.pending_approvals],
            ["Open questions", agent.open_questions],
          ].map(([k, v]) => (
            <Card key={k as string}><CardContent className="p-3 text-center">
              <p className="text-xl font-semibold">{v}</p>
              <p className="text-xs text-slate-500">{k}</p>
            </CardContent></Card>
          ))}
        </div>
      )}

      <Card>
        <CardHeader><CardTitle>Tasks</CardTitle></CardHeader>
        <CardContent className="p-0">
          {!list.length ? (
            <EmptyState title="No tasks for this agent" hint="The Programme Director creates tasks during planning." />
          ) : (
            <table className="w-full text-sm">
              <thead className="border-b border-slate-200 bg-slate-50/60">
                <tr>
                  <th className="px-4 py-2 text-left text-xs font-semibold uppercase text-slate-500">Task</th>
                  <th className="px-4 py-2 text-left text-xs font-semibold uppercase text-slate-500">Status</th>
                  <th className="px-4 py-2 text-left text-xs font-semibold uppercase text-slate-500">Attempts</th>
                  <th className="px-4 py-2 text-left text-xs font-semibold uppercase text-slate-500">Summary</th>
                </tr>
              </thead>
              <tbody>
                {list.map((t: Task) => (
                  <tr key={t.id} className="border-b border-slate-100 last:border-0 hover:bg-slate-50">
                    <td className="px-4 py-2">
                      <Link href={`/programmes/${pid}/tasks/${t.id}`} className="font-mono text-xs text-brand-600 hover:underline">
                        {t.id}
                      </Link>
                      <p className="mt-0.5 max-w-md text-xs text-slate-500">{t.objective}</p>
                    </td>
                    <td className="px-4 py-2"><StatusBadge status={t.status} /></td>
                    <td className="px-4 py-2 text-slate-500">{t.attempts ?? 0}</td>
                    <td className="max-w-sm px-4 py-2 text-xs text-slate-500">{t.summary || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </CardContent>
      </Card>

      {agent?.last_error && (
        <Card className="mt-4 border-red-200">
          <CardContent className="p-4 text-sm text-red-700">
            <Badge className="mb-2 bg-red-100 text-red-700">Last error</Badge>
            <p className="whitespace-pre-wrap">{agent.last_error}</p>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
