"use client";

import { v1 } from "@/lib/api";
import { RecordTable, Tabs } from "@/components/records";
import { Card, CardContent, EmptyState, ErrorState, PageHeader, Skeleton } from "@/components/ui";
import { useQuery } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";

const STAGES = ["prospected", "research", "qualified", "proposal", "submitted", "negotiation", "agreed", "committed", "received", "declined"];

export default function SponsorshipPage() {
  const { programmeId: pid } = useParams<{ programmeId: string }>();
  const [tab, setTab] = useState("pipeline");
  const sponsors = useQuery({ queryKey: ["sponsors", pid], queryFn: () => v1.sponsors(pid), refetchInterval: 15_000 });
  const outreach = useQuery({ queryKey: ["outreach", pid], queryFn: () => v1.outreach(pid), refetchInterval: 15_000 });

  if (sponsors.isLoading) return <Skeleton className="h-72" />;
  if (sponsors.isError) return <ErrorState error={sponsors.error} />;

  const rows = sponsors.data ?? [];
  const byStage = STAGES.map((s) => ({ stage: s, rows: rows.filter((r) => String(r.stage ?? "prospected") === s) }));

  return (
    <div>
      <PageHeader title="Sponsors & Grants" description="Funding pipeline from prospect to received." />
      <Tabs
        active={tab}
        onChange={setTab}
        tabs={[
          { key: "pipeline", label: "Pipeline", count: rows.length },
          { key: "outreach", label: "Communications", count: outreach.data?.outbound.length },
        ]}
      />

      {tab === "pipeline" && (
        <div className="space-y-4">
          {byStage.filter((g) => g.rows.length).map((g) => (
            <Card key={g.stage}>
              <CardContent className="p-0">
                <p className="border-b border-slate-100 px-4 py-2 text-xs font-semibold uppercase text-slate-500">
                  {g.stage} ({g.rows.length})
                </p>
                <table className="w-full text-sm">
                  <tbody>
                    {g.rows.map((r, i) => (
                      <tr key={String(r.id ?? i)} className="border-b border-slate-50 last:border-0">
                        <td className="px-4 py-2 font-medium text-slate-800">{String(r.name ?? r.id)}</td>
                        <td className="px-4 py-2 text-slate-600">{String(r.amount ?? r.asked ?? "—")}</td>
                        <td className="px-4 py-2 text-xs text-slate-400">{String(r.fit_reason ?? r.notes ?? "")}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </CardContent>
            </Card>
          ))}
          {!rows.length && <Card><EmptyState title="No sponsors yet" hint="The Sponsorship agent discovers and qualifies funders." /></Card>}
        </div>
      )}

      {tab === "outreach" && outreach.data && (
        <div className="space-y-6">
          <RecordTable rows={outreach.data.outbound} columns={["text", "source"]} emptyTitle="No outreach sent" />
          <RecordTable rows={outreach.data.inbound} columns={["text", "source"]} emptyTitle="No replies" />
        </div>
      )}
    </div>
  );
}
