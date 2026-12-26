"use client";

import { v1, type ActivityItem } from "@/lib/api";
import { Card, EmptyState, ErrorState, Input, PageHeader, Select, Skeleton } from "@/components/ui";
import ActivityTimeline from "@/components/ai-workspace/ActivityTimeline";
import { useQuery } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";

const OUTCOMES = ["", "approved", "done", "sent", "failed", "rejected", "blocked", "error"];

export default function ActivityPage() {
  const { programmeId: pid } = useParams<{ programmeId: string }>();
  const [kind, setKind] = useState("");
  const [agent, setAgent] = useState("");
  const [outcome, setOutcome] = useState("");
  const [search, setSearch] = useState("");

  const q = useQuery({ queryKey: ["activity", pid], queryFn: () => v1.activity(pid, 500), refetchInterval: 10_000 });

  if (q.isLoading) return <Skeleton className="h-96" />;
  if (q.isError) return <ErrorState error={q.error} />;

  const all = q.data ?? [];
  const agents = [...new Set(all.map((a) => a.agent).filter(Boolean))] as string[];
  const rows = all.filter((a: ActivityItem) => {
    if (kind && a.kind !== kind) return false;
    if (agent && a.agent !== agent) return false;
    if (outcome && a.status !== outcome && a.direction !== outcome) return false;
    if (search && !(a.text ?? "").toLowerCase().includes(search.toLowerCase()) && !(a.tool ?? "").includes(search)) return false;
    return true;
  });

  return (
    <div>
      <PageHeader title="Activity & Audit" description="Interactions, tool calls and human events across the programme." />
      <div className="mb-4 flex flex-wrap gap-2">
        <Input
          className="w-64"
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
        <Select value={outcome} onChange={(e) => setOutcome(e.target.value)} aria-label="Outcome">
          {OUTCOMES.map((o) => <option key={o} value={o}>{o || "All outcomes"}</option>)}
        </Select>
      </div>

      <Card>
        <div className="p-5">
          {!rows.length ? (
            <EmptyState title="No activity" />
          ) : (
            <ActivityTimeline items={rows} />
          )}
        </div>
      </Card>
    </div>
  );
}
