import { cn } from "../lib/utils";
import type { TaskStatus } from "../api/types";

type Tone = "green" | "amber" | "red" | "blue" | "gray" | "navy";

const TONES: Record<Tone, string> = {
  green: "bg-pitch-100 text-pitch-700 ring-pitch-300",
  amber: "bg-amberl-100 text-amberl-700 ring-amberl-300",
  red: "bg-flare-100 text-flare-700 ring-flare-300",
  blue: "bg-navy-50 text-navy-600 ring-navy-200",
  gray: "bg-slate-100 text-slate-600 ring-slate-200",
  navy: "bg-navy-900 text-white ring-navy-800",
};

const TASK_TONES: Record<TaskStatus, Tone> = {
  done: "green",
  in_progress: "blue",
  pending: "gray",
  blocked: "red",
  failed: "red",
  needs_approval: "amber",
  retry_wait: "amber",
  waiting_input: "amber",
};

export function Badge({
  tone = "gray",
  children,
  className,
}: {
  tone?: Tone;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset whitespace-nowrap",
        TONES[tone],
        className,
      )}
    >
      {children}
    </span>
  );
}

export function TaskBadge({ status }: { status: TaskStatus }) {
  return <Badge tone={TASK_TONES[status] ?? "gray"}>{status.replace(/_/g, " ")}</Badge>;
}

export function ModeBadge({ mode }: { mode?: string }) {
  const live = mode === "live";
  return (
    <Badge tone={live ? "red" : "navy"}>
      {live ? "Live mode" : "Simulator"}
    </Badge>
  );
}
