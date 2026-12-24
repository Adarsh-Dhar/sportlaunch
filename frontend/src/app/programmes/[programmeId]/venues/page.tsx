"use client";

import { v1, type Rec } from "@/lib/api";
import { RecordTable, Tabs } from "@/components/records";
import { ActionDrawer, type RowAction } from "@/components/actions";
import {
  Button, Card, CardContent, ErrorState, Input, PageHeader, Select, Skeleton,
} from "@/components/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";

export default function VenuesPage() {
  const { programmeId: pid } = useParams<{ programmeId: string }>();
  const [tab, setTab] = useState("venues");
  const [selected, setSelected] = useState<{ kind: "venue" | "booking"; row: Rec } | null>(null);
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["venues", pid], queryFn: () => v1.venues(pid), refetchInterval: 15_000 });
  const contacts = useQuery({ queryKey: ["contacts", pid], queryFn: () => v1.contacts(pid), refetchInterval: 30_000 });

  const [venueForm, setVenueForm] = useState({ name: "", contact_id: "", city: "", capacity: "" });
  const createVenue = useMutation({
    mutationFn: () => v1.createVenue(pid, {
      name: venueForm.name, contact_id: venueForm.contact_id, city: venueForm.city,
      capacity: venueForm.capacity ? Number(venueForm.capacity) : undefined,
    }),
    onSuccess: () => {
      setVenueForm({ name: "", contact_id: "", city: "", capacity: "" });
      qc.invalidateQueries({ queryKey: ["venues", pid] });
    },
  });

  if (q.isLoading) return <Skeleton className="h-72" />;
  if (q.isError) return <ErrorState error={q.error} />;
  const d = q.data!;
  const venueContacts = (contacts.data ?? []).filter((c) => c.category === "venue" || c.role !== "guardian");

  const venueActions: RowAction[] = [
    {
      key: "quote-request", label: "Request quote",
      fields: [{ name: "on_date", label: "Date needed", type: "date", required: true }],
      run: (v, r) => v1.venueQuoteRequest(pid, String(r.id), v.on_date ?? ""),
      hint: "Sends a quote request to the venue contact (approval-gated).",
    },
    {
      key: "record-quote", label: "Record quote",
      fields: [
        { name: "amount", label: "Amount", type: "number", required: true },
        { name: "evidence_id", label: "Evidence (inbound reply) id", required: true },
      ],
      run: (v, r) => v1.recordVenueQuote(pid, String(r.id), Number(v.amount), v.evidence_id ?? ""),
    },
    {
      key: "request-booking", label: "Request booking",
      fields: [
        { name: "on_date", label: "Date", type: "date", required: true },
        { name: "amount", label: "Amount", type: "number", required: true },
        { name: "tournament", label: "Tournament (optional)" },
      ],
      run: (v, r) => v1.requestVenueBooking(pid, String(r.id), v.on_date ?? "", Number(v.amount), v.tournament ?? ""),
      hint: "Commits budget — held for human approval.",
    },
    {
      key: "update", label: "Update details",
      fields: [
        { name: "name", label: "Name" },
        { name: "city", label: "City" },
        { name: "capacity", label: "Capacity", type: "number" },
        { name: "contact_id", label: "Contact id" },
      ],
      run: (v, r) => v1.updateVenue(pid, String(r.id), {
        ...(v.name ? { name: v.name } : {}),
        ...(v.city ? { city: v.city } : {}),
        ...(v.capacity ? { capacity: Number(v.capacity) } : {}),
        ...(v.contact_id ? { contact_id: v.contact_id } : {}),
      }),
    },
  ];

  const bookingActions: RowAction[] = [
    {
      key: "confirm", label: "Confirm booking",
      fields: [{ name: "evidence_id", label: "Confirmation evidence id", required: true }],
      run: (v, r) => v1.confirmBooking(pid, String(r.id), v.evidence_id ?? ""),
      disabled: (r) => r.status === "confirmed" || r.status === "cancelled",
    },
    {
      key: "cancel", label: "Cancel booking",
      fields: [{ name: "reason", label: "Reason", type: "textarea", required: true }],
      run: (v, r) => v1.cancelBooking(pid, String(r.id), v.reason ?? ""),
      disabled: (r) => r.status === "cancelled",
    },
  ];

  const drawer = selected && (
    <ActionDrawer
      key={`${selected.kind}-${String(selected.row.id)}`}
      row={selected.row}
      title={selected.kind === "venue" ? `Venue · ${String(selected.row.name ?? selected.row.id)}` : `Booking · ${String(selected.row.id)}`}
      actions={selected.kind === "venue" ? venueActions : bookingActions}
      onClose={() => setSelected(null)}
      onDone={() => qc.invalidateQueries({ queryKey: ["venues", pid] })}
    />
  );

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
        <div className="space-y-4">
          <Card><CardContent className="flex flex-wrap items-end gap-2 p-3">
            <Input className="w-48" placeholder="Venue name" value={venueForm.name}
              onChange={(e) => setVenueForm({ ...venueForm, name: e.target.value })} />
            <Select value={venueForm.contact_id} onChange={(e) => setVenueForm({ ...venueForm, contact_id: e.target.value })} aria-label="Venue contact">
              <option value="">Contact…</option>
              {venueContacts.map((c) => <option key={String(c.id)} value={String(c.id)}>{String(c.name ?? c.id)}</option>)}
            </Select>
            <Input className="w-36" placeholder="City" value={venueForm.city}
              onChange={(e) => setVenueForm({ ...venueForm, city: e.target.value })} />
            <Input className="w-28" placeholder="Capacity" type="number" value={venueForm.capacity}
              onChange={(e) => setVenueForm({ ...venueForm, capacity: e.target.value })} />
            <Button size="sm" disabled={!venueForm.name.trim() || !venueForm.contact_id || createVenue.isPending}
              onClick={() => createVenue.mutate()}>Add venue</Button>
            {createVenue.isError && <span className="text-xs text-red-600">{(createVenue.error as Error).message}</span>}
          </CardContent></Card>
          <RecordTable
            rows={d.venues}
            columns={["name", "city", "contact", "capacity", "quote", "sports", "status"]}
            onRowClick={(row) => setSelected({ kind: "venue", row })}
            emptyTitle="No venues"
            emptyHint="Add a venue above or let the Venue agent discover grounds and collect quotes."
          />
        </div>
      )}
      {tab === "bookings" && (
        <RecordTable
          rows={d.bookings}
          columns={["venue", "dates", "amount", "status", "confirmed", "tournament"]}
          onRowClick={(row) => setSelected({ kind: "booking", row })}
          emptyTitle="No bookings"
          emptyHint="Bookings are confirmed by human-approved venue commitments."
        />
      )}
      {drawer}
    </div>
  );
}
