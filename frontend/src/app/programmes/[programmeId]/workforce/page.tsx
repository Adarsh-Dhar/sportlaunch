"use client";

import { v1, type MatrixMatch, type StaffingNeed } from "@/lib/api";
import { RecordTable, Tabs } from "@/components/records";
import {
  Card, CardContent, ErrorState, PageHeader, Skeleton, StatusBadge,
} from "@/components/ui";
import { useQuery } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";

export default function WorkforcePage() {
  const { programmeId: pid } = useParams<{ programmeId: string }>();
  const [tab, setTab] = useState("matrix");
  const q = useQuery({ queryKey: ["workforce", pid], queryFn: () => v1.workforce(pid), refetchInterval: 15_000 });

  if (q.isLoading) return <Skeleton className="h-72" />;
  if (q.isError) return <ErrorState error={q.error} />;
  const d = q.data!;
  const needs: StaffingNeed[] = d.gaps?.needs ?? [];
  const gapList = needs.filter((n) => n.deficit > 0);
  const matrixMatches: MatrixMatch[] = d.matrix?.matches ?? [];
  const roles = [...new Set(matrixMatches.flatMap((m) => Object.keys(m.required_roles ?? {})))];

  return (
    <div>
      <PageHeader
        title="Workforce & Volunteers"
        description={`${d.assignments.length} assignments · ${gapList.length} staffing gaps`}
      />
      <Tabs
        active={tab}
        onChange={setTab}
        tabs={[
          { key: "matrix", label: "Staffing matrix" },
          { key: "directory", label: "Staff directory", count: d.staff.length },
          { key: "credentials", label: "Qualifications", count: d.credentials.length },
          { key: "assignments", label: "Assignments", count: d.assignments.length },
          { key: "availability", label: "Availability", count: d.availability_requests.length },
        ]}
      />

      {tab === "matrix" && (
        <div className="space-y-4">
          {gapList.length ? (
            <Card className="border-amber-200">
              <CardContent className="p-4">
                <p className="mb-2 text-sm font-semibold text-amber-800">Open staffing gaps ({gapList.length})</p>
                <ul className="max-h-80 space-y-1 overflow-y-auto text-xs text-slate-600">
                  {gapList.map((n, i) => (
                    <li key={i} className="rounded bg-amber-50 px-2 py-1">
                      {n.date} · {n.role.replace(/_/g, " ")}: need {n.needed}, covered {n.covered_by.length}
                      {n.candidates?.length ? ` — candidates: ${n.candidates.slice(0, 3).map((c) => c.name).join(", ")}` : ""}
                    </li>
                  ))}
                </ul>
              </CardContent>
            </Card>
          ) : (
            <Card><CardContent className="p-4"><StatusBadge status="verified" /> <span className="ml-2 text-sm text-slate-600">All match-day roles covered.</span></CardContent></Card>
          )}

          {matrixMatches.length > 0 && roles.length > 0 && (
            <Card>
              <CardContent className="p-0">
                <div className="overflow-x-auto">
                  <table className="w-full text-xs">
                    <thead className="border-b border-slate-200 bg-slate-50/60">
                      <tr>
                        <th className="px-3 py-2 text-left font-semibold uppercase text-slate-500">Match</th>
                        <th className="px-3 py-2 text-left font-semibold uppercase text-slate-500">Date</th>
                        {roles.map((r) => (
                          <th key={r} className="px-3 py-2 text-center font-semibold uppercase text-slate-500">{r.replace(/_/g, " ")}</th>
                        ))}
                        <th className="px-3 py-2 text-left font-semibold uppercase text-slate-500">Status</th>
                      </tr>
                    </thead>
                    <tbody>
                      {matrixMatches.map((m) => {
                        const req = m.required_roles ?? {};
                        const asg = m.assigned ?? {};
                        const complete = Object.entries(req).every(([r, n]) => (asg[r]?.length ?? 0) >= n);
                        return (
                          <tr key={m.match_id} className="border-b border-slate-100 last:border-0">
                            <td className="px-3 py-2 text-slate-700">
                              <span className="font-medium">{m.team_a} vs {m.team_b}</span>
                              <span className="ml-1 font-mono text-[10px] text-slate-400">{m.match_id}</span>
                            </td>
                            <td className="px-3 py-2 text-slate-500">{m.date}</td>
                            {roles.map((r) => {
                              const need = req[r] ?? 0;
                              const have = asg[r]?.length ?? 0;
                              if (!need) return <td key={r} className="px-3 py-2 text-center text-slate-300">—</td>;
                              const ok = have >= need;
                              return (
                                <td key={r} className={`px-3 py-2 text-center font-medium ${ok ? "text-emerald-700" : have > 0 ? "text-amber-600" : "text-red-600"}`}>
                                  {have}/{need}
                                </td>
                              );
                            })}
                            <td className="px-3 py-2">{complete ? <StatusBadge status="verified" /> : <StatusBadge status="blocked" />}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </CardContent>
            </Card>
          )}
        </div>
      )}
      {tab === "directory" && <RecordTable rows={d.staff} columns={["name", "role", "phone", "email", "status"]} emptyTitle="No staff" />}
      {tab === "credentials" && <RecordTable rows={d.credentials} columns={["contact", "qualification", "role", "verified", "expires_at"]} emptyTitle="No credentials" />}
      {tab === "assignments" && <RecordTable rows={d.assignments} columns={["contact", "match", "date", "role", "status"]} emptyTitle="No assignments" />}
      {tab === "availability" && <RecordTable rows={d.availability_requests} columns={["contact", "date", "role", "status", "response"]} emptyTitle="No availability requests" />}
    </div>
  );
}
