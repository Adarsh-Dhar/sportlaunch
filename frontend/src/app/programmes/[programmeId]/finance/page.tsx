"use client";

import { v1 } from "@/lib/api";
import { RecordTable, Tabs } from "@/components/records";
import { Card, CardContent, ErrorState, PageHeader, Skeleton, fmtMoney } from "@/components/ui";
import { useQuery } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";

export default function FinancePage() {
  const { programmeId: pid } = useParams<{ programmeId: string }>();
  const [tab, setTab] = useState("budget");
  const q = useQuery({ queryKey: ["finance", pid], queryFn: () => v1.finance(pid), refetchInterval: 20_000 });

  if (q.isLoading) return <Skeleton className="h-72" />;
  if (q.isError) return <ErrorState error={q.error} />;
  const d = q.data!;
  const s = d.summary ?? {};

  const tabs = [
    { key: "budget", label: "Budget", count: d.budget_lines.length },
    { key: "obligations", label: "Obligations", count: d.obligations.length },
    { key: "commitments", label: "Commitments", count: d.commitments.length },
    { key: "invoices", label: "Invoices", count: d.invoices.length },
  ];

  return (
    <div>
      <PageHeader title="Finance & Budget" description="Budget lines, obligations, commitments and invoices — all figures from backend records." />
      <div className="mb-5 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {[
          ["Programme budget", fmtMoney(d.programme_budget ?? null)],
          ["Allocated (lines)", fmtMoney(s.budget ?? null)],
          ["Committed", fmtMoney(s.committed ?? null)],
          ["Remaining", fmtMoney(s.remaining ?? null)],
        ].map(([k, v]) => (
          <Card key={k}><CardContent className="p-4">
            <p className="text-xs font-medium uppercase text-slate-400">{k}</p>
            <p className="mt-1 text-2xl font-semibold">{v}</p>
          </CardContent></Card>
        ))}
      </div>
      {s.error && <ErrorState error={new Error(s.error)} className="mb-4" />}

      <Tabs active={tab} onChange={setTab} tabs={tabs} />
      {tab === "budget" && <RecordTable rows={d.budget_lines} columns={["label", "amount"]} emptyTitle="No budget lines" emptyHint="The Finance agent creates budget lines first so other agents can spend." />}
      {tab === "obligations" && <RecordTable rows={d.obligations} columns={["label", "amount", "source_type", "source_id", "status"]} emptyTitle="No obligations" />}
      {tab === "commitments" && <RecordTable rows={d.commitments} columns={["label", "amount", "source_type", "source_id", "status"]} emptyTitle="No commitments" />}
      {tab === "invoices" && <RecordTable rows={d.invoices} columns={["supplier", "amount", "paid", "due_date"]} emptyTitle="No invoices" />}
    </div>
  );
}
