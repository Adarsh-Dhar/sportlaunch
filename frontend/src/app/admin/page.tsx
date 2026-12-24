"use client";

import { authApi, v1 } from "@/lib/api";
import { RecordTable } from "@/components/records";
import { ErrorState, PageHeader, Skeleton } from "@/components/ui";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";

export default function AdminPage() {
  const me = useQuery({ queryKey: ["me"], queryFn: authApi.me });
  const users = useQuery({ queryKey: ["admin-users"], queryFn: v1.adminUsers, retry: false });
  const tenants = useQuery({ queryKey: ["admin-tenants"], queryFn: v1.adminTenants, retry: false });

  if (me.isLoading) return <Skeleton className="h-72" />;
  const isAdmin = me.data?.role === "admin" || me.data?.tenant_id == null;
  if (!isAdmin) {
    return (
      <div className="mx-auto max-w-3xl p-6">
        <PageHeader title="Administration" />
        <ErrorState error={new Error("Platform admin only")} />
        <p className="mt-3"><Link href="/programmes" className="text-sm text-brand-600 hover:underline">← Programmes</Link></p>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-5xl p-6">
      <PageHeader title="Administration" description="Platform users and tenants." />
      <h2 className="mb-2 text-sm font-semibold text-slate-700">Users</h2>
      {users.isLoading ? <Skeleton className="h-40" /> : users.isError ? <ErrorState error={users.error} /> : (
        <RecordTable
          rows={(users.data ?? []).map((u) => ({ ...u, status: u.role }))}
          columns={["email", "display_name", "role", "tenant_id", "last_login_at"]}
        />
      )}
      <h2 className="mb-2 mt-8 text-sm font-semibold text-slate-700">Tenants</h2>
      {tenants.isLoading ? <Skeleton className="h-32" /> : tenants.isError ? <ErrorState error={tenants.error} /> : (
        <RecordTable rows={tenants.data ?? []} columns={["name", "created"]} />
      )}
      <p className="mt-6"><Link href="/programmes" className="text-sm text-brand-600 hover:underline">← Programmes</Link></p>
    </div>
  );
}
