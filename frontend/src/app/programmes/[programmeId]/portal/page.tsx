"use client";

import { v1, type Rec } from "@/lib/api";
import { Button, Card, CardContent, EmptyState, ErrorState, Input, PageHeader, Skeleton, StatusBadge } from "@/components/ui";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";

export default function PortalAdminPage() {
  const { programmeId: pid } = useParams<{ programmeId: string }>();
  const [tref, setTref] = useState("");
  const [token, setToken] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  const tournaments = useQuery({ queryKey: ["tournament", pid], queryFn: () => v1.tournament(pid) });

  const enable = useMutation({
    mutationFn: () => v1.portalToken(pid, tref || name),
    onSuccess: (r) => setToken(r.public_token),
  });
  const rotate = useMutation({
    mutationFn: () => v1.rotatePortalToken(pid, tref || name),
    onSuccess: (r) => { setToken(r.public_token); setCopied(false); },
  });
  const revoke = useMutation({
    mutationFn: () => v1.revokePortalToken(pid, tref || name),
    onSuccess: () => { setToken(null); setCopied(false); },
  });

  if (tournaments.isLoading) return <Skeleton className="h-72" />;
  if (tournaments.isError) return <ErrorState error={tournaments.error} />;
  const t = tournaments.data;
  const rec = (t?.tournament ?? null) as Rec | null;
  const name = String(rec?.name ?? rec?.canonical_name ?? t?.tournament_ref ?? "");
  const publicToken = String(rec?.public_token ?? "");
  const link = token ?? (publicToken || null);

  return (
    <div className="max-w-2xl space-y-5">
      <PageHeader title="Tournament Portal" description="Generate a shareable, read-only public link for the tournament. Only verified scores and public venue details are exposed." />

      <Card><CardContent className="space-y-3 p-4">
        <p className="text-sm font-semibold text-slate-800">Tournament</p>
        {name ? (
          <div className="flex items-center gap-2 text-sm text-slate-700">
            <span>{name}</span>
            {publicToken ? <StatusBadge status="live" /> : <StatusBadge status="idle" />}
          </div>
        ) : (
          <EmptyState title="No tournament yet" hint="Create teams and fixtures first." />
        )}
        <div className="flex flex-wrap items-center gap-2">
          <Input className="w-72" placeholder="Tournament id or name" value={tref || name}
            onChange={(e) => setTref(e.target.value)} />
          {publicToken ? (
            <Button onClick={() => rotate.mutate()} disabled={rotate.isPending}>
              {rotate.isPending ? "Rotating…" : "Rotate token"}
            </Button>
          ) : (
            <Button onClick={() => enable.mutate()} disabled={!tref && !name || enable.isPending}>
              {enable.isPending ? "Enabling…" : "Enable public link"}
            </Button>
          )}
          {publicToken && (
            <Button variant="danger" onClick={() => revoke.mutate()}>Revoke link</Button>
          )}
        </div>
        {enable.isError && <p className="text-xs text-red-600">{(enable.error as Error).message}</p>}
        {rotate.isError && <p className="text-xs text-red-600">{(rotate.error as Error).message}</p>}
        {revoke.isError && <p className="text-xs text-red-600">{(revoke.error as Error).message}</p>}
      </CardContent></Card>

      {link && (
        <Card><CardContent className="space-y-2 p-4">
          <p className="text-sm font-semibold text-slate-800">Public link</p>
          <div className="flex items-center gap-2">
            <code className="flex-1 truncate rounded bg-slate-100 px-2 py-1.5 text-xs">
              {typeof window !== "undefined" ? `${window.location.origin}/portal/${link}` : `/portal/${link}`}
            </code>
            <Button size="sm" variant="secondary" onClick={async () => {
              const url = `${window.location.origin}/portal/${link}`;
              await navigator.clipboard.writeText(url);
              setCopied(true);
            }}>{copied ? "Copied" : "Copy"}</Button>
          </div>
          <p className="text-xs text-slate-400">
            Anyone with this link can view fixtures, standings and verified scores. No personal data is exposed. Rotating or revoking the token invalidates the old link.
          </p>
        </CardContent></Card>
      )}
    </div>
  );
}
