"use client";

import { v1, type Rec } from "@/lib/api";
import { RecordTable, Tabs } from "@/components/records";
import { ActionDrawer, type RowAction } from "@/components/actions";
import {
  Button, Card, CardContent, ErrorState, Input, PageHeader, Skeleton, fmtMoney,
} from "@/components/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";

type Kind = "budget" | "obligations" | "commitments" | "invoices";

export default function FinancePage() {
  const { programmeId: pid } = useParams<{ programmeId: string }>();
  const [tab, setTab] = useState<Kind>("budget");
  const [selected, setSelected] = useState<Rec | null>(null);
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["finance", pid], queryFn: () => v1.finance(pid), refetchInterval: 20_000 });
  const procurement = useQuery({ queryKey: ["procurement", pid], queryFn: () => v1.procurement(pid), refetchInterval: 30_000 });

  const [form, setForm] = useState({ label: "", amount: "", supplier: "", source_type: "", source_id: "" });
  const submit = useMutation({
    mutationFn: () => {
      const amount = Number(form.amount);
      if (tab === "budget") return v1.createBudgetLine(pid, form.label, amount);
      if (tab === "obligations") return v1.createObligation(pid, form.label, amount);
      if (tab === "commitments") return v1.createCommitment(pid, form.label, amount, form.source_type, form.source_id);
      return v1.createInvoice(pid, form.supplier, amount);
    },
    onSuccess: () => {
      setForm({ label: "", amount: "", supplier: "", source_type: "", source_id: "" });
      qc.invalidateQueries({ queryKey: ["finance", pid] });
    },
  });

  if (q.isLoading) return <Skeleton className="h-72" />;
  if (q.isError) return <ErrorState error={q.error} />;
  const d = q.data!;
  const s = d.summary ?? {};
  const orders = [...(procurement.data?.orders ?? []), ...(procurement.data?.purchase_orders ?? [])];

  const tabs = [
    { key: "budget", label: "Budget", count: d.budget_lines.length },
    { key: "obligations", label: "Obligations", count: d.obligations.length },
    { key: "commitments", label: "Commitments", count: d.commitments.length },
    { key: "invoices", label: "Invoices", count: d.invoices.length },
  ];

  const invoiceActions: RowAction[] = [
    {
      key: "pay", label: "Record payment",
      fields: [{ name: "amount", label: "Amount", type: "number", required: true, defaultValue: Number(selected?.amount ?? 0) || "" }],
      run: (v, r) => v1.payInvoice(pid, String(r.id), Number(v.amount)),
      hint: "Executes the payment — approval-gated.",
      disabled: (r) => r.paid === true || r.status === "paid",
    },
    {
      key: "reconcile", label: "Reconcile to order",
      fields: [{
        name: "order_id", label: "Order id", type: "select", required: true,
        options: orders.map((o) => String(o.id ?? "")).filter(Boolean),
      }],
      run: (v, r) => v1.reconcileInvoice(pid, String(r.id), v.order_id ?? ""),
      disabled: () => !orders.length,
      hint: orders.length ? undefined : "No orders to reconcile against yet.",
    },
  ];

  const canSubmit = tab === "invoices" ? !!form.supplier.trim() && !!form.amount : !!form.label.trim() && !!form.amount;

  return (
    <div>
      <PageHeader title="Finance & Budget" description="Budget lines, obligations, commitments and invoices — all figures from backend records." />
      <div className="mb-5 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {[
          ["Programme budget", fmtMoney(d.programme_budget ?? null)],
          ["Allocated (lines)", fmtMoney(s.budget ?? null)],
          ["Committed", fmtMoney(s.committed ?? null)],
          ["Remaining", fmtMoney(s.remaining ?? null)],
        ].map(([k, v]) => (
          <Card key={k}><CardContent className="p-4">
            <p className="text-xs font-medium uppercase text-slate-400">{k}</p>
            <p className="mt-1 text-2xl font-semibold">{v}</p>
          </CardContent></Card>
        ))}
      </div>
      {s.error && <ErrorState error={new Error(s.error)} className="mb-4" />}

      <Tabs active={tab} onChange={(k) => setTab(k as Kind)} tabs={tabs} />

      <Card className="mb-4"><CardContent className="flex flex-wrap items-end gap-2 p-3">
        {tab !== "invoices" ? (
          <Input className="w-64" placeholder={tab === "budget" ? "Budget line label" : tab === "obligations" ? "Obligation label" : "Commitment label"}
            value={form.label} onChange={(e) => setForm({ ...form, label: e.target.value })} />
        ) : (
          <Input className="w-56" placeholder="Supplier" value={form.supplier}
            onChange={(e) => setForm({ ...form, supplier: e.target.value })} />
        )}
        <Input className="w-32" type="number" min={0} placeholder="Amount" value={form.amount}
          onChange={(e) => setForm({ ...form, amount: e.target.value })} />
        {tab === "commitments" && (
          <>
            <Input className="w-36" placeholder="Source type" value={form.source_type}
              onChange={(e) => setForm({ ...form, source_type: e.target.value })} />
            <Input className="w-40" placeholder="Source id" value={form.source_id}
              onChange={(e) => setForm({ ...form, source_id: e.target.value })} />
          </>
        )}
        <Button size="sm" disabled={!canSubmit || submit.isPending} onClick={() => submit.mutate()}>
          {submit.isPending ? "Working…" : "Add"}
        </Button>
        {submit.isError && <span className="text-xs text-red-600">{(submit.error as Error).message}</span>}
        {submit.isSuccess && <span className="text-xs text-emerald-700">Added.</span>}
      </CardContent></Card>

      {tab === "budget" && <RecordTable rows={d.budget_lines} columns={["label", "amount"]} emptyTitle="No budget lines" emptyHint="Add a budget line above so agents can commit spend." />}
      {tab === "obligations" && <RecordTable rows={d.obligations} columns={["label", "amount", "source_type", "source_id", "status"]} emptyTitle="No obligations" />}
      {tab === "commitments" && <RecordTable rows={d.commitments} columns={["label", "amount", "source_type", "source_id", "status"]} emptyTitle="No commitments" />}
      {tab === "invoices" && (
        <RecordTable rows={d.invoices} columns={["supplier", "amount", "paid", "due_date"]}
          onRowClick={setSelected} emptyTitle="No invoices" />
      )}

      <ActionDrawer
        key={String(selected?.id ?? "none")}
        row={selected}
        title={selected ? `Invoice · ${String(selected.supplier ?? selected.id)}` : undefined}
        actions={invoiceActions}
        onClose={() => setSelected(null)}
        onDone={() => qc.invalidateQueries({ queryKey: ["finance", pid] })}
      />
    </div>
  );
}
