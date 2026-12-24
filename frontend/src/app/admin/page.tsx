"use client";

import { authApi, v1 } from "@/lib/api";
import { RecordTable } from "@/components/records";
import { Button, ErrorState, PageHeader, Skeleton, Table, THead, Th, Td } from "@/components/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";

export default function AdminPage() {
  const qc = useQueryClient();
  const me = useQuery({ queryKey: ["me"], queryFn: authApi.me });
  const users = useQuery({ queryKey: ["admin-users"], queryFn: v1.adminUsers, retry: false });
  const tenants = useQuery({ queryKey: ["admin-tenants"], queryFn: v1.adminTenants, retry: false });

  const caps = useMutation({
    mutationFn: ({ uid, capabilities }: { uid: string; capabilities: string[] }) =>
      v1.setUserCapabilities(uid, capabilities),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["admin-users"] }),
  });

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

  const toggleSafeguarding = (u: Record<string, unknown>) => {
    const uid = String(u.id);
    const current = Array.isArray(u.capabilities) ? (u.capabilities as string[]) : [];
    const next = current.includes("safeguarding")
      ? current.filter((c) => c !== "safeguarding")
      : [...current, "safeguarding"];
    caps.mutate({ uid, capabilities: next });
  };

  return (
    <div className="mx-auto max-w-5xl p-6">
      <PageHeader title="Administration" description="Platform users, capabilities and tenants." />
      <h2 className="mb-2 text-sm font-semibold text-slate-700">Users</h2>
      {users.isLoading ? <Skeleton className="h-40" /> : users.isError ? <ErrorState error={users.error} /> : (
        <Table>
          <THead><tr><Th>Email</Th><Th>Name</Th><Th>Role</Th><Th>Tenant</Th><Th>Capabilities</Th><Th>Last login</Th><Th /></tr></THead>
          <tbody>
            {(users.data ?? []).map((u) => {
              const uCaps = Array.isArray(u.capabilities) ? (u.capabilities as string[]) : [];
              const hasSg = uCaps.includes("safeguarding");
              return (
                <tr key={String(u.id)}>
                  <Td>{String(u.email ?? "")}</Td>
                  <Td>{String(u.display_name ?? "")}</Td>
                  <Td>{String(u.role ?? "")}</Td>
                  <Td className="text-xs text-slate-500">{u.tenant_id ? String(u.tenant_id) : "—"}</Td>
                  <Td>{uCaps.length ? uCaps.join(", ") : <span className="text-slate-400">none</span>}</Td>
                  <Td className="text-xs text-slate-500">{u.last_login_at ? String(u.last_login_at).slice(0, 10) : "—"}</Td>
                  <Td>
                    {String(u.role) !== "admin" && (
                      <Button size="sm" variant={hasSg ? "secondary" : "primary"}
                        disabled={caps.isPending}
                        onClick={() => toggleSafeguarding(u)}>
                        {hasSg ? "Revoke safeguarding" : "Grant safeguarding"}
                      </Button>
                    )}
                  </Td>
                </tr>
              );
            })}
          </tbody>
        </Table>
      )}
      {caps.isError && <p className="mt-2 text-xs text-red-600">{(caps.error as Error).message}</p>}
      <h2 className="mb-2 mt-8 text-sm font-semibold text-slate-700">Tenants</h2>
      {tenants.isLoading ? <Skeleton className="h-32" /> : tenants.isError ? <ErrorState error={tenants.error} /> : (
        <RecordTable rows={tenants.data ?? []} columns={["name", "created"]} />
      )}
      <p className="mt-6"><Link href="/programmes" className="text-sm text-brand-600 hover:underline">← Programmes</Link></p>
    </div>
  );
}
