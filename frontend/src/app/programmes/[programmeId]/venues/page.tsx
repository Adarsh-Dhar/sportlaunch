"use client";

import { v1 } from "@/lib/api";
import { RecordTable, Tabs } from "@/components/records";
import { ErrorState, PageHeader, Skeleton } from "@/components/ui";
import { useQuery } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";

export default function VenuesPage() {
  const { programmeId: pid } = useParams<{ programmeId: string }>();
  const [tab, setTab] = useState("venues");
  const q = useQuery({ queryKey: ["venues", pid], queryFn: () => v1.venues(pid), refetchInterval: 15_000 });

  if (q.isLoading) return <Skeleton className="h-72" />;
  if (q.isError) return <ErrorState error={q.error} />;
  const d = q.data!;

  return (
    <div>
      <PageHeader title="Venues & Bookings" description="Grounds, quotations and confirmed bookings." />
      <Tabs
        active={tab}
        onChange={setTab}
        tabs={[
          { key: "venues", label: "Venues", count: d.venues.length },
          { key: "bookings", label: "Bookings", count: d.bookings.length },
        ]}
      />
      {tab === "venues" && (
        <RecordTable
          rows={d.venues}
          columns={["name", "city", "contact", "capacity", "quote", "sports", "status"]}
          emptyTitle="No venues"
          emptyHint="The Venue agent discovers grounds and collects quotes."
        />
      )}
      {tab === "bookings" && (
        <RecordTable
          rows={d.bookings}
          columns={["venue", "dates", "amount", "status", "confirmed", "tournament"]}
          emptyTitle="No bookings"
          emptyHint="Bookings are confirmed by human-approved venue commitments."
        />
      )}
    </div>
  );
}
