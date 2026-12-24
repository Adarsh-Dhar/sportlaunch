import { useState } from "react";
import { useApp } from "../context";
import { Badge } from "../components/Badge";
import { Card, CardHeader, EmptyState } from "../components/Card";
import { Input } from "../components/Inputs";
import { PageLoader } from "../components/Spinner";
import { fmtWhen, shortId } from "../lib/utils";

export function AuditPage() {
  const ctx = useApp();
  const [search, setSearch] = useState("");
  if (!ctx.state) return <PageLoader />;

  let entries = ctx.state.audit.slice().reverse();
  if (search) {
    const q = search.toLowerCase();
    entries = entries.filter(
      (e) =>
        e.agent?.toLowerCase().includes(q) ||
        e.tool?.toLowerCase().includes(q) ||
        e.result?.status?.toLowerCase().includes(q),
    );
  }

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-bold text-navy-900">Audit log</h1>
        <p className="text-sm text-slate-500">
          Every tool call the agents made, newest first
        </p>
      </div>

      <Input
        className="max-w-xs"
        placeholder="Filter by agent, tool or status…"
        value={search}
        onChange={(e) => setSearch(e.target.value)}
      />

      <Card>
        <CardHeader title="Tool executions" subtitle={`${entries.length} entries`} />
        {entries.length === 0 ? (
          <EmptyState title="No audit entries match" />
        ) : (
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-slate-100 text-left text-xs tracking-wide text-slate-400 uppercase">
                <th className="px-5 py-2 font-medium">Time</th>
                <th className="px-5 py-2 font-medium">Agent</th>
                <th className="px-5 py-2 font-medium">Tool</th>
                <th className="px-5 py-2 font-medium">Result</th>
                <th className="px-5 py-2 font-medium">Detail</th>
              </tr>
            </thead>
            <tbody>
              {entries.slice(0, 200).map((e) => {
                const tone =
                  e.result?.status === "ok"
                    ? "green"
                    : e.result?.status === "needs_approval"
                      ? "amber"
                      : "red";
                return (
                  <tr key={e.id} className="border-b border-slate-50">
                    <td className="px-5 py-2 text-xs whitespace-nowrap text-slate-400">
                      {fmtWhen(e.created)}
                    </td>
                    <td className="px-5 py-2 text-navy-900">{e.agent}</td>
                    <td className="px-5 py-2 font-mono text-xs text-slate-600">
                      {e.tool}
                    </td>
                    <td className="px-5 py-2">
                      <Badge tone={tone}>{e.result?.status}</Badge>
                    </td>
                    <td className="max-w-sm truncate px-5 py-2 font-mono text-xs text-slate-400">
                      {e.result?.error
                        ? e.result.error
                        : `${shortId(e.id, 10)} · ${JSON.stringify(e.result ?? {}).slice(0, 60)}`}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </Card>
    </div>
  );
}
