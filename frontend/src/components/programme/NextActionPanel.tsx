"use client";

import Link from "next/link";

import { ArrowRight, CheckCircle2 } from "lucide-react";

import { Button, Card, CardContent } from "@/components/ui";
import type { Overview } from "@/lib/api";

type NextAction = {
  title: string;
  detail: string;
  href: string;
  cta: string;
  tone: "attention" | "ok";
};

export default function NextActionPanel({
  pid,
  overview,
}: {
  pid: string;
  overview: Overview;
}) {
  const tasks = overview.tasks ?? {};
  const blocked = tasks.blocked ?? 0;
  const approvals = overview.pending_approvals ?? 0;
  const questions = overview.pending_questions ?? 0;
  const safetyReady = overview.safety?.readiness?.startsWith("ready");
  const hasSafetyChecks =
    Object.keys(overview.safety?.checks ?? {}).length > 0;

  let action: NextAction;

  if (approvals > 0) {
    action = {
      title: `${approvals} approval${approvals === 1 ? "" : "s"} waiting for your decision`,
      detail:
        "Agents are paused until a human approves or rejects each request.",
      href: `/programmes/${pid}/approvals`,
      cta: "Review approvals",
      tone: "attention",
    };
  } else if (questions > 0) {
    action = {
      title: `${questions} open question${questions === 1 ? "" : "s"} need answers`,
      detail:
        "Agents asked for human input — answers unblock dependent tasks.",
      href: `/programmes/${pid}/approvals`,
      cta: "Answer questions",
      tone: "attention",
    };
  } else if (blocked > 0) {
    action = {
      title: `${blocked} task${blocked === 1 ? "" : "s"} blocked`,
      detail:
        "Review blocked tasks to see which dependencies or approvals are holding them up.",
      href: `/programmes/${pid}/tasks`,
      cta: "Inspect tasks",
      tone: "attention",
    };
  } else if (hasSafetyChecks && !safetyReady) {
    action = {
      title: "Safety readiness is not green",
      detail:
        overview.safety?.readiness ??
        "Mandatory safety checks are failing — resolve them before matchday.",
      href: `/programmes/${pid}/safety`,
      cta: "Open safety",
      tone: "attention",
    };
  } else if (!overview.running) {
    action = {
      title: "Agents are not running",
      detail:
        "Use “Resume agents” in the top bar to restart autonomous execution.",
      href: `/programmes/${pid}/agents`,
      cta: "View agents",
      tone: "attention",
    };
  } else {
    action = {
      title: "Programme on track",
      detail:
        "No approvals, questions, blocked tasks or safety gaps need attention right now.",
      href: `/programmes/${pid}/matchday`,
      cta: "Open control tower",
      tone: "ok",
    };
  }

  return (
    <Card
      className={
        action.tone === "attention"
          ? "border-amber-200 bg-amber-50/40"
          : "border-emerald-200 bg-emerald-50/40"
      }
    >
      <CardContent className="flex flex-col gap-3 p-4 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex min-w-0 items-start gap-3">
          {action.tone === "ok" ? (
            <CheckCircle2 className="mt-0.5 h-5 w-5 shrink-0 text-emerald-600" />
          ) : (
            <span className="mt-1.5 h-2.5 w-2.5 shrink-0 rounded-full bg-amber-500" />
          )}
          <div className="min-w-0">
            <p className="text-xs font-semibold uppercase tracking-wide text-slate-400">
              Recommended next action
            </p>
            <p className="mt-0.5 text-sm font-semibold text-slate-900">
              {action.title}
            </p>
            <p className="mt-0.5 text-xs text-slate-500">
              {action.detail}
            </p>
          </div>
        </div>
        <Link href={action.href} className="shrink-0">
          <Button size="sm" variant={action.tone === "attention" ? "primary" : "secondary"}>
            {action.cta}
            <ArrowRight size={14} />
          </Button>
        </Link>
      </CardContent>
    </Card>
  );
}
