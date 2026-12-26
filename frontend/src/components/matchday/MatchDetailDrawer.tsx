"use client";

import { useEffect } from "react";

import { X } from "lucide-react";

import { v1, type MatchReadiness, type ReadinessCheck } from "@/lib/api";
import {
  Badge,
  ErrorState,
  Skeleton,
  StatusBadge,
} from "@/components/ui";
import { useQuery } from "@tanstack/react-query";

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

export default function MatchDetailDrawer({
  pid,
  matchId,
  onClose,
}: {
  pid: string;
  matchId: string | null;
  onClose: () => void;
}) {
  const q = useQuery({
    queryKey: ["matchday-match", pid, matchId],
    queryFn: () => v1.matchdayMatch(pid, matchId!),
    enabled: matchId != null,
  });

  useEffect(() => {
    if (matchId == null) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [matchId, onClose]);

  if (matchId == null) return null;

  const r = q.data as MatchReadiness | undefined;
  const fails = r?.checks.filter((c) => c.status === "fail") ?? [];
  const passes = r?.checks.filter((c) => c.status === "pass") ?? [];

  return (
    <div className="fixed inset-0 z-50">
      <button
        type="button"
        aria-label="Close match details"
        className="absolute inset-0 bg-slate-950/40"
        onClick={onClose}
      />
      <aside className="absolute inset-y-0 right-0 flex w-full max-w-md flex-col bg-white shadow-2xl">
        <div className="flex items-start justify-between border-b border-slate-200 px-5 py-4">
          <div className="min-w-0">
            <p className="text-xs font-semibold uppercase tracking-wide text-slate-400">
              Match readiness
            </p>
            <h2 className="mt-0.5 truncate font-mono text-sm font-semibold text-slate-900">
              {matchId}
            </h2>
            {r && (
              <p className="mt-0.5 text-xs text-slate-500">
                {r.team_a} v {r.team_b}
                {r.date ? ` · ${r.date}` : ""}
                {r.stage ? ` · ${r.stage}` : ""}
              </p>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="rounded-md p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
          >
            <X size={18} />
          </button>
        </div>

        <div className="flex-1 space-y-4 overflow-y-auto p-5">
          {q.isLoading && <Skeleton className="h-48" />}
          {q.isError && <ErrorState error={q.error} />}
          {r && (
            <>
              {fails.length > 0 && (
                <div>
                  <p className="mb-1 text-xs font-semibold uppercase tracking-wide text-red-600">
                    Blockers ({fails.length})
                  </p>
                  <ul className="space-y-1.5">
                    {fails.map((c) => <CheckRow key={c.key} c={c} />)}
                  </ul>
                </div>
              )}
              <div>
                <p className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-400">
                  Verified ({passes.length})
                </p>
                {passes.length ? (
                  <ul className="space-y-1.5">
                    {passes.map((c) => <CheckRow key={c.key} c={c} />)}
                  </ul>
                ) : (
                  <p className="text-xs text-slate-400">No checks passed yet.</p>
                )}
              </div>
            </>
          )}
        </div>
      </aside>
    </div>
  );
}
