"use client";

import { v1 } from "@/lib/api";
import { RecordTable, Tabs } from "@/components/records";
import { Card, CardContent, ErrorState, PageHeader, Skeleton, fmtDate } from "@/components/ui";
import { useQuery } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";

export default function ReportsPage() {
  const { programmeId: pid } = useParams<{ programmeId: string }>();
  const [tab, setTab] = useState("reports");
  const q = useQuery({ queryKey: ["impact", pid], queryFn: () => v1.impact(pid), refetchInterval: 30_000 });

  if (q.isLoading) return <Skeleton className="h-72" />;
  if (q.isError) return <ErrorState error={q.error} />;
  const d = q.data!;
  const metrics = (d.metrics ?? {}) as Record<string, unknown>;
  const reports = [...d.reports, ...d.impact_reports];

  return (
    <div>
      <PageHeader title="Reports & Impact" description="Calculated outcomes from verified programme records." />
      <Tabs
        active={tab}
        onChange={setTab}
        tabs={[
          { key: "reports", label: "Reports", count: reports.length },
          { key: "metrics", label: "Impact metrics" },
        ]}
      />
      {tab === "reports" && (
        <div className="space-y-3">
          {reports.map((r, i) => (
            <Card key={String(r.id ?? i)}>
              <CardContent className="p-4">
                <p className="text-sm font-medium text-slate-900">{String(r.title ?? r.id)}</p>
                <p className="mt-1 whitespace-pre-wrap text-xs text-slate-600">{String(r.text ?? r.content ?? "")}</p>
                <p className="mt-2 text-xs text-slate-400">{fmtDate(r.created as string)}</p>
              </CardContent>
            </Card>
          ))}
          {!reports.length && <RecordTable rows={[]} emptyTitle="No reports yet" emptyHint="The Impact agent generates reports from verified outcomes." />}
        </div>
      )}
      {tab === "metrics" && (
        <Card>
          <CardContent className="p-4">
            {Object.keys(metrics).length ? (
              <pre className="overflow-auto rounded-md bg-slate-50 p-3 text-xs text-slate-700">{JSON.stringify(metrics, null, 2)}</pre>
            ) : (
              <p className="text-sm text-slate-500">No metrics calculated yet.</p>
            )}
          </CardContent>
        </Card>
      )}
    </div>
  );
}
