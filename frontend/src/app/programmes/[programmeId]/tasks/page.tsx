"use client";

import { v1, type AgentStatus, type Task } from "@/lib/api";
import {
  Card, EmptyState, ErrorState, Input, PageHeader, Select, Skeleton, StatusBadge, fmtDate,
} from "@/components/ui";
import { Tabs } from "@/components/records";
import { DependencyGraph } from "@/components/dep-graph";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";

const STATUSES = ["", "pending", "running", "waiting", "needs_approval", "blocked", "failed", "done", "cancelled", "retry_wait"];

export default function TasksPage() {
  const { programmeId: pid } = useParams<{ programmeId: string }>();
  const [status, setStatus] = useState("");
  const [agent, setAgent] = useState("");
  const [search, setSearch] = useState("");
  const [view, setView] = useState<"list" | "graph">("list");

  const agents = useQuery({ queryKey: ["agents", pid], queryFn: () => v1.agents(pid) });
  const tasks = useQuery({
    queryKey: ["tasks", pid, status, agent],
    queryFn: () => v1.tasks(pid, { status: status || undefined, agent: agent || undefined }),
    refetchInterval: 8_000,
  });

  if (tasks.isLoading) return <Skeleton className="h-96" />;
  if (tasks.isError) return <ErrorState error={tasks.error} />;

  const rows = (tasks.data ?? []).filter(
    (t) => !search || (t.objective ?? "").toLowerCase().includes(search.toLowerCase()) || t.id.includes(search),
  );
  const agentNames = (agents.data ?? []).map((a: AgentStatus) => a.name);
  const graphTasks = (tasks.data ?? []).filter(
    (t) => !status || t.status === status,
  );

  const depBlocked = (tasks.data ?? []).filter((t) => t.dep_blocked || (t.blockers ?? []).length > 0).length;
  const withDeps = (tasks.data ?? []).filter((t) => (t.depends_on ?? []).length + (t.soft_depends_on ?? []).length > 0).length;

  return (
    <div>
      <PageHeader title="Tasks & Dependencies" description="Every unit of agent work, its status and what it waits on." />
      <p className="mb-4 text-xs text-slate-500">
        {tasks.data?.length ?? 0} tasks · {withDeps} with dependencies · {depBlocked} currently dep-blocked
      </p>
      <Tabs tabs={[{ key: "list", label: "List" }, { key: "graph", label: "Dependency graph" }]} active={view} onChange={(k) => setView(k as "list" | "graph")} />
      {view === "list" && (<>
      <div className="mb-4 flex flex-wrap gap-2">
        <Input className="w-64" placeholder="Search objective or id…" value={search} onChange={(e) => setSearch(e.target.value)} />
        <Select value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status">
          {STATUSES.map((s) => <option key={s} value={s}>{s || "All statuses"}</option>)}
        </Select>
        <Select value={agent} onChange={(e) => setAgent(e.target.value)} aria-label="Agent">
          <option value="">All agents</option>
          {agentNames.map((a) => <option key={a} value={a}>{a}</option>)}
        </Select>
      </div>

      <Card>
        {!rows.length ? (
          <EmptyState title="No tasks" hint="Tasks are created by the Programme Director when a programme starts." />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="border-b border-slate-200 bg-slate-50/60">
                <tr>
                  <th className="px-4 py-2.5 text-left text-xs font-semibold uppercase text-slate-500">Task</th>
                  <th className="px-4 py-2.5 text-left text-xs font-semibold uppercase text-slate-500">Agent</th>
                  <th className="px-4 py-2.5 text-left text-xs font-semibold uppercase text-slate-500">Status</th>
                  <th className="px-4 py-2.5 text-left text-xs font-semibold uppercase text-slate-500">Deps</th>
                  <th className="px-4 py-2.5 text-left text-xs font-semibold uppercase text-slate-500">Attempts</th>
                  <th className="px-4 py-2.5 text-left text-xs font-semibold uppercase text-slate-500">Created</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((t: Task) => (
                  <tr key={t.id} className="border-b border-slate-100 last:border-0 hover:bg-slate-50">
                    <td className="max-w-md px-4 py-2.5">
                      <Link href={`/programmes/${pid}/tasks/${t.id}`} className="font-mono text-xs text-brand-600 hover:underline">{t.id}</Link>
                      <p className="mt-0.5 line-clamp-2 text-xs text-slate-600">{t.objective}</p>
                      {t.blockers && t.blockers.length > 0 && (
                        <p className="mt-1 text-xs text-amber-600">Blocked by {t.blockers.length} dependenc{t.blockers.length === 1 ? "y" : "ies"}</p>
                      )}
                    </td>
                    <td className="px-4 py-2.5 capitalize text-slate-700">{t.agent}</td>
                    <td className="px-4 py-2.5"><StatusBadge status={t.status} /></td>
                    <td className="px-4 py-2.5 text-xs text-slate-500">
                      {(t.depends_on ?? []).length + (t.soft_depends_on ?? []).length || "—"}
                    </td>
                    <td className="px-4 py-2.5 text-slate-500">{t.attempts ?? 0}</td>
                    <td className="px-4 py-2.5 text-xs text-slate-500">{fmtDate(t.created)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      </>)}
      {view === "graph" && <DependencyGraph tasks={graphTasks} programmeId={pid} />}
    </div>
  );
}
