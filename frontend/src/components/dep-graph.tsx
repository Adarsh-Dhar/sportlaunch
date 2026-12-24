"use client";

import { useMemo } from "react";
import Link from "next/link";
import type { Task } from "@/lib/api";

const STATUS_COLOR: Record<string, string> = {
  done: "#10b981",
  running: "#3b82f6",
  pending: "#94a3b8",
  waiting: "#f59e0b",
  needs_approval: "#f97316",
  blocked: "#ef4444",
  failed: "#dc2626",
  cancelled: "#64748b",
  retry_wait: "#a855f7",
};

const NODE_W = 190;
const NODE_H = 44;
const COL_GAP = 90;
const ROW_GAP = 18;

export function DependencyGraph({ tasks, programmeId }: { tasks: Task[]; programmeId: string }) {
  const layout = useMemo(() => {
    const ids = new Set(tasks.map((t) => t.id));
    const byId = new Map(tasks.map((t) => [t.id, t]));
    const depth = new Map<string, number>();
    const visiting = new Set<string>();
    const compute = (id: string): number => {
      if (depth.has(id)) return depth.get(id)!;
      if (visiting.has(id)) return 0;
      visiting.add(id);
      const t = byId.get(id);
      const deps = [...(t?.depends_on ?? []), ...(t?.soft_depends_on ?? [])].filter((d) => ids.has(d));
      const d = deps.length ? Math.max(...deps.map(compute)) + 1 : 0;
      visiting.delete(id);
      depth.set(id, d);
      return d;
    };
    tasks.forEach((t) => compute(t.id));

    const columns = new Map<number, Task[]>();
    for (const t of tasks) {
      const d = depth.get(t.id) ?? 0;
      columns.set(d, [...(columns.get(d) ?? []), t]);
    }
    const nodes = new Map<string, { x: number; y: number; task: Task }>();
    let maxRows = 0;
    for (const [d, col] of columns) {
      maxRows = Math.max(maxRows, col.length);
      col.forEach((task, i) => {
        nodes.set(task.id, { x: d * (NODE_W + COL_GAP), y: i * (NODE_H + ROW_GAP), task });
      });
    }
    // centre each column vertically
    for (const [, col] of columns) {
      const offset = ((maxRows - col.length) * (NODE_H + ROW_GAP)) / 2;
      col.forEach((task) => {
        const n = nodes.get(task.id)!;
        nodes.set(task.id, { ...n, y: n.y + offset });
      });
    }
    const edges: { from: string; to: string; soft: boolean }[] = [];
    for (const t of tasks) {
      for (const dep of t.depends_on ?? []) if (ids.has(dep)) edges.push({ from: dep, to: t.id, soft: false });
      for (const dep of t.soft_depends_on ?? []) if (ids.has(dep)) edges.push({ from: dep, to: t.id, soft: true });
    }
    const maxDepth = Math.max(0, ...[...columns.keys()]);
    const width = (maxDepth + 1) * (NODE_W + COL_GAP) - COL_GAP + 20;
    const height = maxRows * (NODE_H + ROW_GAP) - ROW_GAP + 20;
    return { nodes, edges, width, height };
  }, [tasks]);

  if (!tasks.length) return null;

  return (
    <div className="overflow-auto rounded-lg border border-slate-200 bg-slate-50/50">
      <svg width={layout.width} height={layout.height} className="block"
           data-testid="dependency-graph" role="img" aria-label="Task dependency graph">
        {layout.edges.map((e, i) => {
          const a = layout.nodes.get(e.from);
          const b = layout.nodes.get(e.to);
          if (!a || !b) return null;
          const x1 = a.x + NODE_W, y1 = a.y + NODE_H / 2;
          const x2 = b.x, y2 = b.y + NODE_H / 2;
          const mx = (x1 + x2) / 2;
          return (
            <path
              key={i}
              d={`M ${x1} ${y1} C ${mx} ${y1}, ${mx} ${y2}, ${x2} ${y2}`}
              fill="none"
              stroke={e.soft ? "#cbd5e1" : "#94a3b8"}
              strokeWidth={1.5}
              strokeDasharray={e.soft ? "5 4" : undefined}
            />
          );
        })}
        {[...layout.nodes.values()].map(({ x, y, task }) => (
          <g key={task.id}>
            <Link href={`/programmes/${programmeId}/tasks/${task.id}`}>
              <rect
                x={x} y={y} width={NODE_W} height={NODE_H} rx={8}
                fill="white" stroke={STATUS_COLOR[task.status ?? ""] ?? "#cbd5e1"} strokeWidth={2}
                className="cursor-pointer hover:opacity-80"
              />
              <text x={x + 10} y={y + 18} fontSize={11} fontWeight={600} fill="#334155" fontFamily="monospace">
                {task.id.length > 24 ? task.id.slice(0, 22) + "…" : task.id}
              </text>
              <text x={x + 10} y={y + 34} fontSize={10} fill="#64748b">
                {(task.agent ?? "?").replace(/_/g, " ")} · {(task.status ?? "?").replace(/_/g, " ")}
              </text>
            </Link>
          </g>
        ))}
      </svg>
      <div className="flex items-center gap-4 border-t border-slate-200 bg-white px-4 py-2 text-[11px] text-slate-500">
        <span><span className="mr-1 inline-block h-0.5 w-6 bg-slate-400 align-middle" />hard dependency</span>
        <span><span className="mr-1 inline-block h-0.5 w-6 border-t-2 border-dashed border-slate-300 align-middle" />soft dependency</span>
        <span className="ml-auto">{tasks.length} tasks · click a node for detail</span>
      </div>
    </div>
  );
}
