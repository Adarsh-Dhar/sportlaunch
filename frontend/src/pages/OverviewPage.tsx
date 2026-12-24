import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  AlertCircle,
  CircleDot,
  Inbox,
  MessageCircleQuestion,
  Play,
  ShieldCheck,
  Users,
} from "lucide-react";
import { programmeApi } from "../api/endpoints";
import { useApp } from "../context";
import { Badge, TaskBadge } from "../components/Badge";
import { Card, CardHeader, EmptyState, Stat } from "../components/Card";
import { Button, Input, Textarea } from "../components/Inputs";
import { PageLoader } from "../components/Spinner";
import { fmtMoney, fmtWhen, shortId } from "../lib/utils";
import { AGENTS } from "../agents";
import type { TaskStatus } from "../api/types";

export function OverviewPage() {
  const ctx = useApp();
  const qc = useQueryClient();
  const refresh = () => qc.invalidateQueries({ queryKey: ["state"] });

  const resume = useMutation({
    mutationFn: () => programmeApi.resume(ctx.selected),
    onSuccess: refresh,
  });
  const inject = useMutation({
    mutationFn: (text: string) => programmeApi.injectEvent(ctx.selected, text),
    onSuccess: refresh,
  });

  if (!ctx.state) return <PageLoader />;
  const s = ctx.state;
  const pendingApprovals = s.approvals.filter(
    (a) => a.decision === "pending" || a.status === "pending",
  );
  const openQuestions = s.questions.filter((q) => !q.answer);
  const activeTasks = s.tasks.filter((t) =>
    ["in_progress", "retry_wait", "needs_approval", "blocked", "failed"].includes(
      t.status,
    ),
  );

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-navy-900">
            {ctx.programme?.goal || ctx.selected}
          </h1>
          <p className="text-sm text-slate-500">
            Programme overview · {ctx.programme?.mode === "live" ? "live" : "simulator"} mode
          </p>
        </div>
        <div className="flex items-center gap-2">
          {s.running ? (
            <Badge tone="green">
              <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-pitch-600" />
              Engine running
            </Badge>
          ) : (
            <Button
              variant="success"
              onClick={() => resume.mutate()}
              disabled={resume.isPending}
            >
              <Play className="h-4 w-4" /> Resume agents
            </Button>
          )}
        </div>
      </div>

      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <Stat
          label="Agents"
          value={String(AGENTS.length)}
          hint="specialists configured"
        />
        <Stat
          label="Tasks active"
          value={String(activeTasks.length)}
          hint={`${s.tasks.length} total`}
          tone={activeTasks.length ? "amber" : "default"}
        />
        <Stat
          label="Awaiting approval"
          value={String(pendingApprovals.length)}
          tone={pendingApprovals.length ? "amber" : "green"}
          hint="human gate decisions"
        />
        <Stat
          label="Open questions"
          value={String(openQuestions.length)}
          tone={openQuestions.length ? "amber" : "green"}
          hint="agent asks, human answers"
        />
      </div>

      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader
            title="Agent activity"
            subtitle="Live task states across all specialists"
            action={
              <Activity className="h-4 w-4 text-slate-400" />
            }
          />
          <div className="divide-y divide-slate-100">
            {AGENTS.map((a) => {
              const tasks = s.tasks.filter((t) => t.agent === a.id);
              const done = tasks.filter((t) => t.status === "done").length;
              const current = tasks.find(
                (t) => t.status !== "done" && t.status !== "pending",
              );
              const status: TaskStatus =
                current?.status ?? (tasks.length ? "done" : "pending");
              return (
                <div
                  key={a.id}
                  className="flex items-center gap-3 px-5 py-3"
                >
                  <a.icon className="h-4 w-4 shrink-0 text-navy-500" />
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-sm font-medium text-navy-900">
                      {a.name}
                    </p>
                    <p className="truncate text-xs text-slate-400">
                      {current?.objective || a.blurb}
                    </p>
                  </div>
                  <div className="flex items-center gap-2">
                    {tasks.length > 0 && (
                      <span className="text-xs text-slate-400">
                        {done}/{tasks.length}
                      </span>
                    )}
                    <TaskBadge status={status} />
                  </div>
                </div>
              );
            })}
          </div>
        </Card>

        <div className="space-y-6">
          <Card>
            <CardHeader
              title="Pending approvals"
              subtitle="Protected actions awaiting a human decision"
              action={<ShieldCheck className="h-4 w-4 text-slate-400" />}
            />
            {pendingApprovals.length === 0 ? (
              <EmptyState
                icon={<ShieldCheck className="h-8 w-8" />}
                title="Nothing waiting on you"
                hint="Approval requests appear here the moment an agent asks."
              />
            ) : (
              <ul className="divide-y divide-slate-100">
                {pendingApprovals.slice(0, 5).map((a) => (
                  <li
                    key={a.id}
                    className="flex items-center gap-3 px-5 py-3 text-sm"
                  >
                    <Badge tone="amber">R{a.tier}</Badge>
                    <span className="min-w-0 flex-1 truncate text-navy-900">
                      {a.tool}
                    </span>
                    <span className="text-xs text-slate-400">
                      {a.agent}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </Card>

          <Card>
            <CardHeader
              title="Recent activity"
              subtitle="Outbound agent messages and inbound replies"
              action={<Inbox className="h-4 w-4 text-slate-400" />}
            />
            {s.interactions.length === 0 ? (
              <EmptyState
                icon={<CircleDot className="h-8 w-8" />}
                title="No agent interactions yet"
              />
            ) : (
              <ul className="divide-y divide-slate-100">
                {s.interactions.slice(-6).reverse().map((i) => (
                  <li key={i.id} className="px-5 py-3 text-sm">
                    <div className="flex items-center gap-2">
                      <Badge tone={i.direction === "outbound" ? "blue" : "green"}>
                        {i.direction === "outbound" ? "Sent" : "Received"}
                      </Badge>
                      <span className="text-xs text-slate-400">
                        {i.source} · {fmtWhen(i.created)}
                      </span>
                    </div>
                    <p className="mt-1 line-clamp-2 text-slate-700">{i.text}</p>
                  </li>
                ))}
              </ul>
            )}
          </Card>

          <Card>
            <CardHeader
              title="Inject demo event"
              subtitle="Simulator mode only — feed the agents a scenario"
            />
            <div className="flex gap-2 p-4">
              <Input
                placeholder='e.g. "Coach A has cancelled"'
                onKeyDown={(e) => {
                  if (e.key === "Enter" && e.currentTarget.value.trim()) {
                    inject.mutate(e.currentTarget.value.trim());
                    e.currentTarget.value = "";
                  }
                }}
              />
            </div>
          </Card>
        </div>
      </div>
    </div>
  );
}
