import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "lucide-react";
import { mailApi } from "../api/endpoints";
import { useApp } from "../context";
import { Badge } from "../components/Badge";
import { Card, CardHeader, EmptyState } from "../components/Card";
import { ConfirmButton } from "../components/ConfirmButton";
import { Button, Select } from "../components/Inputs";
import { PageLoader } from "../components/Spinner";
import { shortId, titleize } from "../lib/utils";
import type {
  InboxMessage,
  MailAccount,
  MailState,
  OutboxMessage,
} from "../api/types";

const TABS = ["mailboxes", "routing", "outbox", "inbox", "suppressions"] as const;
type Tab = (typeof TABS)[number];

export function CommsPage() {
  const ctx = useApp();
  const qc = useQueryClient();
  const [tab, setTab] = useState<Tab>("mailboxes");
  const refresh = () => qc.invalidateQueries({ queryKey: ["mail"] });

  const mail = useQuery({
    queryKey: ["mail", ctx.selected],
    queryFn: () => mailApi.state(ctx.selected),
    enabled: !!ctx.selected,
    refetchInterval: 6_000,
  });

  if (mail.isLoading) return <PageLoader />;
  if (mail.isError)
    return (
      <Card className="p-6 text-sm text-flare-700">
        {mail.error instanceof Error ? mail.error.message : "Failed to load mail"}
      </Card>
    );

  const m = mail.data!;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-navy-900">Communications</h1>
          <p className="text-sm text-slate-500">
            Gmail fleet, agent sender routing, delivery and replies
          </p>
        </div>
        <Button
          variant="secondary"
          onClick={() => mailApi.oauthStart(ctx.selected)}
        >
          <Link className="h-4 w-4" /> Connect Gmail account
        </Button>
      </div>

      <div className="flex flex-wrap gap-1 rounded-lg bg-slate-200/60 p-1">
        {TABS.map((t) => (
          <button
            key={t}
            onClick={() => setTab(t)}
            className={
              "rounded-md px-3 py-1.5 text-sm font-medium capitalize transition-colors " +
              (tab === t
                ? "bg-white text-navy-900 shadow-sm"
                : "text-slate-500 hover:text-navy-900")
            }
          >
            {t === "suppressions" ? "suppressions" : t}
          </button>
        ))}
      </div>

      {tab === "mailboxes" && <Mailboxes m={m.accounts} onChange={refresh} />}
      {tab === "routing" && <Routing m={m} onChange={refresh} />}
      {tab === "outbox" && <Outbox outbox={m.outbox} accounts={m.accounts} onChange={refresh} />}
      {tab === "inbox" && <InboxTab inbox={m.inbox} onChange={refresh} />}
      {tab === "suppressions" && (
        <Card>
          <CardHeader title="Suppressions" subtitle="Addresses that must not be mailed" />
          {m.suppressions.length === 0 ? (
            <EmptyState title="No suppressions" />
          ) : (
            <ul className="divide-y divide-slate-100">
              {m.suppressions.map((s) => (
                <li key={s.id} className="flex items-center gap-3 px-5 py-2.5 text-sm">
                  <span className="flex-1 text-navy-900">{s.email}</span>
                  <span className="text-xs text-slate-400">{s.reason}</span>
                </li>
              ))}
            </ul>
          )}
        </Card>
      )}
    </div>
  );
}

function statusTone(status: string) {
  if (["connected", "sent", "processed"].includes(status)) return "green" as const;
  if (["pending", "queued", "quarantined", "unknown"].includes(status)) return "amber" as const;
  if (["delivery_failed", "failed", "disconnected"].includes(status)) return "red" as const;
  return "gray" as const;
}

function Mailboxes({ m, onChange }: { m: MailAccount[]; onChange: () => void }) {
  return (
    <Card>
      <CardHeader title="Mailboxes" subtitle="Connected Gmail sender accounts" />
      {m.length === 0 ? (
        <EmptyState title="No mailboxes connected" hint="Use Connect Gmail account above." />
      ) : (
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-slate-100 text-left text-xs tracking-wide text-slate-400 uppercase">
              <th className="px-5 py-2 font-medium">Email</th>
              <th className="px-5 py-2 font-medium">Display name</th>
              <th className="px-5 py-2 font-medium">Status</th>
              <th className="px-5 py-2 font-medium">Scope</th>
              <th className="px-5 py-2 font-medium">Last sync</th>
              <th className="px-5 py-2" />
            </tr>
          </thead>
          <tbody>
            {m.map((a) => (
              <tr key={a.id} className="border-b border-slate-50">
                <td className="px-5 py-2.5 font-medium text-navy-900">{a.email}</td>
                <td className="px-5 py-2.5 text-slate-600">{a.display_name}</td>
                <td className="px-5 py-2.5">
                  <Badge tone={statusTone(a.status)}>{a.status}</Badge>
                </td>
                <td className="px-5 py-2.5 text-slate-500">
                  {a.programme_id ? shortId(a.programme_id, 18) : "global"}
                </td>
                <td className="px-5 py-2.5 text-xs text-slate-400">
                  {a.last_sync_at || "—"}
                </td>
                <td className="px-5 py-2.5 text-right">
                  {a.status === "connected" && (
                    <ConfirmButton
                      variant="danger"
                      confirmTitle={`Disconnect ${a.email}?`}
                      confirmBody="Message history is kept; the account just stops sending."
                      onConfirm={async () => {
                        await mailApi.disconnect(
                          a.programme_id ?? "",
                          a.id,
                        );
                        onChange();
                      }}
                    >
                      Disconnect
                    </ConfirmButton>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  );
}

function Routing({
  m,
  onChange,
}: {
  m: MailState;
  onChange: () => void;
}) {
  const [agent, setAgent] = useState("");
  const [accountId, setAccountId] = useState("");
  return (
    <div className="grid gap-6 lg:grid-cols-2">
      <Card>
        <CardHeader title="Agent sender routing" subtitle="Which mailbox each agent sends from" />
        {m.routes.length === 0 ? (
          <EmptyState title="No routes configured" />
        ) : (
          <ul className="divide-y divide-slate-100">
            {m.routes.map((r) => (
              <li key={`${r.agent}-${r.mail_account_id}`} className="flex items-center gap-3 px-5 py-2.5 text-sm">
                <Badge tone="navy">{r.agent}</Badge>
                <span className="flex-1 text-slate-600">
                  {r.email || shortId(r.mail_account_id)}
                </span>
                <span className="text-xs text-slate-400">
                  {r.programme_id ? shortId(r.programme_id, 14) : "global"}
                </span>
              </li>
            ))}
          </ul>
        )}
      </Card>
      <Card>
        <CardHeader title="Set a route" subtitle="Point an agent at a mailbox" />
        <form
          className="space-y-3 p-5"
          onSubmit={async (e) => {
            e.preventDefault();
            await mailApi.route(
              m.accounts.find((a) => a.id === accountId)?.programme_id ?? "",
              agent,
              accountId,
            );
            setAgent("");
            setAccountId("");
            onChange();
          }}
        >
          <Select value={agent} onChange={(e) => setAgent(e.target.value)} required>
            <option value="">Choose agent…</option>
            {["community","venue","sponsorship","tournament","workforce","safeguarding","procurement","finance","operations","impact","safety"].map((a) => (
              <option key={a} value={a}>{titleize(a)}</option>
            ))}
          </Select>
          <Select value={accountId} onChange={(e) => setAccountId(e.target.value)} required>
            <option value="">Choose mailbox…</option>
            {m.accounts.map((a) => (
              <option key={a.id} value={a.id}>
                {a.email}
              </option>
            ))}
          </Select>
          <Button disabled={!agent || !accountId}>Save route</Button>
        </form>
      </Card>
    </div>
  );
}

function Outbox({
  outbox,
  accounts,
  onChange,
}: {
  outbox: OutboxMessage[];
  accounts: MailAccount[];
  onChange: () => void;
}) {
  return (
    <Card>
      <CardHeader title="Outbox" subtitle="Every outbound message and its delivery state" />
      {outbox.length === 0 ? (
        <EmptyState title="Nothing sent yet" />
      ) : (
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-slate-100 text-left text-xs tracking-wide text-slate-400 uppercase">
              <th className="px-5 py-2 font-medium">To</th>
              <th className="px-5 py-2 font-medium">Subject</th>
              <th className="px-5 py-2 font-medium">Status</th>
              <th className="px-5 py-2 font-medium">Sender</th>
              <th className="px-5 py-2 font-medium">Attempts</th>
              <th className="px-5 py-2" />
            </tr>
          </thead>
          <tbody>
            {outbox.slice(0, 100).map((o) => (
              <tr key={o.id} className="border-b border-slate-50">
                <td className="px-5 py-2.5 text-navy-900">{o.recipient}</td>
                <td className="max-w-xs truncate px-5 py-2.5 text-slate-600">{o.subject}</td>
                <td className="px-5 py-2.5">
                  <Badge tone={statusTone(o.status)}>{o.status.replace(/_/g, " ")}</Badge>
                </td>
                <td className="px-5 py-2.5 text-slate-500">
                  {accounts.find((a) => a.id === o.mail_account_id)?.email ?? "—"}
                </td>
                <td className="px-5 py-2.5 text-slate-500">{o.attempts}</td>
                <td className="px-5 py-2.5 text-right">
                  {["delivery_failed", "unknown"].includes(o.status) && (
                    <Button
                      variant="secondary"
                      className="h-8 px-3 text-xs"
                      onClick={async () => {
                        await mailApi.retry(o.id);
                        onChange();
                      }}
                    >
                      Retry
                    </Button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  );
}

function InboxTab({
  inbox,
  onChange,
}: {
  inbox: InboxMessage[];
  onChange: () => void;
}) {
  return (
    <Card>
      <CardHeader title="Inbox" subtitle="Received replies and their classification" />
      {inbox.length === 0 ? (
        <EmptyState title="Inbox is empty" />
      ) : (
        <ul className="divide-y divide-slate-100">
          {inbox.slice(0, 60).map((i) => (
            <li key={i.id} className="px-5 py-3 text-sm">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium text-navy-900">{i.sender}</span>
                <Badge tone={statusTone(i.status)}>{i.status}</Badge>
                <Badge tone="blue">{i.classification}</Badge>
                <span className="ml-auto text-xs text-slate-400">{i.subject}</span>
              </div>
              {["quarantined", "failed"].includes(i.status) && (
                <div className="mt-2">
                  <Button
                    variant="secondary"
                    className="h-8 px-3 text-xs"
                    onClick={async () => {
                      await mailApi.reprocess(i.id);
                      onChange();
                    }}
                  >
                    Reprocess
                  </Button>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
