import { useMemo, useState } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import { useApp } from "../context";
import { Badge, TaskBadge } from "../components/Badge";
import { Card, CardHeader, EmptyState } from "../components/Card";
import { Input, Select } from "../components/Inputs";
import { PageLoader } from "../components/Spinner";
import { AGENTS } from "../agents";
import { cn } from "../lib/utils";
import { fmtWhen, shortId } from "../lib/utils";
import type { Task } from "../api/types";

const FILTERS = ["all", "active", "blocked", "done"] as const;

export function AgentsPage() {
  const ctx = useApp();
  const [filter, setFilter] = useState<(typeof FILTERS)[number]>("all");
  const [search, setSearch] = useState("");

  const tasks = useMemo(() => {
    let list = ctx.state?.tasks ?? [];
    if (filter === "active")
      list = list.filter((t) =>
        ["in_progress", "retry_wait", "needs_approval", "waiting_input"].includes(t.status),
      );
    if (filter === "blocked")
      list = list.filter((t) => ["blocked", "failed"].includes(t.status));
    if (filter === "done") list = list.filter((t) => t.status === "done");
    if (search) {
      const q = search.toLowerCase();
      list = list.filter(
        (t) =>
          t.objective?.toLowerCase().includes(q) ||
          t.agent?.toLowerCase().includes(q) ||
          t.id.toLowerCase().includes(q),
      );
    }
    return list;
  }, [ctx.state, filter, search]);

  if (!ctx.state) return <PageLoader />;

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-bold text-navy-900">Agents & tasks</h1>
        <p className="text-sm text-slate-500">
          Objectives, live states, dependencies and execution notes
        </p>
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <div className="flex rounded-lg bg-slate-200/60 p-0.5">
          {FILTERS.map((f) => (
            <button
              key={f}
              onClick={() => setFilter(f)}
              className={cn(
                "rounded-md px-3 py-1.5 text-sm font-medium capitalize transition-colors",
                filter === f
                  ? "bg-white text-navy-900 shadow-sm"
                  : "text-slate-500 hover:text-navy-900",
              )}
            >
              {f}
            </button>
          ))}
        </div>
        <Input
          placeholder="Search objective, agent or id…"
          className="max-w-xs"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <span className="text-xs text-slate-400">
          {tasks.length} of {ctx.state.tasks.length} tasks
        </span>
      </div>

      {tasks.length === 0 ? (
        <Card>
          <EmptyState title="No tasks match" hint="Adjust the filter or search." />
        </Card>
      ) : (
        <div className="space-y-3">
          {tasks.map((t) => (
            <TaskRow key={t.id} task={t} />
          ))}
        </div>
      )}
    </div>
  );
}

function TaskRow({ task }: { task: Task }) {
  const [open, setOpen] = useState(false);
  const agent = AGENTS.find((a) => a.id === task.agent);
  const Icon = agent?.icon;
  const notes = (task.notes ?? []).slice(-4).reverse();
  return (
    <Card>
      <button
        className="flex w-full items-center gap-3 px-5 py-4 text-left"
        onClick={() => setOpen((o) => !o)}
      >
        {open ? (
          <ChevronDown className="h-4 w-4 shrink-0 text-slate-400" />
        ) : (
          <ChevronRight className="h-4 w-4 shrink-0 text-slate-400" />
        )}
        {Icon ? (
          <Icon className="h-4 w-4 shrink-0 text-navy-500" />
        ) : (
          <span className="h-4 w-4" />
        )}
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-medium text-navy-900">
            {task.objective || shortId(task.id, 40)}
          </p>
          <p className="text-xs text-slate-400">
            {agent?.name ?? task.agent} · {shortId(task.id)}
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {(task.attempts ?? 0) > 1 && (
            <Badge tone="gray">attempt {task.attempts}</Badge>
          )}
          <TaskBadge status={task.status} />
        </div>
      </button>
      {open && (
        <div className="space-y-3 border-t border-slate-100 px-5 py-4 text-sm">
          {task.summary && (
            <div>
              <p className="text-xs font-semibold tracking-wide text-slate-400 uppercase">
                Latest summary
              </p>
              <p className="mt-1 whitespace-pre-wrap text-slate-700">
                {task.summary}
              </p>
            </div>
          )}
          {task.dependencies?.length ? (
            <div>
              <p className="text-xs font-semibold tracking-wide text-slate-400 uppercase">
                Depends on
              </p>
              <div className="mt-1 flex flex-wrap gap-1.5">
                {task.dependencies.map((d) => (
                  <Badge key={d} tone="blue">
                    {shortId(d, 22)}
                  </Badge>
                ))}
              </div>
            </div>
          ) : null}
          {notes.length > 0 && (
            <div>
              <p className="text-xs font-semibold tracking-wide text-slate-400 uppercase">
                Execution notes
              </p>
              <ul className="mt-1 space-y-1">
                {notes.map((n, i) => (
                  <li
                    key={i}
                    className="rounded-md bg-slate-50 px-3 py-2 font-mono text-xs whitespace-pre-wrap text-slate-600"
                  >
                    {n}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </Card>
  );
}
