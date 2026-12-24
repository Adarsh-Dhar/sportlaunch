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
  const consentsRestricted = !Array.isArray(consents);
  const flagsRestricted = !Array.isArray(flags);
  const consentsRows = consentsRestricted ? [] : consents;
  const flagsRows = flagsRestricted ? [] : flags;
  const flagsCount = flagsRestricted ? (flags as { count: number }).count : flagsRows.length;

  const cleared = participants.filter(
    (p) => p.approved && p.consent === "verified" && p.dob_verified_at,
  ).length;

  return (
    <div>
      <PageHeader
        title="Participants & Safeguarding"
        description={`${participants.length} registered · ${cleared} fully cleared · ${flagsCount} open flags`}
      />
      {(consentsRestricted || flagsRestricted) && (
        <p className="mb-3 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
          Safeguarding details (dates of birth, guardian contacts, consent evidence) are
          restricted. Ask a platform admin to grant the safeguarding capability to view them.
        </p>
      )}
      <Tabs
        active={tab}
        onChange={setTab}
        tabs={[
          { key: "register", label: "Participant register", count: participants.length },
          { key: "consents", label: "Guardian consent", count: consentsRestricted ? (consents as { count: number }).count : consentsRows.length },
          { key: "flags", label: "Safeguarding exceptions", count: flagsCount },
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
        consentsRestricted ? (
          <Card><EmptyState title="Consent records restricted" hint="Requires the safeguarding capability." /></Card>
        ) : (
          <RecordTable rows={consentsRows} columns={["participant", "guardian", "status", "verified_at", "evidence"]} emptyTitle="No consent records" />
        )
      )}
      {tab === "flags" && (
        flagsRestricted ? (
          <Card><EmptyState title="Safeguarding exceptions restricted" hint="Requires the safeguarding capability." /></Card>
        ) : flagsRows.length ? (
          <div className="space-y-2">
            {flagsRows.map((f, i) => (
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
