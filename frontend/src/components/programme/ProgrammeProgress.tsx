"use client";

import Link from "next/link";

import {
  ClipboardCheck,
  FileText,
  Hammer,
  Radio,
  ShieldCheck,
} from "lucide-react";

import { Card } from "@/components/ui";
import type { Overview } from "@/lib/api";

type Stage = {
  label: string;
  icon: typeof ClipboardCheck;
  value: string;
  sub: string;
  href: string;
  attention?: boolean;
  progress?: number;
};

export default function ProgrammeProgress({
  pid,
  overview,
}: {
  pid: string;
  overview: Overview;
}) {
  const tasks = overview.tasks ?? {};
  const total = Object.values(tasks).reduce((a, b) => a + b, 0);
  const done = tasks.done ?? 0;
  const running = tasks.running ?? 0;
  const blocked = tasks.blocked ?? 0;
  const waiting = tasks.waiting ?? 0;
  const pendingHuman =
    (overview.pending_approvals ?? 0) +
    (overview.pending_questions ?? 0);
  const activityCount = overview.recent_activity?.length ?? 0;
  const pct = total ? Math.round((done / total) * 100) : 0;

  const stages: Stage[] = [
    {
      label: "Plan",
      icon: ClipboardCheck,
      value: `${total}`,
      sub: `${blocked} blocked · ${waiting} waiting tasks`,
      href: `/programmes/${pid}/tasks`,
    },
    {
      label: "Prepare",
      icon: Hammer,
      value: `${done}/${total}`,
      sub: `${pct}% of agent tasks complete`,
      href: `/programmes/${pid}/tasks`,
      progress: pct,
    },
    {
      label: "Verify",
      icon: ShieldCheck,
      value: `${pendingHuman}`,
      sub:
        pendingHuman > 0
          ? "awaiting human decision"
          : "nothing awaiting you",
      href: `/programmes/${pid}/approvals`,
      attention: pendingHuman > 0,
    },
    {
      label: "Operate",
      icon: Radio,
      value: `${overview.matches ?? 0}`,
      sub: `${running} tasks running · ${overview.teams ?? 0} teams`,
      href: `/programmes/${pid}/matchday`,
    },
    {
      label: "Report",
      icon: FileText,
      value: `${activityCount}`,
      sub: "signals in recent activity",
      href: `/programmes/${pid}/reports`,
    },
  ];

  return (
    <section aria-label="Programme activity indicators">
      <p className="mb-2 text-xs text-slate-400">
        Live record and task signals — not lifecycle completion percentages.
      </p>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
        {stages.map((s) => {
          const Icon = s.icon;
          return (
            <Link key={s.label} href={s.href} className="block">
              <Card className="h-full transition-shadow hover:shadow-md">
                <div className="flex items-start justify-between p-4">
                  <div className="min-w-0">
                    <p className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-slate-400">
                      <Icon size={13} />
                      {s.label}
                    </p>
                    <p
                      className={`mt-1 text-2xl font-semibold ${
                        s.attention ? "text-amber-600" : "text-slate-900"
                      }`}
                    >
                      {s.value}
                    </p>
                    <p className="mt-0.5 truncate text-xs text-slate-500">
                      {s.sub}
                    </p>
                  </div>
                  {s.attention && (
                    <span className="mt-1 h-2 w-2 shrink-0 rounded-full bg-amber-500" />
                  )}
                </div>
                {s.progress != null && (
                  <div
                    className="h-1 w-full bg-slate-100"
                    role="progressbar"
                    aria-label={`${s.label} task completion`}
                    aria-valuemin={0}
                    aria-valuemax={100}
                    aria-valuenow={s.progress}
                  >
                    <div
                      className="h-1 bg-brand-600 transition-all"
                      style={{ width: `${s.progress}%` }}
                    />
                  </div>
                )}
              </Card>
            </Link>
          );
        })}
      </div>
    </section>
  );
}
