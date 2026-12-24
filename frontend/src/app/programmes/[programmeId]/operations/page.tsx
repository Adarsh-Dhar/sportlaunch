"use client";

import { v1 } from "@/lib/api";
import { RecordTable, Tabs } from "@/components/records";
import {
  Button, Card, CardContent, ErrorState, Input, PageHeader, Select, Skeleton, Textarea,
} from "@/components/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";

export default function OperationsPage() {
  const { programmeId: pid } = useParams<{ programmeId: string }>();
  const [tab, setTab] = useState("runsheets");
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["operations", pid], queryFn: () => v1.operations(pid), refetchInterval: 20_000 });
  const contacts = useQuery({ queryKey: ["contacts", pid], queryFn: () => v1.contacts(pid), refetchInterval: 30_000 });

  const runSheet = useMutation({
    mutationFn: () => v1.generateRunSheet(pid),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["operations", pid] }),
  });

  const [checkinForm, setCheckinForm] = useState({ person: "", tournament: "" });
  const checkin = useMutation({
    mutationFn: () => v1.checkin(pid, checkinForm.person, checkinForm.tournament),
    onSuccess: () => {
      setCheckinForm({ person: "", tournament: "" });
      qc.invalidateQueries({ queryKey: ["operations", pid] });
    },
  });

  const [broadcastIds, setBroadcastIds] = useState<string[]>([]);
  const [broadcastPick, setBroadcastPick] = useState("");
  const [broadcastForm, setBroadcastForm] = useState({ message: "" });
  const broadcast = useMutation({
    mutationFn: () => v1.broadcast(pid, broadcastIds, broadcastForm.message),
    onSuccess: () => {
      setBroadcastIds([]);
      setBroadcastPick("");
      setBroadcastForm({ message: "" });
      qc.invalidateQueries({ queryKey: ["operations", pid] });
    },
  });

  if (q.isLoading) return <Skeleton className="h-72" />;
  if (q.isError) return <ErrorState error={q.error} />;
  const d = q.data!;
  const contactOptions = contacts.data ?? [];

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

      {tab === "runsheets" && (
        <RecordTable rows={d.run_sheets} columns={["tournament", "event_date", "status", "generated_at", "content"]} emptyTitle="No run sheets" emptyHint="Run-sheet generation requires current safety sign-off; the backend explains the block." />
      )}
      {tab === "checkins" && (
        <div className="space-y-4">
          <Card><CardContent className="flex flex-wrap items-end gap-2 p-3">
            <Input className="w-56" placeholder="Person name or contact id" list="checkin-contacts" value={checkinForm.person}
              onChange={(e) => setCheckinForm({ ...checkinForm, person: e.target.value })} />
            <datalist id="checkin-contacts">
              {contactOptions.map((c) => <option key={String(c.id)} value={String(c.name ?? c.id)} />)}
            </datalist>
            <Input className="w-40" placeholder="Tournament (optional)" value={checkinForm.tournament}
              onChange={(e) => setCheckinForm({ ...checkinForm, tournament: e.target.value })} />
            <Button size="sm" disabled={!checkinForm.person.trim() || checkin.isPending}
              onClick={() => checkin.mutate()}>Check in</Button>
            {checkin.isError && <span className="text-xs text-red-600">{(checkin.error as Error).message}</span>}
          </CardContent></Card>
          <RecordTable rows={d.checkins} columns={["person", "role", "tournament", "checked_in_at", "status"]} emptyTitle="No check-ins" />
        </div>
      )}
      {tab === "schedule" && (
        <div className="space-y-4">
          <Card><CardContent className="p-4">
            <p className="mb-2 text-sm font-semibold text-slate-800">Broadcast update</p>
            <div className="mb-2 flex flex-wrap items-center gap-2">
              <Select value={broadcastPick} onChange={(e) => setBroadcastPick(e.target.value)} aria-label="Add recipient">
                <option value="">Add recipient…</option>
                {contactOptions.filter((c) => !broadcastIds.includes(String(c.id))).map((c) => (
                  <option key={String(c.id)} value={String(c.id)}>{String(c.name ?? c.id)}</option>
                ))}
              </Select>
              <Button size="sm" variant="secondary" disabled={!broadcastPick}
                onClick={() => { setBroadcastIds((ids) => [...ids, broadcastPick]); setBroadcastPick(""); }}>
                Add
              </Button>
              {broadcastIds.map((id) => (
                <span key={id} className="inline-flex items-center gap-1 rounded-full bg-slate-100 px-2 py-0.5 text-xs text-slate-700">
                  {String(contactOptions.find((c) => String(c.id) === id)?.name ?? id)}
                  <button className="text-slate-400 hover:text-red-600" onClick={() => setBroadcastIds((ids) => ids.filter((x) => x !== id))}>✕</button>
                </span>
              ))}
            </div>
            <div className="flex flex-wrap items-end gap-2">
              <Textarea className="min-h-10 flex-1" placeholder="Message (approval-gated outbound)" value={broadcastForm.message}
                onChange={(e) => setBroadcastForm({ ...broadcastForm, message: e.target.value })} />
              <Button size="sm" disabled={!broadcastIds.length || !broadcastForm.message.trim() || broadcast.isPending}
                onClick={() => broadcast.mutate()}>Send</Button>
            </div>
            {broadcast.isError && <p className="mt-2 text-xs text-red-600">{(broadcast.error as Error).message}</p>}
            {broadcast.isSuccess && <p className="mt-2 text-xs text-emerald-700">Broadcast submitted for approval.</p>}
          </CardContent></Card>
          <RecordTable rows={d.calendar_events} columns={["title", "date", "time", "location", "status"]} emptyTitle="No schedule entries" />
        </div>
      )}
      {tab === "incidents" && <RecordTable rows={d.incidents} columns={["title", "severity", "status", "tournament", "reported_at"]} emptyTitle="No incidents" />}
    </div>
  );
}
