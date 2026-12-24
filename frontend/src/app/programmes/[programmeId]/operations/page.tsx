"use client";

import { v1 } from "@/lib/api";
import { RecordTable, Tabs } from "@/components/records";
import {
  Button, ErrorState, PageHeader, Skeleton,
} from "@/components/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";

export default function OperationsPage() {
  const { programmeId: pid } = useParams<{ programmeId: string }>();
  const [tab, setTab] = useState("runsheets");
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["operations", pid], queryFn: () => v1.operations(pid), refetchInterval: 20_000 });

  const runSheet = useMutation({
    mutationFn: () => v1.generateRunSheet(pid),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["operations", pid] }),
  });

  if (q.isLoading) return <Skeleton className="h-72" />;
  if (q.isError) return <ErrorState error={q.error} />;
  const d = q.data!;

  return (
    <div>
      <PageHeader
        title="Event Operations"
        description="Run sheets, check-ins and match-day incident links."
        actions={
          <Button size="sm" onClick={() => runSheet.mutate()} disabled={runSheet.isPending}>
            {runSheet.isPending ? "Generating…" : "Generate run sheet"}
          </Button>
        }
      />
      {runSheet.isError && <ErrorState error={runSheet.error} className="mb-4" />}
      {runSheet.isSuccess && <p className="mb-4 text-sm text-emerald-700">Run sheet request submitted.</p>}

      <Tabs
        active={tab}
        onChange={setTab}
        tabs={[
          { key: "runsheets", label: "Run sheets", count: d.run_sheets.length },
          { key: "checkins", label: "Check-ins", count: d.checkins.length },
          { key: "schedule", label: "Schedule", count: d.calendar_events.length },
          { key: "incidents", label: "Incidents", count: d.incidents.length },
        ]}
      />
      {tab === "runsheets" && <RecordTable rows={d.run_sheets} columns={["tournament", "event_date", "status", "generated_at", "content"]} emptyTitle="No run sheets" emptyHint="Run-sheet generation requires current safety sign-off; the backend explains the block." />}
      {tab === "checkins" && <RecordTable rows={d.checkins} columns={["person", "role", "tournament", "checked_in_at", "status"]} emptyTitle="No check-ins" />}
      {tab === "schedule" && <RecordTable rows={d.calendar_events} columns={["title", "date", "time", "location", "status"]} emptyTitle="No schedule entries" />}
      {tab === "incidents" && <RecordTable rows={d.incidents} columns={["title", "severity", "status", "tournament", "reported_at"]} emptyTitle="No incidents" />}
    </div>
  );
}
