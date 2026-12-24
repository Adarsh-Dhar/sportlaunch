"use client";

import { v1, type Approval, type Question } from "@/lib/api";
import {
  Badge, Button, Card, CardContent, EmptyState, ErrorState,
  PageHeader, Skeleton, StatusBadge, Textarea, fmtDate, fmtMoney,
} from "@/components/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";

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

const TIER_LABEL: Record<number, string> = {
  2: "R2 — Communications",
  3: "R3 — Financial commitments",
  4: "R4 — Human verification",
};

function ApprovalCard({ a, pid }: { a: Approval; pid: string }) {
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

        <JsonBlock value={args} label="Exact arguments under approval" />
        {Object.keys(ctx).length > 0 && <JsonBlock value={ctx} label="Evidence & context" />}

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

function QuestionCard({ q, pid }: { q: Question; pid: string }) {
  const qc = useQueryClient();
  const [text, setText] = useState(q.answer ?? "");
  const answer = useMutation({
    mutationFn: () => v1.answerQuestion(q.id, pid, text),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["questions", pid] });
      qc.invalidateQueries({ queryKey: ["tasks", pid] });
      qc.invalidateQueries({ queryKey: ["overview", pid] });
    },
  });
  return (
    <Card>
      <CardContent className="space-y-2 p-4">
        <p className="text-sm text-slate-800">{q.text}</p>
        <p className="text-xs text-slate-400">{fmtDate(q.created)}{q.task ? ` · task ${q.task}` : ""}</p>
        <Textarea rows={2} value={text} onChange={(e) => setText(e.target.value)} placeholder="Type the human answer…" />
        <div className="flex items-center gap-2">
          <Button size="sm" onClick={() => answer.mutate()} disabled={answer.isPending || !text.trim()}>Save answer</Button>
          {q.answer && <StatusBadge status="done" />}
          {answer.isError && <span className="text-xs text-red-600">{(answer.error as Error).message}</span>}
        </div>
      </CardContent>
    </Card>
  );
}

export default function ApprovalsPage() {
  const { programmeId: pid } = useParams<{ programmeId: string }>();
  const [tab, setTab] = useState<"pending" | "questions" | "history">("pending");
  const [tier, setTier] = useState<number | "">("");

  const approvals = useQuery({
    queryKey: ["approvals", pid, tab === "history" ? "all" : "pending", tier],
    queryFn: () =>
      v1.approvals(pid, {
        decision: tab === "history" ? undefined : "pending",
        tier: tier === "" ? undefined : tier,
      }),
    refetchInterval: 8_000,
  });
  const questions = useQuery({
    queryKey: ["questions", pid],
    queryFn: () => v1.questions(pid),
    enabled: tab === "questions",
    refetchInterval: 8_000,
  });

  const pending = (approvals.data ?? []).filter((a) => a.decision === "pending" && !a.superseded);
  const decided = (approvals.data ?? []).filter((a) => a.decision !== "pending" || a.superseded);
  const byTier = (t: number) => pending.filter((a) => a.tier === t);

  return (
    <div>
      <PageHeader title="Approvals & Questions" description="Human decisions required before agents can proceed." />
      <div className="mb-4 flex gap-1 border-b border-slate-200">
        {([["pending", "Pending approvals"], ["questions", "Questions"], ["history", "History"]] as const).map(([k, label]) => (
          <button
            key={k}
            onClick={() => setTab(k)}
            className={`px-3 py-2 text-sm font-medium ${tab === k ? "border-b-2 border-brand-600 text-brand-700" : "text-slate-500 hover:text-slate-800"}`}
          >
            {label}
            {k === "pending" && pending.length > 0 && <span className="ml-1.5 rounded-full bg-amber-100 px-1.5 text-xs text-amber-700">{pending.length}</span>}
          </button>
        ))}
      </div>

      {tab !== "questions" && (
        <div className="mb-4 flex flex-wrap gap-2">
          {(["", 2, 3, 4] as const).map((t) => (
            <button
              key={String(t)}
              onClick={() => setTier(t)}
              className={`rounded-md px-3 py-1.5 text-xs font-medium ring-1 ring-inset ${tier === t ? "bg-brand-600 text-white ring-brand-600" : "bg-white text-slate-600 ring-slate-300 hover:bg-slate-50"}`}
            >
              {t === "" ? "All tiers" : TIER_LABEL[t]}
            </button>
          ))}
        </div>
      )}

      {approvals.isLoading && <Skeleton className="h-64" />}
      {approvals.isError && <ErrorState error={approvals.error} />}

      {tab === "pending" && !approvals.isLoading && (
        <div className="space-y-6">
          {([2, 3, 4] as const).map((t) =>
            tier !== "" && tier !== t ? null : byTier(t).length ? (
              <section key={t}>
                <h2 className="mb-2 text-sm font-semibold text-slate-700">{TIER_LABEL[t]} ({byTier(t).length})</h2>
                <div className="space-y-3">{byTier(t).map((a) => <ApprovalCard key={a.id} a={a} pid={pid} />)}</div>
              </section>
            ) : null,
          )}
          {!pending.length && <Card><EmptyState title="Nothing awaiting approval" hint="Agent requests that need a human decision will appear here." /></Card>}
        </div>
      )}

      {tab === "history" && !approvals.isLoading && (
        <div className="space-y-3">
          {!decided.length && <Card><EmptyState title="No decided approvals" /></Card>}
          {decided.map((a) => <ApprovalCard key={a.id} a={a} pid={pid} />)}
        </div>
      )}

      {tab === "questions" && (
        questions.isLoading ? <Skeleton className="h-64" /> :
        questions.isError ? <ErrorState error={questions.error} /> :
        !(questions.data ?? []).length ? <Card><EmptyState title="No questions" hint="Agents raise questions here when they need human input." /></Card> : (
          <div className="space-y-3">{(questions.data ?? []).map((q) => <QuestionCard key={q.id} q={q} pid={pid} />)}</div>
        )
      )}
    </div>
  );
}
