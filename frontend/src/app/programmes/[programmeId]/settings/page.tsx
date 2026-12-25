"use client";

import { authApi, v1, type Programme } from "@/lib/api";
import {
  Button, Card, CardContent, ErrorState, Input, PageHeader, Select,
  Skeleton, StatusBadge, fmtDate, fmtMoney,
} from "@/components/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";

function SettingsForm({ pid, p, canEdit }: { pid: string; p: Programme; canEdit: boolean }) {
  const qc = useQueryClient();
  const [goal, setGoal] = useState(String(p.goal ?? ""));
  const [budget, setBudget] = useState(p.budget != null ? String(p.budget) : "");
  const [mode, setMode] = useState(String(p.mode ?? "demo"));
  const [confirmLive, setConfirmLive] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const save = useMutation({
    mutationFn: () => {
      const body: { goal?: string; budget?: number; mode?: string; confirm_live?: boolean } = {};
      if (goal.trim() !== String(p.goal ?? "")) body.goal = goal.trim();
      const b = budget === "" ? null : Number(budget);
      if (b !== (p.budget ?? null)) body.budget = b ?? 0;
      if (mode !== String(p.mode ?? "demo")) {
        body.mode = mode;
        if (mode === "live") body.confirm_live = confirmLive;
      }
      return v1.updateProgrammeSettings(pid, body);
    },
    onSuccess: () => {
      setMsg({ ok: true, text: "Settings saved." });
      setConfirmLive(false);
      qc.invalidateQueries({ queryKey: ["programme", pid] });
      qc.invalidateQueries({ queryKey: ["programmes"] });
      qc.invalidateQueries({ queryKey: ["overview", pid] });
    },
    onError: (e) => setMsg({ ok: false, text: (e as Error).message }),
  });

  const switchingToLive = mode === "live" && p.mode !== "live";

  return (
    <Card><CardContent className="space-y-4 p-4">
      <h2 className="text-sm font-semibold text-slate-800">Editable settings</h2>
      {!canEdit && (
        <p className="rounded-md bg-amber-50 px-3 py-2 text-xs text-amber-800">
          You need the <code>programme_settings</code> capability (or platform admin) to edit these settings.
        </p>
      )}
      <div>
        <label className="mb-1 block text-xs font-medium text-slate-500">Programme objective</label>
        <Input value={goal} disabled={!canEdit} onChange={(e) => setGoal(e.target.value)} />
      </div>
      <div className="grid gap-4 sm:grid-cols-2">
        <div>
          <label className="mb-1 block text-xs font-medium text-slate-500">Budget (₹)</label>
          <Input type="number" min={0} value={budget} disabled={!canEdit} onChange={(e) => setBudget(e.target.value)} />
        </div>
        <div>
          <label className="mb-1 block text-xs font-medium text-slate-500">Mode</label>
          <Select value={mode} disabled={!canEdit} onChange={(e) => setMode(e.target.value)}>
            <option value="demo">Demo (simulated external services)</option>
            <option value="live">Live (real external side effects)</option>
          </Select>
        </div>
      </div>
      {switchingToLive && (
        <label className="flex items-start gap-2 rounded-md border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-800">
          <input type="checkbox" className="mt-0.5" checked={confirmLive} onChange={(e) => setConfirmLive(e.target.checked)} />
          <span>Live mode enables real Gmail messages and emergency notifications, along with live Open-Meteo weather and OpenStreetMap place discovery. Direct venue booking integrations and real payment processing are not implemented in this MVP. Bookings and payments remain human-controlled records and workflows. I understand and confirm this change.</span>
        </label>
      )}
      {mode === "live" && p.mode === "live" && (
        <p className="text-xs text-slate-500">This programme is already in live mode.</p>
      )}
      <div className="flex items-center gap-3">
        <Button onClick={() => save.mutate()} disabled={!canEdit || save.isPending || (switchingToLive && !confirmLive)}>
          {save.isPending ? "Saving…" : "Save settings"}
        </Button>
        {msg && <p className={`text-xs ${msg.ok ? "text-emerald-700" : "text-red-600"}`}>{msg.text}</p>}
      </div>
    </CardContent></Card>
  );
}

export default function SettingsPage() {
  const { programmeId: pid } = useParams<{ programmeId: string }>();
  const programme = useQuery({ queryKey: ["programme", pid], queryFn: () => v1.programme(pid) });
  const me = useQuery({ queryKey: ["me"], queryFn: authApi.me });

  if (programme.isLoading || me.isLoading) return <Skeleton className="h-72" />;
  if (programme.isError) return <ErrorState error={programme.error} />;
  const p = programme.data as Programme | undefined;
  if (!p) return <ErrorState error={new Error("Programme not found")} />;

  const isAdmin = me.data?.role === "admin" || me.data?.tenant_id == null;
  const canEdit = isAdmin || (me.data?.capabilities ?? []).includes("programme_settings");

  return (
    <div className="mx-auto max-w-3xl space-y-5">
      <PageHeader title="Programme Settings" description="Objective, budget and mode for this programme." />

      <Card><CardContent className="p-4">
        <dl className="grid gap-3 sm:grid-cols-2">
          <div><dt className="text-xs font-medium text-slate-500">Programme ID</dt><dd className="font-mono text-sm">{p.id}</dd></div>
          <div><dt className="text-xs font-medium text-slate-500">Status</dt><dd><StatusBadge status={String(p.status ?? "running")} /></dd></div>
          <div><dt className="text-xs font-medium text-slate-500">Tenant</dt><dd className="text-sm">{p.tenant_id ? String(p.tenant_id) : "Platform (no tenant)"}</dd></div>
          <div><dt className="text-xs font-medium text-slate-500">Created</dt><dd className="text-sm">{fmtDate(p.created)}</dd></div>
          <div><dt className="text-xs font-medium text-slate-500">Current budget</dt><dd className="text-sm">{fmtMoney(p.budget ?? null)}</dd></div>
          <div><dt className="text-xs font-medium text-slate-500">Current mode</dt><dd><StatusBadge status={String(p.mode ?? "demo")} /></dd></div>
        </dl>
      </CardContent></Card>

      <SettingsForm key={pid} pid={pid} p={p} canEdit={canEdit} />
    </div>
  );
}
