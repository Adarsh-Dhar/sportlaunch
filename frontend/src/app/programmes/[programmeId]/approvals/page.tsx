"use client";

import { v1, type Approval, type Question } from "@/lib/api";
import {
  Button, Card, CardContent, EmptyState, ErrorState,
  PageHeader, Skeleton, StatusBadge, Textarea,
} from "@/components/ui";
import ApprovalInbox, {
  ApprovalCard,
  TIER_LABEL,
} from "@/components/ai-workspace/ApprovalInbox";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";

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
        <p className="text-xs text-slate-400">{q.created ? new Date(q.created).toLocaleString() : ""}{q.task ? ` · task ${q.task}` : ""}</p>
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

  const pending = (approvals.data ?? []).filter((a: Approval) => a.decision === "pending" && !a.superseded);
  const decided = (approvals.data ?? []).filter((a: Approval) => a.decision !== "pending" || a.superseded);
  const visiblePending = tier === "" ? pending : pending.filter((a) => a.tier === tier);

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
          {visiblePending.length ? (
            <ApprovalInbox pid={pid} approvals={visiblePending} />
          ) : (
            <Card><EmptyState title="Nothing awaiting approval" hint="Agent requests that need a human decision will appear here." /></Card>
          )}
        </div>
      )}

      {tab === "history" && !approvals.isLoading && (
        <div className="space-y-3">
          {!decided.length && <Card><EmptyState title="No decided approvals" /></Card>}
          {decided.map((a: Approval) => <ApprovalCard key={a.id} a={a} pid={pid} />)}
        </div>
      )}

      {tab === "questions" && (
        questions.isLoading ? <Skeleton className="h-64" /> :
        questions.isError ? <ErrorState error={questions.error} /> :
        !(questions.data ?? []).length ? <Card><EmptyState title="No questions" hint="Agents raise questions here when they need human input." /></Card> : (
          <div className="space-y-3">{(questions.data ?? []).map((q: Question) => <QuestionCard key={q.id} q={q} pid={pid} />)}</div>
        )
      )}
    </div>
  );
}
