"use client";

import {
  Bot,
  CircleAlert,
  PauseCircle,
  ShieldQuestion,
} from "lucide-react";

import { Card, CardContent } from "@/components/ui";
import type { AgentStatus } from "@/lib/api";

export default function AgentOverview({
  agents,
}: {
  agents: AgentStatus[];
}) {
  const running = agents.filter(
    (a) => a.status === "running" || (a.running_tasks ?? 0) > 0
  ).length;
  const attention = agents.filter(
    (a) =>
      a.paused ||
      a.status === "failed" ||
      a.status === "blocked" ||
      (a.last_error ?? "") !== ""
  ).length;
  const pendingApprovals = agents.reduce(
    (sum, a) => sum + (a.pending_approvals ?? 0),
    0
  );
  const openQuestions = agents.reduce(
    (sum, a) => sum + (a.open_questions ?? 0),
    0
  );

  const stats = [
    {
      label: "Agents",
      value: agents.length,
      sub: `${running} active`,
      icon: Bot,
    },
    {
      label: "Need attention",
      value: attention,
      sub: "paused, failed or errored",
      icon: CircleAlert,
      alert: attention > 0,
    },
    {
      label: "Pending approvals",
      value: pendingApprovals,
      sub: "across all agents",
      icon: ShieldQuestion,
      alert: pendingApprovals > 0,
    },
    {
      label: "Open questions",
      value: openQuestions,
      sub: "awaiting human answers",
      icon: PauseCircle,
      alert: openQuestions > 0,
    },
  ];

  return (
    <div className="mb-5 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
      {stats.map((s) => {
        const Icon = s.icon;
        return (
          <Card key={s.label}>
            <CardContent className="flex items-center gap-3 p-4">
              <div
                className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-lg ${
                  s.alert
                    ? "bg-amber-50 text-amber-600"
                    : "bg-brand-50 text-brand-600"
                }`}
              >
                <Icon size={17} />
              </div>
              <div className="min-w-0">
                <p className="text-xs font-medium uppercase tracking-wide text-slate-400">
                  {s.label}
                </p>
                <p
                  className={`text-xl font-semibold ${
                    s.alert ? "text-amber-600" : "text-slate-900"
                  }`}
                >
                  {s.value}
                </p>
                <p className="truncate text-xs text-slate-500">{s.sub}</p>
              </div>
            </CardContent>
          </Card>
        );
      })}
    </div>
  );
}
