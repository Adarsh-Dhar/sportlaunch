"use client";

import Link from "next/link";

import { v1, type Rec } from "@/lib/api";
import { RecordTable, Tabs } from "@/components/records";
import { Badge, Card, CardContent, ErrorState, PageHeader, Skeleton, fmtDate, fmtMoney } from "@/components/ui";
import { useQuery } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";

function isNumeric(v: unknown): v is number {
  return typeof v === "number" && Number.isFinite(v);
}

function isPlainObject(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function formatMetricValue(label: string, v: unknown): string {
  if (isNumeric(v)) {
    if (/cost|amount|budget|revenue|value|inr|price|spent|pledge|money|received/i.test(label)) {
      return fmtMoney(v);
    }
    return v.toLocaleString();
  }
  if (typeof v === "boolean") return v ? "yes" : "no";
  if (v == null) return "—";
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
}

const OUTCOME_METRICS: {
  key: string;
  label: string;
  money?: boolean;
  section: string;
  source: string;
}[] = [
  {
    key: "matches_completed",
    label: "Matches completed",
    section: "delivery",
    source: "Match records with a verified result (result_verification)",
  },
  {
    key: "approved_participants",
    label: "Approved participants",
    section: "reach",
    source: "Participant records marked approved",
  },
  {
    key: "confirmed_bookings",
    label: "Confirmed bookings",
    section: "delivery",
    source: "Booking records with status confirmed",
  },
  {
    key: "money_received",
    label: "Money received",
    money: true,
    section: "financial",
    source: "Sponsor records at stage money_received",
  },
];

const BUDGET_KEYS = ["budget", "committed", "remaining"];

const IMPACT_SECTIONS: { key: string; title: string; blurb: string }[] = [
  {
    key: "reach",
    title: "Community Reach",
    blurb: "People and communities the programme engaged.",
  },
  {
    key: "delivery",
    title: "Sports Delivery",
    blurb: "Matches delivered and venues secured.",
  },
  {
    key: "safety",
    title: "Safety",
    blurb: "Safeguarding and medical assurance for participants.",
  },
  {
    key: "financial",
    title: "Financial Impact",
    blurb: "Budget position and funds received.",
  },
];

const BUDGET_SOURCE = "Budget and commitment records";

function sectionForScalar(key: string): string {
  if (/safety|incident|medical|first_aid|credential|safeguard|checkin|wellbeing|concussion/.test(key)) {
    return "safety";
  }
  if (/budget|cost|amount|money|revenue|spent|pledge|invoice|payment|commit|finance|refund/.test(key)) {
    return "financial";
  }
  if (/participant|attend|reach|community|member|youth|fan|spectator|volunteer/.test(key)) {
    return "reach";
  }
  return "delivery";
}

function OutcomeCard({
  label,
  value,
  money,
  source,
}: {
  label: string;
  value: unknown;
  money?: boolean;
  source?: string;
}) {
  return (
    <Card>
      <CardContent className="p-4">
        <p className="text-xs font-medium uppercase tracking-wide text-slate-400">
          {label}
        </p>
        <p className="mt-1 text-2xl font-semibold text-slate-900">
          {money && isNumeric(value) ? fmtMoney(value) : formatMetricValue(label, value)}
        </p>
        {source && (
          <p className="mt-2 text-[11px] leading-4 text-slate-400">Source: {source}</p>
        )}
      </CardContent>
    </Card>
  );
}

function BudgetBar({ metrics }: { metrics: Record<string, unknown> }) {
  const budget = isNumeric(metrics.budget) ? metrics.budget : null;
  const committed = isNumeric(metrics.committed) ? metrics.committed : null;
  const remaining = isNumeric(metrics.remaining) ? metrics.remaining : null;
  if (budget == null && committed == null && remaining == null) return null;

  const pct =
    budget && budget > 0 && committed != null
      ? Math.min(100, Math.round((committed / budget) * 100))
      : null;

  return (
    <Card>
      <CardContent className="p-4">
        <div className="flex items-baseline justify-between">
          <p className="text-sm font-semibold text-slate-800">Budget position</p>
          {pct != null && (
            <p className="text-xs text-slate-500">{pct}% committed</p>
          )}
        </div>
        {pct != null && (
          <div className="mt-3 h-2 w-full overflow-hidden rounded-full bg-slate-100">
            <div
              className={`h-2 rounded-full transition-all ${pct > 90 ? "bg-red-500" : pct > 70 ? "bg-amber-500" : "bg-emerald-500"}`}
              style={{ width: `${pct}%` }}
            />
          </div>
        )}
        <dl className="mt-3 grid gap-x-6 gap-y-1.5 sm:grid-cols-3">
          {(
            [
              ["budget", "Budget"],
              ["committed", "Committed"],
              ["remaining", "Remaining"],
            ] as const
          ).map(([key, label]) => (
            <div key={key} className="flex items-baseline justify-between gap-2 text-sm">
              <dt className="text-slate-500">{label}</dt>
              <dd className="font-medium text-slate-800">
                {isNumeric(metrics[key]) ? fmtMoney(metrics[key]) : "—"}
              </dd>
            </div>
          ))}
        </dl>
        <p className="mt-3 text-[11px] text-slate-400">Source: {BUDGET_SOURCE}</p>
      </CardContent>
    </Card>
  );
}

function BudgetLines({ lines }: { lines: unknown }) {
  const rows = (Array.isArray(lines) ? lines : [])
    .map((line, index) => {
      if (!isPlainObject(line)) return null;
      const label = String(line.label ?? "Budget line");
      const amount = isNumeric(line.amount) ? line.amount : 0;
      return { key: `${label}-${index}`, label, amount };
    })
    .filter((row): row is { key: string; label: string; amount: number } => row != null);

  if (!rows.length) return null;

  const max = Math.max(...rows.map((row) => row.amount), 1);
  const total = rows.reduce((sum, row) => sum + row.amount, 0);

  return (
    <Card>
      <CardContent className="p-4">
        <div className="flex items-baseline justify-between">
          <p className="text-sm font-semibold text-slate-800">Budget lines</p>
          <p className="text-xs text-slate-500">{fmtMoney(total)} allocated</p>
        </div>
        <div className="mt-3 space-y-2">
          {rows.map((row) => (
            <div key={row.key}>
              <div className="flex items-baseline justify-between gap-3 text-sm">
                <span className="truncate text-slate-600">{row.label}</span>
                <span className="font-medium text-slate-800">{fmtMoney(row.amount)}</span>
              </div>
              <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-slate-100">
                <div
                  className="h-1.5 rounded-full bg-brand-600"
                  style={{ width: `${Math.min(100, (row.amount / max) * 100)}%` }}
                />
              </div>
            </div>
          ))}
        </div>
      </CardContent>
    </Card>
  );
}

function MetricsView({ pid, metrics }: { pid: string; metrics: Record<string, unknown> }) {
  if (typeof metrics.error === "string") {
    return (
      <p className="text-sm text-slate-500">
        Impact metrics are unavailable: {metrics.error}
      </p>
    );
  }

  const known = new Set([
    ...OUTCOME_METRICS.map((m) => m.key),
    ...BUDGET_KEYS,
    "simulated",
    "budget_lines",
    "calculated_at",
  ]);
  const scalars = Object.entries(metrics).filter(
    ([k, v]) => !isPlainObject(v) && !known.has(k)
  );
  const nested = Object.entries(metrics).filter(([, v]) => isPlainObject(v));
  const hasOutcomes = OUTCOME_METRICS.some((m) => metrics[m.key] != null);
  const hasBudgetSignal =
    BUDGET_KEYS.some((key) => isNumeric(metrics[key])) ||
    (Array.isArray(metrics.budget_lines) && metrics.budget_lines.length > 0);
  const simulated = metrics.simulated === true;
  const calculatedAt =
    typeof metrics.calculated_at === "string" ? metrics.calculated_at : null;

  const scalarsBySection: Record<string, [string, unknown][]> = {
    reach: [],
    delivery: [],
    safety: [],
    financial: [],
  };
  for (const entry of scalars) {
    scalarsBySection[sectionForScalar(entry[0])].push(entry);
  }

  if (!hasOutcomes && !hasBudgetSignal && !scalars.length && !nested.length) {
    return <p className="text-sm text-slate-500">No metrics calculated yet.</p>;
  }

  return (
    <div className="space-y-6">
      <div className="flex items-center gap-2">
        <h3 className="text-sm font-semibold text-slate-800">
          Impact by area
        </h3>
        {simulated && (
          <Badge className="bg-amber-50 text-amber-700 ring-amber-600/20">
            simulated data
          </Badge>
        )}
      </div>

      {IMPACT_SECTIONS.map((sec) => {
        const outcomeCards = OUTCOME_METRICS.filter(
          (m) => m.section === sec.key && metrics[m.key] != null
        );
        const scalarCards = scalarsBySection[sec.key] ?? [];
        const showBudget = sec.key === "financial" && hasBudgetSignal;
        const isSafety = sec.key === "safety";

        if (
          !outcomeCards.length &&
          !scalarCards.length &&
          !showBudget &&
          !isSafety
        ) {
          return null;
        }

        return (
          <section key={sec.key}>
            <div className="mb-2">
              <h4 className="text-sm font-semibold text-slate-800">{sec.title}</h4>
              <p className="text-xs text-slate-500">{sec.blurb}</p>
            </div>
            {isSafety && !outcomeCards.length && !scalarCards.length ? (
              <Card>
                <CardContent className="p-4">
                  <p className="text-sm text-slate-600">
                    Safety outcomes are not part of the calculated impact
                    metrics. Safeguarding sign-offs, incident records, medical
                    cover and staff credentials are captured in the{" "}
                    <Link
                      href={`/programmes/${pid}/evidence`}
                      className="font-medium text-blue-600 hover:text-blue-700"
                    >
                      evidence pack
                    </Link>
                    .
                  </p>
                </CardContent>
              </Card>
            ) : (
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                {outcomeCards.map((m) => (
                  <OutcomeCard
                    key={m.key}
                    label={m.label}
                    value={metrics[m.key]}
                    money={m.money}
                    source={m.source}
                  />
                ))}
                {scalarCards.map(([k, v]) => (
                  <OutcomeCard
                    key={k}
                    label={k.replace(/_/g, " ")}
                    value={v}
                    source="Programme records"
                  />
                ))}
              </div>
            )}
            {showBudget && (
              <div className="mt-3 grid gap-3 lg:grid-cols-2">
                <BudgetBar metrics={metrics} />
                <BudgetLines lines={metrics.budget_lines} />
              </div>
            )}
          </section>
        );
      })}

      {nested.length > 0 && (
        <div>
          <h3 className="mb-2 text-sm font-semibold text-slate-800">
            Additional detail
          </h3>
          <div className="grid gap-3 sm:grid-cols-2">
            {nested.map(([k, v]) => (
              <Card key={k}>
                <CardContent className="p-4">
                  <p className="mb-2 text-sm font-semibold capitalize text-slate-800">
                    {k.replace(/_/g, " ")}
                  </p>
                  <dl className="grid gap-x-6 gap-y-1.5 sm:grid-cols-2">
                    {Object.entries(v as Record<string, unknown>).map(([sk, sv]) => (
                      <div key={sk} className="flex items-baseline justify-between gap-2 text-sm">
                        <dt className="truncate text-slate-500">{sk.replace(/_/g, " ")}</dt>
                        <dd className="font-medium text-slate-800">{formatMetricValue(sk, sv)}</dd>
                      </div>
                    ))}
                  </dl>
                </CardContent>
              </Card>
            ))}
          </div>
        </div>
      )}

      <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2">
        <p className="text-xs text-slate-500">
          Provenance: calculated{calculatedAt ? ` ${fmtDate(calculatedAt)}` : ""} from verified programme records
          {simulated ? " (simulated environment)" : ""}.
        </p>
        <Link
          href={`/programmes/${pid}/evidence`}
          className="text-xs font-medium text-blue-600 hover:text-blue-700"
        >
          View evidence pack →
        </Link>
      </div>

      <details className="rounded-lg border border-slate-200 p-3">
        <summary className="cursor-pointer text-sm font-medium text-slate-600">
          Raw metrics JSON
        </summary>
        <pre className="mt-3 max-h-96 overflow-auto rounded-md bg-slate-50 p-3 text-xs text-slate-700">
          {JSON.stringify(metrics, null, 2)}
        </pre>
      </details>
    </div>
  );
}

function ReportCard({ r }: { r: Rec }) {
  const hasMetrics = isPlainObject(r.metrics);
  const simulated = r.simulated === true || (hasMetrics && (r.metrics as Rec).simulated === true);
  return (
    <Card>
      <CardContent className="p-4">
        <div className="flex items-start justify-between gap-2">
          <p className="text-sm font-medium text-slate-900">
            {String(r.title ?? r.id)}
          </p>
          {simulated && (
            <Badge className="shrink-0 bg-amber-50 text-amber-700 ring-amber-600/20">
              simulated
            </Badge>
          )}
        </div>
        <p className="mt-1 whitespace-pre-wrap text-xs text-slate-600">
          {String(r.text ?? r.content ?? "")}
        </p>
        <p className="mt-2 text-xs text-slate-400">
          {fmtDate(r.created as string)}
          {hasMetrics && " · embeds verified metrics snapshot"}
          {r.evidence_id ? ` · evidence ${String(r.evidence_id)}` : ""}
        </p>
      </CardContent>
    </Card>
  );
}

export default function ReportsPage() {
  const { programmeId: pid } = useParams<{ programmeId: string }>();
  const [tab, setTab] = useState("reports");
  const q = useQuery({ queryKey: ["impact", pid], queryFn: () => v1.impact(pid), refetchInterval: 30_000 });

  if (q.isLoading) return <Skeleton className="h-72" />;
  if (q.isError) return <ErrorState error={q.error} />;
  const d = q.data!;
  const metrics = isPlainObject(d.metrics) ? d.metrics : {};
  const reports = [...d.reports, ...d.impact_reports];

  return (
    <div>
      <PageHeader
        title="Community Impact"
        description="Calculated outcomes from verified programme records."
        actions={
          <Link
            href={`/programmes/${pid}/evidence`}
            className="text-sm font-medium text-blue-600 hover:text-blue-700"
          >
            Evidence pack →
          </Link>
        }
      />
      <Tabs
        active={tab}
        onChange={setTab}
        tabs={[
          { key: "reports", label: "Reports", count: reports.length },
          { key: "metrics", label: "Impact metrics" },
        ]}
      />
      {tab === "reports" && (
        <div className="space-y-3">
          {reports.map((r: Rec, i: number) => (
            <ReportCard key={String(r.id ?? i)} r={r} />
          ))}
          {!reports.length && <RecordTable rows={[]} emptyTitle="No reports yet" emptyHint="The Impact agent generates reports from verified outcomes." />}
        </div>
      )}
      {tab === "metrics" && (
        <Card>
          <CardContent className="p-5">
            <MetricsView pid={pid} metrics={metrics} />
          </CardContent>
        </Card>
      )}
    </div>
  );
}
