"use client";

import { v1 } from "@/lib/api";
import {
  Badge, Button, Card, CardContent, CardHeader, CardTitle, EmptyState, ErrorState,
  Input, PageHeader, Skeleton, StatusBadge, fmtDate,
} from "@/components/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";

function JsonBlock({ value, label }: { value: unknown; label?: string }) {
  return (
    <div>
      {label && <p className="mb-1 text-xs font-semibold uppercase text-slate-400">{label}</p>}
      <pre className="max-h-72 overflow-auto rounded-md bg-slate-50 p-3 text-xs text-slate-700">
        {JSON.stringify(value, null, 2)}
      </pre>
    </div>
  );
}

export default function TaskDetailPage() {
  const { programmeId: pid, taskId } = useParams<{ programmeId: string; taskId: string }>();
  const qc = useQueryClient();
  const [reason, setReason] = useState("");
  const q = useQuery({ queryKey: ["task", pid, taskId], queryFn: () => v1.task(pid, taskId), refetchInterval: 8_000 });
  const action = useMutation({
    mutationFn: (kind: "retry" | "resume" | "cancel") => v1.taskAction(pid, taskId, kind, reason),
    onSuccess: () => {
      setReason("");
      qc.invalidateQueries({ queryKey: ["task", pid, taskId] });
      qc.invalidateQueries({ queryKey: ["tasks", pid] });
    },
  });

  if (q.isLoading) return <Skeleton className="h-96" />;
  if (q.isError) return <ErrorState error={q.error} />;
  const t = q.data!;

  return (
    <div>
      <PageHeader
        title={t.objective || t.id}
        description={<span className="font-mono text-xs">{t.id} · agent: {t.agent}</span>}
        actions={<StatusBadge status={t.status} />}
      />

      <div className="grid gap-4 lg:grid-cols-3">
        <div className="space-y-4 lg:col-span-2">
          <Card>
            <CardHeader><CardTitle>Summary</CardTitle></CardHeader>
            <CardContent className="space-y-3 text-sm">
              <p className="whitespace-pre-wrap text-slate-700">{t.summary || "No summary yet."}</p>
              {!!(t.notes ?? []).length && (
                <div>
                  <p className="mb-1 text-xs font-semibold uppercase text-slate-400">Notes</p>
                  <ul className="space-y-1">
                    {(t.notes as string[]).slice(-10).map((n, i) => (
                      <li key={i} className="rounded bg-slate-50 px-2 py-1 text-xs text-slate-600">{n}</li>
                    ))}
                  </ul>
                </div>
              )}
              {!!t.blockers?.length && (
                <div className="rounded-md border border-amber-200 bg-amber-50 p-3 text-sm text-amber-800">
                  <p className="font-medium">Unmet dependencies</p>
                  <ul className="mt-1 list-inside list-disc text-xs">
                    {t.blockers.map((b, i) => <li key={i}>{b}</li>)}
                  </ul>
                </div>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader><CardTitle>Approvals ({t.approvals.length})</CardTitle></CardHeader>
            <CardContent className="space-y-3">
              {!t.approvals.length && <EmptyState title="No approvals" />}
              {t.approvals.map((a) => (
                <div key={a.id} className="rounded-md border border-slate-200 p-3">
                  <div className="mb-2 flex items-center gap-2 text-sm">
                    <Badge>R{a.tier}</Badge>
                    <span className="font-mono text-xs">{a.tool}</span>
                    <StatusBadge status={a.decision} />
                  </div>
                  <JsonBlock value={a.args} label="Arguments" />
                  {a.context && Object.keys(a.context).length > 0 && (
                    <div className="mt-2"><JsonBlock value={a.context} label="Evidence context" /></div>
                  )}
                </div>
              ))}
            </CardContent>
          </Card>

          <Card>
            <CardHeader><CardTitle>Questions ({t.questions.length})</CardTitle></CardHeader>
            <CardContent className="space-y-2">
              {!t.questions.length && <EmptyState title="No questions" />}
              {t.questions.map((qst) => (
                <div key={qst.id} className="rounded-md border border-slate-200 p-3 text-sm">
                  <p className="text-slate-800">{qst.text}</p>
                  {qst.answer
                    ? <p className="mt-1 text-xs text-emerald-700">Answer: {qst.answer}</p>
                    : <p className="mt-1 text-xs text-amber-600">Awaiting human answer</p>}
                </div>
              ))}
            </CardContent>
          </Card>
        </div>

        <div className="space-y-4">
          <Card>
            <CardHeader><CardTitle>Operator controls</CardTitle></CardHeader>
            <CardContent className="space-y-3">
              <Input
                value={reason}
                onChange={(e) => setReason(e.target.value)}
                placeholder="Reason for intervention (audited)"
                aria-label="Intervention reason"
              />
              <div className="flex flex-wrap gap-2">
                {["retry", "resume", "cancel"].map((kind) => (
                  <Button
                    key={kind}
                    size="sm"
                    variant={kind === "cancel" ? "danger" : "secondary"}
                    disabled={action.isPending || !reason.trim()}
                    onClick={() => {
                      if (kind === "cancel" && !window.confirm("Cancel this task? Its completion will not be verified.")) return;
                      action.mutate(kind as "retry" | "resume" | "cancel");
                    }}
                  >
                    {kind[0].toUpperCase() + kind.slice(1)} task
                  </Button>
                ))}
              </div>
              {action.isError && <p className="text-xs text-red-600">{(action.error as Error).message}</p>}
              {action.isSuccess && <p className="text-xs text-emerald-700">Task updated.</p>}
            </CardContent>
          </Card>

          <Card>
            <CardHeader><CardTitle>Details</CardTitle></CardHeader>
            <CardContent>
              <dl className="space-y-1.5 text-sm">
                {[
                  ["Status", <StatusBadge key="s" status={t.status} />],
                  ["Attempts", t.attempts ?? 0],
                  ["Created", fmtDate(t.created)],
                  ["Hard deps", (t.depends_on ?? []).join(", ") || "—"],
                  ["Soft deps", (t.soft_depends_on ?? []).join(", ") || "—"],
                ].map(([k, v]) => (
                  <div key={k as string} className="flex justify-between gap-2">
                    <dt className="text-slate-500">{k}</dt>
                    <dd className="text-right text-slate-800">{v}</dd>
                  </div>
                ))}
              </dl>
            </CardContent>
          </Card>

          <Card>
            <CardHeader><CardTitle>Audit trail ({t.audit.length})</CardTitle></CardHeader>
            <CardContent className="max-h-96 space-y-2 overflow-y-auto p-3">
              {!t.audit.length && <EmptyState title="No tool calls yet" />}
              {t.audit.slice(-30).reverse().map((a, i) => {
                const res = (a.result ?? {}) as Record<string, unknown>;
                return (
                  <div key={i} className="rounded bg-slate-50 px-2 py-1.5 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-medium text-slate-700">{String(a.tool)}</span>
                      <StatusBadge status={String(res.status ?? "") || "pending"} />
                    </div>
                    <p className="mt-0.5 text-slate-400">{fmtDate(String(a.created ?? ""))}</p>
                  </div>
                );
              })}
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  );
}
