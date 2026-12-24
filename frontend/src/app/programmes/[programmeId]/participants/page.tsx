"use client";

import { v1 } from "@/lib/api";
import { RecordTable, Tabs } from "@/components/records";
import { Card, CardContent, EmptyState, ErrorState, PageHeader, Skeleton, StatusBadge } from "@/components/ui";
import { useQuery } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";

export default function ParticipantsPage() {
  const { programmeId: pid } = useParams<{ programmeId: string }>();
  const [tab, setTab] = useState("register");
  const q = useQuery({ queryKey: ["participants", pid], queryFn: () => v1.participants(pid), refetchInterval: 15_000 });

  if (q.isLoading) return <Skeleton className="h-72" />;
  if (q.isError) return <ErrorState error={q.error} />;
  const { participants, consents, flags } = q.data!;

  const cleared = participants.filter(
    (p) => p.approved && p.consent === "verified" && p.dob_verified_at,
  ).length;

  return (
    <div>
      <PageHeader
        title="Participants & Safeguarding"
        description={`${participants.length} registered · ${cleared} fully cleared · ${flags.length} open flags`}
      />
      <Tabs
        active={tab}
        onChange={setTab}
        tabs={[
          { key: "register", label: "Participant register", count: participants.length },
          { key: "consents", label: "Guardian consent", count: consents.length },
          { key: "flags", label: "Safeguarding exceptions", count: flags.length },
        ]}
      />

      {tab === "register" && (
        <RecordTable
          rows={participants}
          columns={["synthetic_name", "team", "tournament", "consent", "approved", "age_check", "dob_verified_at"]}
          emptyTitle="No participants"
          emptyHint="The Safeguarding agent registers participants once teams exist. Every approval and consent verification is a human decision."
        />
      )}
      {tab === "consents" && (
        <RecordTable rows={consents} columns={["participant", "guardian", "status", "verified_at", "evidence"]} emptyTitle="No consent records" />
      )}
      {tab === "flags" && (
        flags.length ? (
          <div className="space-y-2">
            {flags.map((f, i) => (
              <Card key={String(f.id ?? i)} className="border-amber-200">
                <CardContent className="p-3 text-sm">
                  <StatusBadge status="blocked" /> <span className="ml-2 text-slate-700">{String(f.concern ?? "")}</span>
                  <p className="mt-1 text-xs text-slate-400">participant {String(f.participant ?? "—")}</p>
                </CardContent>
              </Card>
            ))}
          </div>
        ) : <Card><EmptyState title="No safeguarding exceptions" /></Card>
      )}
    </div>
  );
}
