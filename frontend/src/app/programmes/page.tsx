"use client";

import { authApi, v1, type Programme, type User } from "@/lib/api";
import {
  Button, Card, CardContent, EmptyState, ErrorState, Input, PageHeader, Skeleton, StatusBadge,
} from "@/components/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

export default function ProgrammesPage() {
  const router = useRouter();
  const qc = useQueryClient();
  const [goal, setGoal] = useState("");
  const [budget, setBudget] = useState("1000000");
  const [live, setLive] = useState(false);

  const me = useQuery({ queryKey: ["me"], queryFn: authApi.me });
  const programmes = useQuery({ queryKey: ["programmes"], queryFn: v1.programmes });

  const create = useMutation({
    mutationFn: () => v1.createProgramme(goal, Number(budget) || 0, live),
    onSuccess: () => {
      setGoal("");
      qc.invalidateQueries({ queryKey: ["programmes"] });
    },
  });

  if (me.isLoading || programmes.isLoading) {
    return <div className="mx-auto max-w-5xl p-6"><Skeleton className="h-8 w-48" /><Skeleton className="mt-4 h-40 w-full" /></div>;
  }
  if (me.isError) return <div className="mx-auto max-w-5xl p-6"><ErrorState error={me.error} /></div>;

  const user = me.data as User;

  return (
    <div className="mx-auto max-w-5xl p-6">
      <PageHeader
        title="Programmes"
        description={`Signed in as ${user.email} (${user.role})`}
        actions={
          <>
            <Link href="/admin">
              <Button variant="secondary" size="sm">Admin</Button>
            </Link>
            <Button
              variant="secondary"
              size="sm"
              onClick={async () => {
                await authApi.logout();
                router.replace("/login");
              }}
            >
              Sign out
            </Button>
          </>
        }
      />

      <Card className="mb-6">
        <CardContent className="p-4">
          <h2 className="mb-3 text-sm font-semibold text-slate-900">New programme</h2>
          <form
            className="flex flex-wrap items-end gap-3"
            onSubmit={(e) => {
              e.preventDefault();
              if (goal.trim()) create.mutate();
            }}
          >
            <div className="min-w-64 flex-1">
              <label className="mb-1 block text-xs font-medium text-slate-500">Goal</label>
              <Input
                placeholder="e.g. Organise one Under-16 football tournament in Mumbai"
                value={goal}
                onChange={(e) => setGoal(e.target.value)}
              />
            </div>
            <div className="w-32">
              <label className="mb-1 block text-xs font-medium text-slate-500">Budget</label>
              <Input type="number" value={budget} onChange={(e) => setBudget(e.target.value)} />
            </div>
            <label className="flex items-center gap-2 pb-2 text-sm text-slate-600">
              <input type="checkbox" checked={live} onChange={(e) => setLive(e.target.checked)} />
              Live mode
            </label>
            <Button type="submit" disabled={create.isPending || !goal.trim()}>
              {create.isPending ? "Starting…" : "Start programme"}
            </Button>
          </form>
          {create.isError && <ErrorState error={create.error} className="mt-3" />}
          {create.isSuccess && (
            <p className="mt-3 text-sm text-emerald-700">Programme creation started — the Programme Director is planning.</p>
          )}
        </CardContent>
      </Card>

      {programmes.isError ? (
        <ErrorState error={programmes.error} />
      ) : !programmes.data?.length ? (
        <Card><EmptyState title="No programmes yet" hint="Create a programme above to get started." /></Card>
      ) : (
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {programmes.data.map((p: Programme) => (
            <Link key={p.id} href={`/programmes/${p.id}/overview`}>
              <Card className="h-full transition-shadow hover:shadow-md">
                <CardContent className="p-4">
                  <div className="mb-2 flex items-start justify-between gap-2">
                    <span className="font-mono text-xs text-slate-400">{p.id}</span>
                    <StatusBadge status={p.mode ?? "demo"} />
                  </div>
                  <p className="line-clamp-3 text-sm font-medium text-slate-800">{p.goal || "Untitled programme"}</p>
                  <p className="mt-2 text-xs text-slate-500">
                    Budget {p.budget != null ? `$${Number(p.budget).toLocaleString()}` : "—"}
                  </p>
                </CardContent>
              </Card>
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}
