"use client";

import { v1, type RunLogEntry } from "@/lib/api";
import { Card, EmptyState, ErrorState, PageHeader, Select, Skeleton } from "@/components/ui";
import { useQuery } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";

const LEVEL_STYLE: Record<string, string> = {
  error: "text-red-400",
  warn: "text-amber-400",
  info: "text-sky-300",
  debug: "text-slate-500",
};

const LEVEL_BADGE: Record<string, string> = {
  error: "bg-red-500/15 text-red-400",
  warn: "bg-amber-500/15 text-amber-400",
  info: "bg-sky-500/15 text-sky-300",
  debug: "bg-slate-500/15 text-slate-400",
};

const DETAIL_KEYS = new Set(["id", "created", "level", "agent", "message", "programme_id"]);

function timeOf(iso?: string | null) {
  if (!iso) return "--:--:--";
  const d = new Date(iso);
  return isNaN(d.getTime()) ? iso : d.toLocaleTimeString();
}

export default function LogsPage() {
  const { programmeId: pid } = useParams<{ programmeId: string }>();
  const [level, setLevel] = useState("");
  const [agent, setAgent] = useState("");
  const [search, setSearch] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const [follow, setFollow] = useState(true);
  const scrollRef = useRef<HTMLDivElement>(null);
  const stickRef = useRef(true);

  const q = useQuery({
    queryKey: ["run-logs", pid],
    queryFn: () => v1.logs(pid, 500),
    refetchInterval: 3_000,
  });

  // API returns newest-first; the console shows oldest->newest like a tail.
  const rows = useMemo(() => [...(q.data ?? [])].reverse(), [q.data]);

  const agents = useMemo(
    () => [...new Set(rows.map((r) => r.agent).filter(Boolean))] as string[],
    [rows],
  );

  const filtered = useMemo(() => rows.filter((r) => {
    if (level && (r.level ?? "info") !== level) return false;
    if (agent && r.agent !== agent) return false;
    if (search) {
      const hay = `${r.message ?? ""} ${r.agent ?? ""} ${r.task ?? ""}`.toLowerCase();
      if (!hay.includes(search.toLowerCase())) return false;
    }
    return true;
  }), [rows, level, agent, search]);

  useEffect(() => {
    const el = scrollRef.current;
    if (el && follow && stickRef.current) el.scrollTop = el.scrollHeight;
  }, [filtered.length, follow]);

  function onScroll() {
    const el = scrollRef.current;
    if (!el) return;
    stickRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
    setFollow(stickRef.current);
  }

  if (q.isLoading) return <Skeleton className="h-96" />;
  if (q.isError) return <ErrorState error={q.error} />;

  return (
    <div>
      <PageHeader
        title="Live Logs"
        description="Engine and scheduler events for this programme, refreshed every 3 seconds. Click a line for details."
      />
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <input
          className="w-64 rounded-md border border-slate-300 px-3 py-2 text-sm focus:border-brand-500 focus:outline-none"
          placeholder="Filter logs…"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <Select value={level} onChange={(e) => setLevel(e.target.value)} aria-label="Level">
          <option value="">All levels</option>
          <option value="debug">Debug</option>
          <option value="info">Info</option>
          <option value="warn">Warn</option>
          <option value="error">Error</option>
        </Select>
        <Select value={agent} onChange={(e) => setAgent(e.target.value)} aria-label="Agent">
          <option value="">All agents</option>
          {agents.map((a) => <option key={a} value={a}>{a}</option>)}
        </Select>
        <button
          type="button"
          onClick={() => { setFollow(true); stickRef.current = true; }}
          className={`rounded-md border px-2.5 py-1.5 text-xs ${follow ? "border-brand-500 bg-brand-50 text-brand-700" : "border-slate-300 text-slate-500"}`}
        >
          {follow ? "● Following" : "○ Paused"}
        </button>
        <span className="ml-auto text-xs text-slate-400">{filtered.length} lines</span>
      </div>

      <Card className="overflow-hidden">
        <div
          ref={scrollRef}
          onScroll={onScroll}
          className="h-[65vh] overflow-y-auto bg-slate-900 p-3 font-mono text-[13px] leading-5"
        >
          {!filtered.length ? (
            <EmptyState title="No log entries yet" />
          ) : (
            filtered.map((r) => {
              const lvl = r.level ?? "info";
              const details = Object.entries(r).filter(([k]) => !DETAIL_KEYS.has(k));
              const isOpen = open === r.id;
              return (
                <div key={r.id} className="border-b border-slate-800/60 last:border-0">
                  <button
                    type="button"
                    onClick={() => setOpen(isOpen ? null : r.id)}
                    className="flex w-full items-baseline gap-2 px-1 py-1 text-left hover:bg-slate-800/50"
                  >
                    <span className="shrink-0 text-slate-500">{timeOf(r.created)}</span>
                    <span className={`w-11 shrink-0 text-[10px] font-semibold uppercase ${LEVEL_STYLE[lvl] ?? LEVEL_STYLE.info}`}>
                      {lvl}
                    </span>
                    {r.agent && (
                      <span className="w-32 shrink-0 truncate text-fuchsia-300/80">[{r.agent}]</span>
                    )}
                    <span className={`min-w-0 flex-1 whitespace-pre-wrap break-words ${LEVEL_STYLE[lvl] ?? "text-slate-200"}`}>
                      {r.message ?? ""}
                    </span>
                    <span className="shrink-0 text-slate-600">{isOpen ? "▾" : "▸"}</span>
                  </button>
                  {isOpen && (
                    <div className="mx-1 mb-2 rounded border border-slate-700/60 bg-slate-950/60 p-3 text-xs">
                      <dl className="grid gap-x-6 gap-y-1 sm:grid-cols-2">
                        {(["task", "status", "error", "attempt", "count"] as const)
                          .filter((k) => r[k] != null && r[k] !== "")
                          .map((k) => (
                            <div key={k} className="flex gap-2">
                              <dt className="w-16 shrink-0 text-slate-500">{k}</dt>
                              <dd className="break-all text-slate-300">{String(r[k])}</dd>
                            </div>
                          ))}
                      </dl>
                      {details.length > 0 && (
                        <pre className="mt-2 overflow-x-auto rounded bg-slate-900 p-2 text-[11px] text-slate-400">
                          {JSON.stringify(Object.fromEntries(details), null, 2)}
                        </pre>
                      )}
                    </div>
                  )}
                </div>
              );
            })
          )}
        </div>
      </Card>
    </div>
  );
}
