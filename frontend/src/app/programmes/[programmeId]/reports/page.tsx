"use client";

import { v1, type Rec } from "@/lib/api";
import { RecordTable, Tabs } from "@/components/records";
import { Card, CardContent, ErrorState, PageHeader, Skeleton, fmtDate, fmtMoney } from "@/components/ui";
import { useQuery } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";

function isNumeric(v: unknown): v is number {
  return typeof v === "number" && Number.isFinite(v);
}

function formatMetricValue(label: string, v: unknown): string {
  if (isNumeric(v)) {
    if (/cost|amount|budget|revenue|value|inr|price|spent|pledge/i.test(label)) {
      return fmtMoney(v);
    }
    return v.toLocaleString();
  }
  if (typeof v === "boolean") return v ? "yes" : "no";
  if (v == null) return "—";
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
}

function MetricCard({ label, value }: { label: string; value: unknown }) {
  return (
    <Card>
      <CardContent className="p-4">
        <p className="text-xs font-medium uppercase tracking-wide text-slate-400">
          {label.replace(/_/g, " ")}
        </p>
        <p className="mt-1 text-2xl font-semibold text-slate-900">
          {formatMetricValue(label, value)}
        </p>
      </CardContent>
    </Card>
  );
}

function MetricsView({ metrics }: { metrics: Record<string, unknown> }) {
  const entries = Object.entries(metrics);
  if (!entries.length) {
    return <p className="text-sm text-slate-500">No metrics calculated yet.</p>;
  }

  const scalars = entries.filter(([, v]) => !isPlainObject(v));
  const nested = entries.filter(([, v]) => isPlainObject(v));

  return (
    <div className="space-y-5">
      {scalars.length > 0 && (
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {scalars.map(([k, v]) => (
            <MetricCard key={k} label={k} value={v} />
          ))}
        </div>
      )}

      {nested.map(([k, v]) => (
        <Card key={k}>
          <CardContent className="p-4">
            <p className="mb-2 text-sm font-semibold capitalize text-slate-800">
              {k.replace(/_/g, " ")}
            </p>
            <dl className="grid gap-x-6 gap-y-1.5 sm:grid-cols-2 lg:grid-cols-3">
              {Object.entries(v as Record<string, unknown>).map(([sk, sv]) => (
                <div key={sk} className="flex items-baseline justify-between gap-2 text-sm">
                  <dt className="truncate text-slate-500">{sk.replace(/_/g, " ")}</dt>
                  <dd className="font-medium text-slate-800">{formatMetricValue(sk, sv)}</dd>
                </div>
              ))}
            </dl>
          </CardContent>
        </Card>
      ))}

      <details className="rounded-lg border border-slate-200 p-3">
        <summary className="cursor-pointer text-sm font-medium text-slate-600">
          Raw metrics JSON
        </summary>
        <pre className="mt-3 max-h-96 overflow-auto rounded-md bg-slate-50 p-3 text-xs text-slate-700">
          {JSON.stringify(metrics, null, 2)}
        </pre>
      </details>
    </div>
  );
}

function isPlainObject(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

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
      <PageHeader title="Community Impact" description="Calculated outcomes from verified programme records." />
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
          {reports.map((r: Rec, i: number) => (
            <Card key={String(r.id ?? i)}>
              <CardContent className="p-4">
                <p className="text-sm font-medium text-slate-900">{String(r.title ?? r.id)}</p>
                <p className="mt-1 whitespace-pre-wrap text-xs text-slate-600">{String(r.text ?? r.content ?? "")}</p>
                <p className="mt-2 text-xs text-slate-400">
                  {fmtDate(r.created as string)}
                  {r.evidence_id ? ` · evidence ${String(r.evidence_id)}` : ""}
                </p>
              </CardContent>
            </Card>
          ))}
          {!reports.length && <RecordTable rows={[]} emptyTitle="No reports yet" emptyHint="The Impact agent generates reports from verified outcomes." />}
        </div>
      )}
      {tab === "metrics" && (
        <Card>
          <CardContent className="p-5">
            <MetricsView metrics={metrics} />
          </CardContent>
        </Card>
      )}
    </div>
  );
}
