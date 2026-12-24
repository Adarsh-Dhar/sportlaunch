"use client";

import { v1 } from "@/lib/api";
import { RecordTable, Tabs } from "@/components/records";
import {
  Button, Card, CardContent, ErrorState, Input, PageHeader, Select, Skeleton,
} from "@/components/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";

type Kind = "quote" | "order" | "po";

export default function ProcurementPage() {
  const { programmeId: pid } = useParams<{ programmeId: string }>();
  const [tab, setTab] = useState("orders");
  const [kind, setKind] = useState<Kind>("order");
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["procurement", pid], queryFn: () => v1.procurement(pid), refetchInterval: 20_000 });
  const contacts = useQuery({ queryKey: ["contacts", pid], queryFn: () => v1.contacts(pid), refetchInterval: 30_000 });

  const [form, setForm] = useState({ contact_id: "", supplier: "", items: "", amount: "" });
  const submit = useMutation({
    mutationFn: () => {
      if (kind === "quote") return v1.requestSupplierQuote(pid, form.contact_id, form.items);
      if (kind === "order") return v1.placeOrder(pid, form.supplier, form.items, Number(form.amount));
      return v1.createPurchaseOrder(pid, form.supplier, form.items, Number(form.amount));
    },
    onSuccess: () => {
      setForm({ contact_id: "", supplier: "", items: "", amount: "" });
      qc.invalidateQueries({ queryKey: ["procurement", pid] });
      qc.invalidateQueries({ queryKey: ["finance", pid] });
    },
  });

  if (q.isLoading) return <Skeleton className="h-72" />;
  if (q.isError) return <ErrorState error={q.error} />;
  const d = q.data!;
  const supplierContacts = contacts.data ?? [];

  const canSubmit = kind === "quote"
    ? !!form.contact_id && !!form.items.trim()
    : !!form.supplier.trim() && !!form.items.trim() && !!form.amount;

  return (
    <div>
      <PageHeader title="Procurement" description="Supplier orders and deliveries linked to financial obligations." />
      <Tabs
        active={tab}
        onChange={setTab}
        tabs={[
          { key: "orders", label: "Orders", count: d.orders.length + d.purchase_orders.length },
          { key: "suppliers", label: "Suppliers", count: d.suppliers.length },
          { key: "quotes", label: "Quotes", count: d.quotes.length },
          { key: "deliveries", label: "Deliveries", count: d.deliveries.length },
        ]}
      />

      <Card className="mb-4"><CardContent className="flex flex-wrap items-end gap-2 p-3">
        <Select value={kind} onChange={(e) => setKind(e.target.value as Kind)} aria-label="Action">
          <option value="quote">Request supplier quote</option>
          <option value="order">Place order</option>
          <option value="po">Create purchase order</option>
        </Select>
        {kind === "quote" ? (
          <Select value={form.contact_id} onChange={(e) => setForm({ ...form, contact_id: e.target.value })} aria-label="Supplier contact">
            <option value="">Supplier contact…</option>
            {supplierContacts.map((c) => <option key={String(c.id)} value={String(c.id)}>{String(c.name ?? c.id)}</option>)}
          </Select>
        ) : (
          <Input className="w-48" placeholder="Supplier" value={form.supplier}
            onChange={(e) => setForm({ ...form, supplier: e.target.value })} />
        )}
        <Input className="w-64" placeholder="Items" value={form.items}
          onChange={(e) => setForm({ ...form, items: e.target.value })} />
        {kind !== "quote" && (
          <Input className="w-32" type="number" min={0} placeholder="Amount" value={form.amount}
            onChange={(e) => setForm({ ...form, amount: e.target.value })} />
        )}
        <Button size="sm" disabled={!canSubmit || submit.isPending} onClick={() => submit.mutate()}>
          {submit.isPending ? "Working…" : "Submit"}
        </Button>
        {submit.isError && <span className="text-xs text-red-600">{(submit.error as Error).message}</span>}
        {submit.isSuccess && <span className="text-xs text-emerald-700">Submitted.</span>}
      </CardContent></Card>

      {tab === "orders" && (
        <div className="space-y-6">
          <RecordTable rows={d.orders} columns={["supplier", "items", "amount", "status", "obligation"]} emptyTitle="No orders" />
          <RecordTable rows={d.purchase_orders} columns={["supplier", "items", "amount", "status", "delivery"]} emptyTitle="No purchase orders" />
        </div>
      )}
      {tab === "suppliers" && <RecordTable rows={d.suppliers} columns={["name", "category", "city", "stage", "contact"]} emptyTitle="No suppliers" />}
      {tab === "quotes" && <RecordTable rows={d.quotes} columns={["supplier", "items", "amount", "status"]} emptyTitle="No quotes" />}
      {tab === "deliveries" && <RecordTable rows={d.deliveries} columns={["order", "status", "eta", "received_at"]} emptyTitle="No deliveries" />}
    </div>
  );
}
