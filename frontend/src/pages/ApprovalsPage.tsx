import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ShieldCheck, ShieldX } from "lucide-react";
import { programmeApi } from "../api/endpoints";
import { useApp } from "../context";
import { Badge } from "../components/Badge";
import { Card, CardHeader, EmptyState } from "../components/Card";
import { PageLoader } from "../components/Spinner";
import { shortId } from "../lib/utils";
import type { Approval } from "../api/types";

export function ApprovalsPage() {
  const ctx = useApp();
  const qc = useQueryClient();
  const refresh = () => qc.invalidateQueries({ queryKey: ["state"] });

  const decide = useMutation({
    mutationFn: ({ id, approve }: { id: string; approve: boolean }) =>
      programmeApi.decide(ctx.selected, id, approve),
    onSuccess: refresh,
  });

  if (!ctx.state) return <PageLoader />;
  const all = ctx.state.approvals;
  const pending = all.filter(
    (a) => a.decision === "pending" || a.status === "pending",
  );
  const decided = all
    .filter((a) => !pending.includes(a))
    .slice()
    .reverse();

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-bold text-navy-900">Approval centre</h1>
        <p className="text-sm text-slate-500">
          Protected actions require your explicit human decision. Review the
          evidence before approving.
        </p>
      </div>

      {pending.length === 0 ? (
        <Card>
          <EmptyState
            icon={<ShieldCheck className="h-8 w-8" />}
            title="No pending approvals"
            hint="When an agent needs permission for a protected action, the full evidence appears here."
          />
        </Card>
      ) : (
        <div className="space-y-4">
          {pending.map((a) => (
            <ApprovalCard
              key={a.id}
              a={a}
              busy={decide.isPending}
              error={decide.error instanceof Error ? decide.error.message : null}
              onDecide={(approve) => decide.mutate({ id: a.id, approve })}
            />
          ))}
        </div>
      )}

      {decided.length > 0 && (
        <Card>
          <CardHeader
            title="Decision history"
            subtitle="Approvals and rejections already recorded"
          />
          <ul className="divide-y divide-slate-100">
            {decided.slice(0, 20).map((a) => (
              <li key={a.id} className="flex items-center gap-3 px-5 py-2.5 text-sm">
                <Badge tone={a.decision === "approved" ? "green" : "red"}>
                  {a.decision === "approved" ? "Approved" : "Rejected"}
                </Badge>
                <span className="min-w-0 flex-1 truncate text-navy-900">
                  {a.tool}
                </span>
                <span className="text-xs text-slate-400">
                  {a.agent} · {shortId(a.id)}
                </span>
              </li>
            ))}
          </ul>
        </Card>
      )}
    </div>
  );
}

function ApprovalCard({
  a,
  onDecide,
  busy,
  error,
}: {
  a: Approval;
  onDecide: (approve: boolean) => void;
  busy: boolean;
  error: string | null;
}) {
  return (
    <Card>
      <CardHeader
        title={`${a.tool} — risk tier R${a.tier}`}
        subtitle={`Requested by ${a.agent} · task ${shortId(a.task, 20)} · ${shortId(a.id)}`}
        action={<Badge tone="amber">R{a.tier} review</Badge>}
      />
      <div className="space-y-4 px-5 py-4">
        <div>
          <p className="text-xs font-semibold tracking-wide text-slate-400 uppercase">
            Proposed arguments
          </p>
          <pre className="mt-1 max-h-40 overflow-auto rounded-lg bg-slate-50 p-3 font-mono text-xs whitespace-pre-wrap text-slate-700">
            {JSON.stringify(a.args, null, 2)}
          </pre>
        </div>
        {a.context && Object.keys(a.context).length > 0 && (
          <div>
            <p className="text-xs font-semibold tracking-wide text-slate-400 uppercase">
              Supporting evidence
            </p>
            <pre className="mt-1 max-h-72 overflow-auto rounded-lg bg-navy-50 p-3 font-mono text-xs whitespace-pre-wrap text-navy-800">
              {JSON.stringify(a.context, null, 2)}
            </pre>
          </div>
        )}
        {error && (
          <p className="rounded-lg bg-flare-100 px-3 py-2 text-sm text-flare-700">
            {error}
          </p>
        )}
        <div className="flex justify-end gap-2">
          <button
            disabled={busy}
            onClick={() => onDecide(false)}
            className="inline-flex h-10 items-center gap-2 rounded-lg bg-flare-600 px-4 text-sm font-medium text-white hover:bg-flare-700 disabled:opacity-50"
          >
            <ShieldX className="h-4 w-4" /> Reject
          </button>
          <button
            disabled={busy}
            onClick={() => onDecide(true)}
            className="inline-flex h-10 items-center gap-2 rounded-lg bg-pitch-600 px-4 text-sm font-medium text-white hover:bg-pitch-700 disabled:opacity-50"
          >
            <ShieldCheck className="h-4 w-4" /> Approve
          </button>
        </div>
      </div>
    </Card>
  );
}
