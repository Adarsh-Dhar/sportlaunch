"use client";

import { useState } from "react";

import { useMutation, useQueryClient } from "@tanstack/react-query";

import { v1, type Approval } from "@/lib/api";
import {
  Badge,
  Button,
  Card,
  CardContent,
  StatusBadge,
  fmtDate,
  fmtMoney,
} from "@/components/ui";

export const TIER_LABEL: Record<number, string> = {
  2: "R2 — Communications",
  3: "R3 — Financial commitments",
  4: "R4 — Human verification",
};

function JsonBlock({ value, label }: { value: unknown; label?: string }) {
  return (
    <div>
      {label && <p className="mb-1 text-xs font-semibold uppercase text-slate-400">{label}</p>}
      <pre className="max-h-64 overflow-auto rounded-md bg-slate-50 p-3 text-xs text-slate-700">
        {JSON.stringify(value, null, 2)}
      </pre>
    </div>
  );
}

export function ApprovalCard({ a, pid }: { a: Approval; pid: string }) {
  const qc = useQueryClient();
  const [confirming, setConfirming] = useState<null | boolean>(null);
  const decide = useMutation({
    mutationFn: (approve: boolean) => v1.decide(a.id, pid, approve),
    onSuccess: () => {
      setConfirming(null);
      qc.invalidateQueries({ queryKey: ["approvals", pid] });
      qc.invalidateQueries({ queryKey: ["overview", pid] });
      qc.invalidateQueries({ queryKey: ["questions", pid] });
      qc.invalidateQueries({ queryKey: ["tasks", pid] });
    },
  });

  const pending = a.decision === "pending" && !a.superseded;
  const ctx = a.context ?? {};
  const args = a.args ?? {};

  return (
    <Card className={pending ? "border-amber-300" : ""}>
      <CardContent className="space-y-3 p-4">
        <div className="flex flex-wrap items-center gap-2">
          <Badge className="bg-brand-50 text-brand-700 ring-brand-600/20">{TIER_LABEL[a.tier ?? 0] ?? `R${a.tier}`}</Badge>
          <span className="font-mono text-sm font-medium text-slate-900">{a.tool}</span>
          <StatusBadge status={a.decision} />
          {a.expires_at && <span className="text-xs text-slate-400">expires {fmtDate(a.expires_at)}</span>}
        </div>
        <p className="text-xs text-slate-500">
          agent <span className="capitalize">{a.agent}</span> · task <span className="font-mono">{a.task}</span> · {fmtDate(a.created)}
        </p>

        <div className="grid gap-3 rounded-lg bg-slate-50/70 p-3 sm:grid-cols-3">
          <div>
            <p className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">Requested by</p>
            <p className="mt-0.5 text-sm font-medium capitalize text-slate-800">{a.agent || "System"}</p>
          </div>
          <div>
            <p className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">Action</p>
            <p className="mt-0.5 font-mono text-sm font-medium text-slate-800">{a.tool || a.scope || "—"}</p>
          </div>
          <div>
            <p className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">Approval level</p>
            <p className="mt-0.5"><StatusBadge status={`R${a.tier ?? "?"}`} /></p>
          </div>
        </div>

        {/* R3 financial context */}
        {a.tier === 3 && (
          <div className="grid gap-2 rounded-md bg-slate-50 p-3 text-sm sm:grid-cols-3">
            <div><p className="text-xs text-slate-400">Amount</p><p className="font-medium">{fmtMoney(Number(args.amount ?? ctx.amount ?? 0) || null)}</p></div>
            <div><p className="text-xs text-slate-400">Supplier / venue</p><p>{String(args.supplier ?? args.venue ?? args.contact_id ?? "—")}</p></div>
            <div><p className="text-xs text-slate-400">Label</p><p>{String(args.label ?? "—")}</p></div>
          </div>
        )}

        {/* R2 campaign context */}
        {a.campaign && (
          <div className="rounded-md bg-slate-50 p-3 text-sm">
            <p className="mb-1 text-xs font-semibold uppercase text-slate-400">Campaign</p>
            <p>Recipients: {(a.campaign.recipients as string[] | undefined)?.join(", ") || "—"}</p>
            {a.campaign.subject != null && <p>Subject: {String(a.campaign.subject)}</p>}
            <p className="text-xs text-slate-500">Max {String(a.campaign.max_messages ?? "?")} messages · approved by {String(a.campaign.approved_by ?? "—")}</p>
          </div>
        )}

        <details className="rounded-lg border border-slate-200 p-3">
          <summary className="cursor-pointer text-sm font-medium text-slate-700">
            Technical details and evidence
          </summary>
          <div className="mt-3 space-y-3">
            <JsonBlock value={args} label="Exact arguments under approval" />
            {Object.keys(ctx).length > 0 && <JsonBlock value={ctx} label="Evidence & context" />}
          </div>
        </details>

        {pending && (
          <div className="flex items-center gap-2 border-t border-slate-100 pt-3">
            {confirming === null ? (
              <>
                <Button size="sm" onClick={() => setConfirming(true)}>Approve…</Button>
                <Button size="sm" variant="danger" onClick={() => decide.mutate(false)} disabled={decide.isPending}>Reject</Button>
              </>
            ) : (
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-xs text-slate-600">
                  Confirm: this executes <span className="font-mono">{a.tool}</span> with the exact arguments above.
                </span>
                <Button size="sm" onClick={() => decide.mutate(true)} disabled={decide.isPending}>
                  {decide.isPending ? "Executing…" : "Confirm approve"}
                </Button>
                <Button size="sm" variant="ghost" onClick={() => setConfirming(null)}>Cancel</Button>
              </div>
            )}
            {decide.isError && <span className="text-xs text-red-600">{(decide.error as Error).message}</span>}
          </div>
        )}
        {a.decision === "approved" && a.decided && (
          <p className="text-xs text-slate-400">Decided {fmtDate(a.decided)}{a.decided_by ? ` by ${a.decided_by}` : ""}</p>
        )}
      </CardContent>
    </Card>
  );
}

export default function ApprovalInbox({
  pid,
  approvals,
}: {
  pid: string;
  approvals: Approval[];
}) {
  const byTier = (t: number) => approvals.filter((a) => a.tier === t);

  return (
    <div className="space-y-6">
      {([2, 3, 4] as const).map((t) =>
        byTier(t).length ? (
          <section key={t}>
            <h2 className="mb-2 text-sm font-semibold text-slate-700">
              {TIER_LABEL[t]} ({byTier(t).length})
            </h2>
            <div className="space-y-3">
              {byTier(t).map((a) => (
                <ApprovalCard key={a.id} a={a} pid={pid} />
              ))}
            </div>
          </section>
        ) : null,
      )}
    </div>
  );
}
