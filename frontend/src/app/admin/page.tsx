"use client";

import { authApi, v1, type Rec } from "@/lib/api";
import {
  Badge, Button, Card, CardContent, ErrorState, Input, PageHeader, Select,
  Skeleton, Table, THead, Td, Th, fmtDate,
} from "@/components/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";

function useAdminData() {
  const qc = useQueryClient();
  const me = useQuery({ queryKey: ["me"], queryFn: authApi.me });
  const users = useQuery({ queryKey: ["admin-users"], queryFn: v1.adminUsers, retry: false });
  const tenants = useQuery({ queryKey: ["admin-tenants"], queryFn: v1.adminTenants, retry: false });
  const capabilities = useQuery({ queryKey: ["admin-capabilities"], queryFn: v1.adminCapabilities, retry: false });
  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ["admin-users"] });
    qc.invalidateQueries({ queryKey: ["admin-tenants"] });
    qc.invalidateQueries({ queryKey: ["admin-capabilities"] });
  };
  return { me, users, tenants, capabilities, invalidate };
}

function tenantName(tenants: Rec[] | undefined, id: unknown) {
  if (!id) return "—";
  const t = (tenants ?? []).find((x) => x.id === id);
  return t ? String(t.name) : String(id);
}

function CapabilityPicker({
  options, selected, onChange, disabled,
}: {
  options: { id: string; label: string }[];
  selected: string[];
  onChange: (caps: string[]) => void;
  disabled?: boolean;
}) {
  const toggle = (c: string) =>
    onChange(selected.includes(c) ? selected.filter((x) => x !== c) : [...selected, c]);
  return (
    <div className="grid gap-1.5 sm:grid-cols-2 lg:grid-cols-3">
      {options.map((c) => (
        <label key={c.id} className="flex items-start gap-2 rounded border border-slate-200 px-2 py-1.5 text-xs">
          <input
            type="checkbox"
            className="mt-0.5"
            checked={selected.includes(c.id)}
            disabled={disabled}
            onChange={() => toggle(c.id)}
          />
          <span>
            <span className="font-medium text-slate-700">{c.id}</span>
            <span className="block text-slate-400">{c.label}</span>
          </span>
        </label>
      ))}
    </div>
  );
}

function CreateOrganisation() {
  const { invalidate } = useAdminData();
  const [name, setName] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const create = useMutation({
    mutationFn: () => v1.adminCreateTenant(name.trim()),
    onSuccess: () => { setName(""); setMsg({ ok: true, text: "Organisation created." }); invalidate(); },
    onError: (e) => setMsg({ ok: false, text: (e as Error).message }),
  });
  return (
    <Card><CardContent className="p-4">
      <h2 className="mb-1 text-sm font-semibold text-slate-800">Create organisation</h2>
      <p className="mb-3 text-xs text-slate-500">A tenant (club or organisation). Members of a tenant can access every programme belonging to that tenant.</p>
      <form className="flex flex-wrap items-end gap-3" onSubmit={(e) => { e.preventDefault(); if (name.trim()) create.mutate(); }}>
        <div className="min-w-56 flex-1">
          <label className="mb-1 block text-xs font-medium text-slate-500">Organisation name</label>
          <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Mumbai United Sports Club" />
        </div>
        <Button type="submit" disabled={create.isPending || !name.trim()}>{create.isPending ? "Creating…" : "Create organisation"}</Button>
      </form>
      {msg && <p className={`mt-2 text-xs ${msg.ok ? "text-emerald-700" : "text-red-600"}`}>{msg.text}</p>}
    </CardContent></Card>
  );
}

function CreateUser({ tenants, capabilities }: { tenants: Rec[]; capabilities: { id: string; label: string }[] }) {
  const { invalidate } = useAdminData();
  const [form, setForm] = useState({ email: "", password: "", display_name: "", tenant_id: "", role: "member" });
  const [caps, setCaps] = useState<string[]>([]);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const create = useMutation({
    mutationFn: () => v1.adminCreateUser({
      email: form.email.trim(), password: form.password,
      display_name: form.display_name.trim(),
      tenant_id: form.role === "member" ? form.tenant_id : null,
      role: form.role, capabilities: caps,
    }),
    onSuccess: () => {
      setForm({ email: "", password: "", display_name: "", tenant_id: "", role: "member" });
      setCaps([]); setMsg({ ok: true, text: "User created." }); invalidate();
    },
    onError: (e) => setMsg({ ok: false, text: (e as Error).message }),
  });
  const valid = form.email.includes("@") && form.password.length >= 8
    && (form.role !== "member" || !!form.tenant_id);
  return (
    <Card><CardContent className="p-4">
      <h2 className="mb-1 text-sm font-semibold text-slate-800">Create user</h2>
      <p className="mb-3 text-xs text-slate-500">Members belong to one organisation and can access all of its programmes. Platform admins (role “admin” or no organisation) see every programme.</p>
      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <label className="mb-1 block text-xs font-medium text-slate-500">Email</label>
          <Input type="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} />
        </div>
        <div>
          <label className="mb-1 block text-xs font-medium text-slate-500">Password (min 8 chars)</label>
          <Input type="password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} />
        </div>
        <div>
          <label className="mb-1 block text-xs font-medium text-slate-500">Display name</label>
          <Input placeholder="Display name" value={form.display_name} onChange={(e) => setForm({ ...form, display_name: e.target.value })} />
        </div>
        <div>
          <label className="mb-1 block text-xs font-medium text-slate-500">Role</label>
          <Select value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })}>
            <option value="member">Member</option>
            <option value="admin">Platform admin</option>
          </Select>
        </div>
        {form.role === "member" && (
          <div className="sm:col-span-2">
            <label className="mb-1 block text-xs font-medium text-slate-500">Organisation</label>
            <Select value={form.tenant_id} onChange={(e) => setForm({ ...form, tenant_id: e.target.value })}>
              <option value="">Select organisation…</option>
              {tenants.map((t) => <option key={String(t.id)} value={String(t.id)}>{String(t.name)}</option>)}
            </Select>
          </div>
        )}
      </div>
      <p className="mb-2 mt-4 text-xs font-medium text-slate-500">Capabilities</p>
      <CapabilityPicker options={capabilities} selected={caps} onChange={setCaps} />
      <div className="mt-3 flex items-center gap-3">
        <Button onClick={() => create.mutate()} disabled={create.isPending || !valid}>
          {create.isPending ? "Creating…" : "Create user"}
        </Button>
        {!valid && <span className="text-xs text-slate-400">Email, password (8+ chars){form.role === "member" ? " and organisation" : ""} required.</span>}
      </div>
      {msg && <p className={`mt-2 text-xs ${msg.ok ? "text-emerald-700" : "text-red-600"}`}>{msg.text}</p>}
    </CardContent></Card>
  );
}

function EditUser({ user, tenants, capabilities, onClose }: {
  user: Rec; tenants: Rec[]; capabilities: { id: string; label: string }[]; onClose: () => void;
}) {
  const { invalidate } = useAdminData();
  const [form, setForm] = useState({
    display_name: String(user.display_name ?? ""),
    tenant_id: String(user.tenant_id ?? ""),
    role: String(user.role ?? "member"),
    password: "",
  });
  const [caps, setCaps] = useState<string[]>(Array.isArray(user.capabilities) ? user.capabilities as string[] : []);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const save = useMutation({
    mutationFn: async () => {
      const patch: Parameters<typeof v1.adminUpdateUser>[1] = {
        display_name: form.display_name,
        role: form.role,
        capabilities: caps,
      };
      if (form.role === "member") patch.tenant_id = form.tenant_id;
      if (form.password) patch.password = form.password;
      return await v1.adminUpdateUser(String(user.id), patch);
    },
    onSuccess: (updated) => {
      setCaps(Array.isArray(updated.capabilities)
        ? updated.capabilities as string[]
        : caps);
      setMsg({ ok: true, text: "User updated." });
      invalidate();
    },
    onError: (e) => setMsg({ ok: false, text: (e as Error).message }),
  });

  const uid = String(user.id);
  const toggleSafeguarding = useMutation({
    mutationFn: () => {
      const next = caps.includes("safeguarding")
        ? caps.filter((c) => c !== "safeguarding") : [...caps, "safeguarding"];
      return v1.adminUpdateUser(uid, { capabilities: next }).then((u) => {
        setCaps(Array.isArray(u.capabilities) ? u.capabilities as string[] : next);
        return u;
      });
    },
    onSuccess: () => invalidate(),
  });

  return (
    <Card><CardContent className="space-y-3 p-4">
      <div className="flex items-center justify-between">
        <p className="text-sm font-semibold text-slate-800">Edit user — {String(user.email)}</p>
        <Button size="sm" variant="ghost" onClick={onClose}>Close</Button>
      </div>
      <div className="grid gap-3 sm:grid-cols-3">
        <div>
          <label className="mb-1 block text-xs font-medium text-slate-500">Display name</label>
          <Input placeholder="Display name" value={form.display_name} onChange={(e) => setForm({ ...form, display_name: e.target.value })} />
        </div>
        <div>
          <label className="mb-1 block text-xs font-medium text-slate-500">Role</label>
          <Select value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })}>
            <option value="member">Member</option>
            <option value="admin">Platform admin</option>
          </Select>
        </div>
        <div>
          <label className="mb-1 block text-xs font-medium text-slate-500">New password (optional)</label>
          <Input type="password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} placeholder="Leave blank to keep" />
        </div>
      </div>
      {form.role === "member" && (
        <div className="max-w-sm">
          <label className="mb-1 block text-xs font-medium text-slate-500">Organisation</label>
          <Select value={form.tenant_id} onChange={(e) => setForm({ ...form, tenant_id: e.target.value })}>
            <option value="">Select organisation…</option>
            {tenants.map((t) => <option key={String(t.id)} value={String(t.id)}>{String(t.name)}</option>)}
          </Select>
        </div>
      )}
      <div>
        <div className="mb-2 flex items-center justify-between">
          <p className="text-xs font-medium text-slate-500">Capabilities</p>
          <Button size="sm" variant="secondary" disabled={toggleSafeguarding.isPending}
            onClick={() => toggleSafeguarding.mutate()}>
            {caps.includes("safeguarding") ? "Revoke safeguarding" : "Grant safeguarding"}
          </Button>
        </div>
        <CapabilityPicker options={capabilities} selected={caps} onChange={setCaps} />
      </div>
      <div className="flex items-center gap-3">
        <Button onClick={() => save.mutate()} disabled={save.isPending || (form.role === "member" && !form.tenant_id)}>
          {save.isPending ? "Saving…" : "Save changes"}
        </Button>
        {msg && <p className={`text-xs ${msg.ok ? "text-emerald-700" : "text-red-600"}`}>{msg.text}</p>}
      </div>
    </CardContent></Card>
  );
}

export default function AdminPage() {
  const { me, users, tenants, capabilities } = useAdminData();
  const [editing, setEditing] = useState<Rec | null>(null);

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

  const tenantRows = tenants.data ?? [];
  const capOptions = capabilities.data ?? [];
  const editingUser = editing ? (users.data ?? []).find((u) => u.id === editing.id) ?? editing : null;

  return (
    <div className="mx-auto max-w-6xl space-y-6 p-6">
      <PageHeader
        title="Administration"
        description="Organisations, users, roles, capabilities and MFA status."
        actions={
          <Link
            href="/programmes"
            className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
          >
            ← Back to programmes
          </Link>
        }
      />

      <CreateOrganisation />
      <CreateUser tenants={tenantRows} capabilities={capOptions} />

      <div>
        <h2 className="mb-2 text-sm font-semibold text-slate-700">Users</h2>
        {users.isLoading ? <Skeleton className="h-40" /> : users.isError ? <ErrorState error={users.error} /> : (
          <Table>
            <THead><tr><Th>Email</Th><Th>Name</Th><Th>Role</Th><Th>Organisation</Th><Th>Capabilities</Th><Th>MFA</Th><Th>Last login</Th><Th /></tr></THead>
            <tbody>
              {(users.data ?? []).map((u) => {
                const uCaps = Array.isArray(u.capabilities) ? (u.capabilities as string[]) : [];
                return (
                  <tr key={String(u.id)}>
                    <Td>{String(u.email ?? "")}</Td>
                    <Td>{String(u.display_name ?? "")}</Td>
                    <Td><Badge>{String(u.role ?? "")}</Badge></Td>
                    <Td className="text-xs text-slate-500">{tenantName(tenantRows, u.tenant_id)}</Td>
                    <Td className="max-w-56 truncate text-xs" title={uCaps.join(", ")}>
                      {uCaps.length ? uCaps.join(", ") : <span className="text-slate-400">none</span>}
                    </Td>
                    <Td>{u.mfa_enabled ? <Badge className="bg-emerald-100 text-emerald-800">MFA on</Badge> : <span className="text-xs text-slate-400">off</span>}</Td>
                    <Td className="text-xs text-slate-500">{u.last_login_at ? fmtDate(String(u.last_login_at)) : "—"}</Td>
                    <Td><Button size="sm" variant="ghost" onClick={() => setEditing(u)}>Edit</Button></Td>
                  </tr>
                );
              })}
            </tbody>
          </Table>
        )}
      </div>

      {editingUser && (
        <EditUser user={editingUser} tenants={tenantRows} capabilities={capOptions} onClose={() => setEditing(null)} />
      )}

      <div>
        <h2 className="mb-2 text-sm font-semibold text-slate-700">Organisations</h2>
        {tenants.isLoading ? <Skeleton className="h-32" /> : tenants.isError ? <ErrorState error={tenants.error} /> : (
          <Table>
            <THead><tr><Th>Name</Th><Th>ID</Th><Th>Created</Th></tr></THead>
            <tbody>
              {tenantRows.map((t) => (
                <tr key={String(t.id)}>
                  <Td>{String(t.name)}</Td>
                  <Td className="font-mono text-xs text-slate-400">{String(t.id)}</Td>
                  <Td className="text-xs text-slate-500">{t.created ? fmtDate(String(t.created)) : "—"}</Td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
      </div>

      <p className="rounded-md bg-slate-50 px-3 py-2 text-xs text-slate-500">
        Tenant members can access <strong>all programmes belonging to their organisation</strong>.
        Per-programme membership is not currently supported — it would require a separate
        membership model and authorization changes.
      </p>
      <p className="mt-6"><Link href="/programmes" className="text-sm text-brand-600 hover:underline">← Programmes</Link></p>
    </div>
  );
}
