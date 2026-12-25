"use client";

import { v1 } from "@/lib/api";
import {
  Button, Card, EmptyState, ErrorState, PageHeader,
  Skeleton,
} from "@/components/ui";
import { useQuery } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";

const STATUS_CLS: Record<string, string> = {
  verified: "bg-emerald-50 text-emerald-700 ring-emerald-600/20",
  provisional: "bg-amber-50 text-amber-700 ring-amber-600/20",
  simulated: "bg-violet-50 text-violet-700 ring-violet-600/20",
  missing: "bg-red-50 text-red-700 ring-red-600/20",
};

function EvidenceBadge({ status }: { status: string }) {
  return (
    <span className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-semibold uppercase ring-1 ring-inset ${STATUS_CLS[status] ?? "bg-slate-100 text-slate-600"}`}>
      {status}
    </span>
  );
}

export default function EvidencePage() {
  const { programmeId: pid } = useParams<{ programmeId: string }>();
  const [open, setOpen] = useState<string | null>(null);
  const q = useQuery({ queryKey: ["evidence-pack", pid], queryFn: () => v1.evidencePack(pid) });

  if (q.isLoading) return <Skeleton className="h-96" />;
  if (q.isError) return <ErrorState error={q.error} />;
  const pack = q.data!;
  const sections = (pack.sections ?? {}) as Record<string, { title?: string; items?: Rec[]; counts?: Record<string, number>; missing?: string[] }>;

  const download = () => {
    const blob = new Blob([JSON.stringify(pack, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `sportlaunch-evidence-pack-${pid}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const downloadReport = async () => {
    const res = await fetch(`/api/v1/programmes/${pid}/evidence-pack?download=report`);
    if (!res.ok) return;
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `sportlaunch-event-report-${pid}.md`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="space-y-5">
      <PageHeader
        title="Event Evidence Pack"
        description={`Generated ${String(pack.generated_at ?? "").slice(0, 19).replace("T", " ")}. Every item is labelled verified, provisional, simulated or missing.`}
        actions={(
          <div className="flex gap-2">
            <Button variant="secondary" onClick={downloadReport}>Download report</Button>
            <Button variant="secondary" onClick={download}>Download JSON</Button>
          </div>
        )}
      />

      <div className="flex flex-wrap gap-2">
        {Object.entries(pack.legend as Record<string, string>).map(([k, v]) => (
          <span key={k} className="inline-flex items-center gap-1.5 rounded-full bg-slate-100 px-3 py-1 text-xs text-slate-600">
            <EvidenceBadge status={k} /> {v}
          </span>
        ))}
      </div>

      {Object.entries(sections).map(([key, sec]) => {
        const items = sec.items ?? [];
        const isOpen = open === key;
        return (
          <Card key={key}>
            <button
              className="flex w-full items-center justify-between px-4 py-3 text-left"
              onClick={() => setOpen(isOpen ? null : key)}
              aria-expanded={isOpen}
            >
              <span className="text-sm font-semibold text-slate-800">{sec.title ?? key}</span>
              <span className="flex items-center gap-2 text-xs text-slate-400">
                {sec.counts && Object.entries(sec.counts).filter(([, n]) => n > 0).map(([s, n]) => (
                  <span key={s} className="flex items-center gap-1"><EvidenceBadge status={s} />{n}</span>
                ))}
                {isOpen ? "▾" : "▸"}
              </span>
            </button>
            {isOpen && (
              <div className="border-t border-slate-100 px-4 py-3">
                {items.length === 0 && <EmptyState title="No evidence" />}
                <ul className="space-y-1.5">
                  {items.slice(0, 100).map((it, i) => (
                    <li key={String(it.id ?? i)} className="flex items-start gap-2 rounded-md border border-slate-100 px-3 py-2 text-sm">
                      <EvidenceBadge status={String(it.status)} />
                      <div className="min-w-0 flex-1">
                        <p className="font-medium text-slate-800">{String(it.label)}</p>
                        <p className="text-[11px] text-slate-400">
                          {String(it.kind)}{it.at ? ` · ${String(it.at).slice(0, 10)}` : ""}
                        </p>
                      </div>
                    </li>
                  ))}
                </ul>
                {items.length > 100 && <p className="mt-2 text-xs text-slate-400">+{items.length - 100} more items in the JSON export.</p>}
              </div>
            )}
          </Card>
        );
      })}
    </div>
  );
}

type Rec = Record<string, unknown>;
