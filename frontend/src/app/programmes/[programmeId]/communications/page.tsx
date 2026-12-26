"use client";

import { v1, type Rec } from "@/lib/api";
import { RecordTable, Tabs } from "@/components/records";
import {
  Button, Card, CardContent, ErrorState, PageHeader, Select,
  Skeleton, StatusBadge, fmtDate,
} from "@/components/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";

const AGENTS = ["default", "community", "venue", "sponsorship", "tournament", "workforce", "safeguarding", "procurement", "finance", "operations", "impact", "safety"];

export default function CommunicationsPage() {
  const { programmeId: pid } = useParams<{ programmeId: string }>();
  const [tab, setTab] = useState("inbox");
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["comms", pid], queryFn: () => v1.communications(pid), refetchInterval: 15_000 });

  const invalidate = () => qc.invalidateQueries({ queryKey: ["comms", pid] });
  const disconnect = useMutation({ mutationFn: (id: string) => v1.disconnectMail(pid, id), onSuccess: invalidate });
  const retry = useMutation({ mutationFn: (id: string) => v1.retryMail(id), onSuccess: invalidate });
  const reconcile = useMutation({ mutationFn: (id: string) => v1.reconcileMail(id), onSuccess: invalidate });
  const reprocess = useMutation({ mutationFn: (id: string) => v1.reprocessMail(id), onSuccess: invalidate });
  const [routeAgent, setRouteAgent] = useState("venue");
  const [routeAcct, setRouteAcct] = useState("");
  const route = useMutation({
    mutationFn: () => v1.setMailRoute(pid, routeAgent, routeAcct),
    onSuccess: invalidate,
  });

  async function connect() {
    const res = await v1.mailOAuthStart(pid);
    if (res.url) window.location.href = res.url;
  }

  if (q.isLoading) return <Skeleton className="h-72" />;
  if (q.isError) return <ErrorState error={q.error} />;
  const d = q.data!;
  const accountsById = new Map(d.accounts.map((a) => [a.id, a]));

  return (
    <div>
      <PageHeader
        title="Communications Centre"
        description="Connected mailboxes, agent sender routing, outbox, inbox and suppressions."
        actions={<Button size="sm" onClick={connect}>Connect Gmail</Button>}
      />
      <Tabs
        active={tab}
        onChange={setTab}
        tabs={[
          { key: "inbox", label: "Inbox", count: d.inbox.length },
          { key: "outbox", label: "Delivery & outbox", count: d.outbox.length },
          { key: "accounts", label: "Mailboxes", count: d.accounts.length },
          { key: "routes", label: "Agent routes", count: d.routes.length },
          { key: "suppressions", label: "Suppressions", count: d.suppressions.length },
        ]}
      />

      {tab === "accounts" && (
        <div className="space-y-3">
          {d.accounts.map((a) => (
            <Card key={String(a.id)}>
              <CardContent className="flex flex-wrap items-center gap-4 p-4">
                <div className="min-w-0 flex-1">
                  <p className="text-sm font-medium text-slate-900">{String(a.email)}</p>
                  <p className="text-xs text-slate-500">
                    {String(a.display_name || "")} · {String(a.programme_id || "global")} · last sync {fmtDate(a.last_sync_at as string)}
                  </p>
                </div>
                <StatusBadge status={String(a.status)} />
                <span className="text-xs text-slate-400">limit {String(a.daily_limit ?? 200)}/day</span>
                {a.status === "connected" && (
                  <Button size="sm" variant="danger" onClick={() => { if (confirm(`Disconnect ${a.email}? History is kept.`)) disconnect.mutate(String(a.id)); }}>
                    Disconnect
                  </Button>
                )}
              </CardContent>
            </Card>
          ))}
          {!d.accounts.length && <Card><CardContent className="p-6 text-sm text-slate-500">No mailboxes connected. Use “Connect Gmail” to authorise one.</CardContent></Card>}
        </div>
      )}

      {tab === "routes" && (
        <div className="space-y-4">
          <Card><CardContent className="flex flex-wrap items-end gap-2 p-3">
            <Select value={routeAgent} onChange={(e) => setRouteAgent(e.target.value)} aria-label="Agent">
              {AGENTS.map((a) => <option key={a} value={a}>{a}</option>)}
            </Select>
            <Select value={routeAcct} onChange={(e) => setRouteAcct(e.target.value)} aria-label="Mailbox">
              <option value="">Programme default</option>
              {d.accounts.map((a) => <option key={String(a.id)} value={String(a.id)}>{String(a.email)}</option>)}
            </Select>
            <Button size="sm" onClick={() => route.mutate()} disabled={route.isPending}>Set route</Button>
            {route.isError && <span className="text-xs text-red-600">{(route.error as Error).message}</span>}
          </CardContent></Card>
          <RecordTable
            rows={d.routes.map((r) => ({
              ...r,
              email: accountsById.get(r.mail_account_id as string)?.email ?? r.mail_account_id,
            }))}
            columns={["agent", "programme_id", "email"]}
            emptyTitle="No routes"
            emptyHint="Routes decide which connected mailbox each agent sends from."
          />
        </div>
      )}

      {tab === "outbox" && (
        <OutboxTable
          rows={d.outbox}
          accounts={accountsById}
          onRetry={(id) => retry.mutate(id)}
          onReconcile={(id) => reconcile.mutate(id)}
          retryBusy={retry.isPending || reconcile.isPending}
        />
      )}
      {tab === "inbox" && (
        <div className="space-y-2">
          {d.inbox.map((m) => (
            <Card key={String(m.id)}>
              <CardContent className="flex flex-wrap items-center gap-3 p-3">
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-medium text-slate-800">{String(m.subject || "(no subject)")}</p>
                  <p className="text-xs text-slate-500">
                    from {String(m.sender ?? "?")} · {String(m.classification ?? "")} · {fmtDate(m.received_at as string)}
                    {m.correlation ? ` · ${String(m.correlation)}` : ""}
                  </p>
                </div>
                <StatusBadge status={String(m.status)} />
                {["quarantined", "failed"].includes(String(m.status)) && (
                  <Button size="sm" variant="secondary" disabled={reprocess.isPending} onClick={() => reprocess.mutate(String(m.id))}>
                    Reprocess
                  </Button>
                )}
              </CardContent>
            </Card>
          ))}
          {!d.inbox.length && <Card><CardContent className="p-6 text-sm text-slate-500">Inbox is empty.</CardContent></Card>}
        </div>
      )}
      {tab === "suppressions" && (
        <RecordTable rows={d.suppressions} columns={["email", "reason", "source"]} emptyTitle="No suppressions" />
      )}
    </div>
  );
}

function OutboxTable({ rows, accounts, onRetry, onReconcile, retryBusy }: {
  rows: Rec[];
  accounts: Map<unknown, Rec>;
  onRetry: (id: string) => void;
  onReconcile: (id: string) => void;
  retryBusy: boolean;
}) {
  const [open, setOpen] = useState<string | null>(null);
  return (
    <div className="space-y-2">
      {rows.map((o) => {
        const retryable = String(o.status) === "delivery_failed";
        const reconcilable = String(o.status) === "unknown";
        const expanded = open === o.id;
        return (
          <Card key={String(o.id)}>
            <CardContent className="p-3">
              <div className="flex flex-wrap items-center gap-3">
                <button
                  type="button"
                  className="flex min-w-0 flex-1 flex-wrap items-center gap-3 text-left"
                  onClick={() => setOpen(expanded ? null : String(o.id))}
                  aria-expanded={expanded}
                >
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-sm font-medium text-slate-800">{String(o.subject || "(no subject)")}</p>
                    <p className="text-xs text-slate-500">
                      to {String(o.recipient)} · from {String(accounts.get(o.mail_account_id)?.email ?? "?")} · {String(o.attempts ?? 0)} attempts
                    </p>
                  </div>
                  <StatusBadge status={String(o.status)} />
                </button>
                {reconcilable && (
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => onReconcile(String(o.id))}
                    disabled={retryBusy}
                  >
                    Reconcile
                  </Button>
                )}
                {retryable && (
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => onRetry(String(o.id))}
                    disabled={retryBusy}
                  >
                    Retry
                  </Button>
                )}
              </div>
              {expanded && (
                <div className="mt-3 space-y-2 border-t border-slate-100 pt-3 text-xs text-slate-600">
                  {o.last_error != null && <p className="text-red-600">Error: {String(o.last_error)}</p>}
                  {o.provider_message_id != null && <p>Provider ID: {String(o.provider_message_id)}</p>}
                  <pre className="max-h-48 overflow-auto rounded bg-slate-50 p-2 whitespace-pre-wrap">{String(o.body ?? "")}</pre>
                </div>
              )}
            </CardContent>
          </Card>
        );
      })}
      {!rows.length && <Card><CardContent className="p-6 text-sm text-slate-500">Outbox is empty.</CardContent></Card>}
    </div>
  );
}
