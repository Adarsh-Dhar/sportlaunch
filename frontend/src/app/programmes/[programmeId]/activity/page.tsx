"use client";

import { v1, type ActivityItem } from "@/lib/api";
import { Badge, Card, EmptyState, ErrorState, PageHeader, Select, Skeleton, fmtDate } from "@/components/ui";
import { useQuery } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";

const KIND_STYLE: Record<string, string> = {
  interaction: "bg-blue-50 text-blue-700",
  audit: "bg-slate-100 text-slate-600",
  event: "bg-violet-50 text-violet-700",
};

export default function ActivityPage() {
  const { programmeId: pid } = useParams<{ programmeId: string }>();
  const [kind, setKind] = useState("");
  const [agent, setAgent] = useState("");
  const [search, setSearch] = useState("");

  const q = useQuery({ queryKey: ["activity", pid], queryFn: () => v1.activity(pid, 500), refetchInterval: 10_000 });

  if (q.isLoading) return <Skeleton className="h-96" />;
  if (q.isError) return <ErrorState error={q.error} />;

  const agents = [...new Set((q.data ?? []).map((a) => a.agent).filter(Boolean))] as string[];
  const rows = (q.data ?? []).filter((a: ActivityItem) => {
    if (kind && a.kind !== kind) return false;
    if (agent && a.agent !== agent) return false;
    if (search && !(a.text ?? "").toLowerCase().includes(search.toLowerCase()) && !(a.tool ?? "").includes(search)) return false;
    return true;
  });

  return (
    <div>
      <PageHeader title="Activity & Audit" description="Interactions, tool calls and human events across the programme." />
      <div className="mb-4 flex flex-wrap gap-2">
        <input
          className="w-64 rounded-md border border-slate-300 px-3 py-2 text-sm focus:border-brand-500 focus:outline-none"
          placeholder="Search…"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <Select value={kind} onChange={(e) => setKind(e.target.value)} aria-label="Kind">
          <option value="">All kinds</option>
          <option value="interaction">Interactions</option>
          <option value="audit">Tool audit</option>
          <option value="event">Events</option>
        </Select>
        <Select value={agent} onChange={(e) => setAgent(e.target.value)} aria-label="Agent">
          <option value="">All agents</option>
          {agents.map((a) => <option key={a} value={a}>{a}</option>)}
        </Select>
      </div>

      <Card>
        {!rows.length ? (
          <EmptyState title="No activity" />
        ) : (
          <ul className="divide-y divide-slate-100">
            {rows.map((a, i) => (
              <li key={i} className="flex items-start gap-3 px-4 py-2.5">
                <Badge className={KIND_STYLE[a.kind] ?? ""}>{a.kind}</Badge>
                <div className="min-w-0 flex-1">
                  <p className="text-sm text-slate-800">{a.text || a.tool || a.source || "—"}</p>
                  <p className="mt-0.5 flex flex-wrap gap-x-2 text-xs text-slate-400">
                    <span>{fmtDate(a.at)}</span>
                    {a.agent && <span>· {a.agent}</span>}
                    {a.direction && <span>· {a.direction}</span>}
                    {a.status && <span>· {a.status}</span>}
                    {a.task && <span className="font-mono">· {a.task}</span>}
                  </p>
                </div>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}
