"use client";

import { v1 } from "@/lib/api";
import { RecordTable, Tabs } from "@/components/records";
import {
  Card, CardContent, ErrorState, PageHeader, Skeleton, StatusBadge,
} from "@/components/ui";
import { useQuery } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";

const CHECK_LABELS: Record<string, string> = {
  risk_assessment: "Risk assessment",
  first_aid_cover: "First aid cover",
  venue_documents: "Venue documents",
  weather: "Weather",
  emergency_plan: "Emergency plan",
  emergency_contacts: "Emergency contacts",
  safeguarding_clearance: "Safeguarding clearance",
  staffing: "Staffing",
};

export default function SafetyPage() {
  const { programmeId: pid } = useParams<{ programmeId: string }>();
  const [tab, setTab] = useState("readiness");
  const q = useQuery({ queryKey: ["safety", pid], queryFn: () => v1.safety(pid), refetchInterval: 20_000 });

  if (q.isLoading) return <Skeleton className="h-72" />;
  if (q.isError) return <ErrorState error={q.error} />;
  const d = q.data!;
  // The checklist payload also carries non-status keys (e.g. staffing_gaps);
  // only string values are check statuses.
  const rawChecklist = d.checklist ?? {};
  const checklist = Object.entries(rawChecklist).filter(
    (e): e is [string, string] => typeof e[1] === "string",
  );
  const staffingGaps = Array.isArray((rawChecklist as Record<string, unknown>).staffing_gaps)
    ? ((rawChecklist as Record<string, unknown>).staffing_gaps as string[])
    : [];
  const missing = d.readiness_plan?.missing ?? [];

  return (
    <div>
      <PageHeader title="Safety & Medical Readiness" description="The backend's safety readiness calculation is the source of truth." />
      <Tabs
        active={tab}
        onChange={setTab}
        tabs={[
          { key: "readiness", label: "Readiness" },
          { key: "risks", label: "Risk assessments", count: d.risk_assessments.length },
          { key: "medical", label: "Medical", count: d.medical_bookings.length + d.medical_credentials.length },
          { key: "incidents", label: "Incidents", count: d.incidents.length },
          { key: "signoffs", label: "Sign-offs", count: d.signoffs.length },
        ]}
      />

      {tab === "readiness" && (
        <div className="space-y-4">
          <Card>
            <CardContent className="p-4">
              <p className="mb-3 text-sm font-semibold text-slate-800">Safety checklist</p>
              <ul className="grid gap-2 sm:grid-cols-2">
                {checklist.map(([check, status]) => (
                  <li key={check} className="flex items-center justify-between rounded-md border border-slate-100 px-3 py-2 text-sm">
                    <span>{CHECK_LABELS[check] ?? check.replace(/_/g, " ")}</span>
                    <StatusBadge status={status} />
                  </li>
                ))}
                {!checklist.length && <li className="text-sm text-slate-400">No tournament yet.</li>}
              </ul>
              {staffingGaps.length > 0 && (
                <div className="mt-3 rounded-md border border-amber-200 bg-amber-50 p-3">
                  <p className="mb-1 text-xs font-semibold text-amber-800">Staffing gaps ({staffingGaps.length})</p>
                  <ul className="max-h-40 space-y-0.5 overflow-y-auto text-xs text-amber-900">
                    {staffingGaps.map((g, i) => <li key={i}>{g}</li>)}
                  </ul>
                </div>
              )}
            </CardContent>
          </Card>
          {missing.length > 0 && (
            <Card className="border-red-200">
              <CardContent className="p-4">
                <p className="mb-2 text-sm font-semibold text-red-700">Blocking issues ({missing.length})</p>
                <ul className="space-y-1 text-xs text-slate-600">
                  {missing.map((m, i) => <li key={i} className="rounded bg-red-50 px-2 py-1">{m}</li>)}
                </ul>
              </CardContent>
            </Card>
          )}
          <Card>
            <CardContent className="p-4">
              <p className="mb-2 text-sm font-semibold text-slate-800">Weather checks</p>
              <RecordTable rows={d.weather_checks} columns={["on_date", "condition", "retrieved_at", "decision"]} emptyTitle="No weather checks" />
            </CardContent>
          </Card>
          <Card>
            <CardContent className="p-4">
              <p className="mb-2 text-sm font-semibold text-slate-800">Emergency contacts & plans</p>
              <RecordTable rows={d.emergency_contacts} columns={["name", "role", "phone", "verified"]} emptyTitle="No emergency contacts" />
            </CardContent>
          </Card>
        </div>
      )}
      {tab === "risks" && <RecordTable rows={d.risk_assessments} columns={["title", "severity", "status", "owner", "hazards"]} emptyTitle="No risk assessments" />}
      {tab === "medical" && (
        <div className="space-y-6">
          <RecordTable rows={d.medical_bookings} columns={["provider", "on_date", "amount", "status", "tournament"]} emptyTitle="No medical bookings" />
          <RecordTable rows={d.medical_credentials} columns={["booking", "provider", "credential", "verified", "expires_at"]} emptyTitle="No credentials" />
          <RecordTable rows={d.medical_quotes} columns={["provider", "on_date", "amount", "status"]} emptyTitle="No quotes" />
        </div>
      )}
      {tab === "incidents" && <RecordTable rows={d.incidents} columns={["title", "severity", "status", "tournament", "reported_at", "resolved_at"]} emptyTitle="No incidents" />}
      {tab === "signoffs" && <RecordTable rows={d.signoffs} columns={["tournament", "event_date", "approved_by", "approved_at", "evidence_reviewed"]} emptyTitle="No sign-offs" />}
    </div>
  );
}
