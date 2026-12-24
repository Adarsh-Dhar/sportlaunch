"use client";

import { cn } from "@/lib/utils";
import { Card, EmptyState, StatusBadge, fmtDate } from "@/components/ui";
import type { Rec } from "@/lib/api";

const SKIP_KEYS = new Set([
  "id", "created", "programme_id", "data", "legacy_id", "legacy_source",
  "programme", "tournament_id", "task", "attempt_id", "fencing_token",
]);

const NICE_KEYS = [
  "name", "title", "label", "email", "status", "stage", "role", "category",
  "city", "date", "time", "amount", "quantity", "subject", "sender",
  "recipient", "direction", "tool", "decision", "check", "kind", "type",
  "team", "match", "venue", "contact", "organisation", "supplier", "items",
  "score_a", "score_b", "result", "reason", "note", "text", "summary",
];

function cellValue(v: unknown): string {
  if (v == null) return "—";
  if (typeof v === "boolean") return v ? "yes" : "no";
  if (typeof v === "number") return Number.isInteger(v) ? String(v) : v.toFixed(2);
  if (typeof v === "string") return v.length > 120 ? v.slice(0, 117) + "…" : v;
  if (Array.isArray(v)) return v.slice(0, 4).map((x) => cellValue(x)).join(", ") + (v.length > 4 ? ` +${v.length - 4}` : "");
  return JSON.stringify(v).slice(0, 120);
}

export function RecordTable({
  rows,
  columns,
  emptyTitle = "No records",
  emptyHint,
  onRowClick,
  className,
}: {
  rows: Rec[];
  columns?: string[];
  emptyTitle?: string;
  emptyHint?: string;
  onRowClick?: (row: Rec) => void;
  className?: string;
}) {
  if (!rows.length) {
    return <Card><EmptyState title={emptyTitle} hint={emptyHint} /></Card>;
  }
  const allKeys = [...new Set(rows.flatMap((r) => Object.keys(r)))].filter((k) => !SKIP_KEYS.has(k));
  // Curated ordering first, then any remaining keys.
  const ordered = columns
    ? columns
    : [...NICE_KEYS.filter((k) => allKeys.includes(k)), ...allKeys.filter((k) => !NICE_KEYS.includes(k))].slice(0, 8);

  return (
    <Card className={className}>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="border-b border-slate-200 bg-slate-50/60">
            <tr>
              {ordered.map((c) => (
                <th key={c} className="px-3 py-2.5 text-left text-xs font-semibold uppercase tracking-wide text-slate-500">
                  {c.replace(/_/g, " ")}
                </th>
              ))}
              <th className="px-3 py-2.5 text-left text-xs font-semibold uppercase tracking-wide text-slate-500">created</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <tr
                key={r.id ?? i}
                onClick={onRowClick ? () => onRowClick(r) : undefined}
                className={cn("border-b border-slate-100 last:border-0", onRowClick && "cursor-pointer hover:bg-slate-50")}
              >
                {ordered.map((c) => {
                  const v = r[c];
                  return (
                    <td key={c} className="max-w-56 px-3 py-2.5 align-top text-slate-700">
                      {c === "status" || c === "stage" || c === "decision" ? (
                        <StatusBadge status={String(v ?? "")} />
                      ) : c === "created" ? (
                        fmtDate(String(v))
                      ) : (
                        <span className="line-clamp-2">{cellValue(v)}</span>
                      )}
                    </td>
                  );
                })}
                <td className="px-3 py-2.5 text-xs text-slate-400">{fmtDate(r.created)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

export function Tabs({
  tabs,
  active,
  onChange,
}: {
  tabs: { key: string; label: string; count?: number }[];
  active: string;
  onChange: (k: string) => void;
}) {
  return (
    <div className="mb-4 flex flex-wrap gap-1 border-b border-slate-200">
      {tabs.map((t) => (
        <button
          key={t.key}
          onClick={() => onChange(t.key)}
          className={`px-3 py-2 text-sm font-medium ${
            active === t.key ? "border-b-2 border-brand-600 text-brand-700" : "text-slate-500 hover:text-slate-800"
          }`}
        >
          {t.label}
          {t.count != null && <span className="ml-1.5 rounded-full bg-slate-100 px-1.5 text-xs text-slate-600">{t.count}</span>}
        </button>
      ))}
    </div>
  );
}

export function DetailDrawer({ row, onClose }: { row: Rec | null; onClose: () => void }) {
  if (!row) return null;
  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-slate-900/30" onClick={onClose}>
      <div
        className="h-full w-full max-w-lg overflow-y-auto bg-white p-5 shadow-xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mb-3 flex items-center justify-between">
          <h3 className="font-mono text-sm text-slate-500">{row.id}</h3>
          <button onClick={onClose} className="text-slate-400 hover:text-slate-700">✕</button>
        </div>
        <dl className="space-y-2">
          {Object.entries(row).map(([k, v]) => (
            <div key={k} className="border-b border-slate-100 pb-2">
              <dt className="text-xs font-semibold uppercase text-slate-400">{k.replace(/_/g, " ")}</dt>
              <dd className="mt-0.5 whitespace-pre-wrap break-words text-sm text-slate-700">
                {typeof v === "object" && v !== null ? JSON.stringify(v, null, 2) : cellValue(v)}
              </dd>
            </div>
          ))}
        </dl>
      </div>
    </div>
  );
}
