"use client";

import type { ActivityItem } from "@/lib/api";
import { Badge, fmtDate } from "@/components/ui";

const KIND_DOT: Record<string, string> = {
  interaction: "bg-blue-500",
  audit: "bg-slate-400",
  event: "bg-violet-500",
};

const OUTCOME_STYLE: Record<string, string> = {
  approved: "bg-emerald-50 text-emerald-700",
  done: "bg-emerald-50 text-emerald-700",
  sent: "bg-emerald-50 text-emerald-700",
  failed: "bg-red-50 text-red-700",
  rejected: "bg-red-50 text-red-700",
  blocked: "bg-red-50 text-red-700",
  error: "bg-red-50 text-red-700",
};

export default function ActivityTimeline({
  items,
}: {
  items: ActivityItem[];
}) {
  if (!items.length) return null;

  return (
    <ol className="relative ml-2 space-y-0 border-l-2 border-slate-200 pl-5">
      {items.map((a, i) => {
        const outcome = a.status ?? a.direction ?? "";
        return (
          <li key={i} className="relative pb-4 last:pb-0">
            <span
              className={`absolute -left-[27px] top-1.5 h-3 w-3 rounded-full ring-4 ring-white ${
                KIND_DOT[a.kind ?? ""] ?? "bg-slate-300"
              }`}
            />
            <div className="flex flex-wrap items-baseline gap-x-2">
              <p className="text-sm text-slate-800">
                {a.text || a.tool || a.source || "—"}
              </p>
              {outcome && (
                <Badge className={OUTCOME_STYLE[outcome] ?? ""}>
                  {outcome}
                </Badge>
              )}
            </div>
            <p className="mt-0.5 flex flex-wrap gap-x-2 text-xs text-slate-400">
              <span>{fmtDate(a.at)}</span>
              {a.agent && <span className="capitalize">· {a.agent}</span>}
              {a.kind && <span>· {a.kind}</span>}
              {a.task && (
                <span className="font-mono">· {a.task}</span>
              )}
            </p>
          </li>
        );
      })}
    </ol>
  );
}
