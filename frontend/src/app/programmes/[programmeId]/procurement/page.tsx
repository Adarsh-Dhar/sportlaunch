"use client";

import { v1 } from "@/lib/api";
import { RecordTable, Tabs } from "@/components/records";
import { ErrorState, PageHeader, Skeleton } from "@/components/ui";
import { useQuery } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";

export default function ProcurementPage() {
  const { programmeId: pid } = useParams<{ programmeId: string }>();
  const [tab, setTab] = useState("orders");
  const q = useQuery({ queryKey: ["procurement", pid], queryFn: () => v1.procurement(pid), refetchInterval: 20_000 });

  if (q.isLoading) return <Skeleton className="h-72" />;
  if (q.isError) return <ErrorState error={q.error} />;
  const d = q.data!;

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
