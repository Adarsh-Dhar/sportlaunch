"use client";

import { useState } from "react";
import type { Rec } from "@/lib/api";
import { Button, Card, CardContent, ErrorState, Input, Select, Textarea } from "@/components/ui";

export interface ActionField {
  name: string;
  label: string;
  type?: "text" | "number" | "date" | "email" | "textarea" | "select" | "checkbox";
  placeholder?: string;
  options?: string[];
  required?: boolean;
  defaultValue?: string | number | boolean;
}

export function ActionForm({
  title,
  fields,
  submitLabel = "Submit",
  busy = false,
  error,
  success,
  onSubmit,
}: {
  title?: string;
  fields: ActionField[];
  submitLabel?: string;
  busy?: boolean;
  error?: unknown;
  success?: string | null;
  onSubmit: (values: Record<string, string>) => void;
}) {
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(fields.map((f) => [f.name, String(f.defaultValue ?? "")])),
  );

  return (
    <Card>
      <CardContent className="space-y-3 p-4">
        {title && <p className="text-sm font-semibold text-slate-800">{title}</p>}
        <div className="grid gap-2 sm:grid-cols-2">
          {fields.map((f) => {
            const common = {
              value: values[f.name] ?? "",
              onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) =>
                setValues((v) => ({ ...v, [f.name]: e.target.value })),
              placeholder: f.placeholder,
              required: f.required,
            };
            if (f.type === "textarea") return <Textarea key={f.name} className="sm:col-span-2" {...common} />;
            if (f.type === "select") {
              return (
                <Select key={f.name} {...common}>
                  {(f.options ?? []).map((o) => <option key={o} value={o}>{o.replace(/_/g, " ")}</option>)}
                </Select>
              );
            }
            return <Input key={f.name} type={f.type ?? "text"} {...common} />;
          })}
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <Button size="sm" disabled={busy} onClick={() => onSubmit(values)}>{busy ? "Working…" : submitLabel}</Button>
          {error != null && <ErrorState error={error} className="flex-1" />}
          {success && <p className="text-xs text-emerald-700">{success}</p>}
        </div>
      </CardContent>
    </Card>
  );
}

export interface RowAction {
  key: string;
  label: string;
  fields?: ActionField[];
  /** Runs the management API call; throw to surface the error in the drawer. */
  run: (values: Record<string, string>, row: Rec) => Promise<unknown> | unknown;
  disabled?: (row: Rec) => boolean;
  hint?: string;
}

const SKIP_DRAWER_KEYS = new Set(["id", "created", "programme_id", "data"]);

function cellText(v: unknown): string {
  if (v == null) return "—";
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
}

/** Slide-over panel for a selected record: shows its fields and offers the
 *  workflow actions valid for that record type. Each action expands into a
 *  small validated form; errors from the API are shown inline. */
export function ActionDrawer({
  row,
  title,
  actions,
  onClose,
  onDone,
}: {
  row: Rec | null;
  title?: string;
  actions: RowAction[];
  onClose: () => void;
  onDone?: () => void;
}) {
  const [openKey, setOpenKey] = useState<string | null>(null);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);

  if (!row) return null;

  const submit = async (a: RowAction, values: Record<string, string>) => {
    setBusyKey(a.key);
    setError(null);
    setSuccess(null);
    try {
      await a.run(values, row);
      setSuccess(`${a.label} completed.`);
      setOpenKey(null);
      onDone?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyKey(null);
    }
  };

  const visible = actions.filter((a) => !(a.disabled?.(row) ?? false));

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-slate-900/30" onClick={onClose}>
      <div
        className="h-full w-full max-w-md overflow-y-auto bg-white p-5 shadow-xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mb-3 flex items-center justify-between">
          <h3 className="text-sm font-semibold">{title ?? cellText(row.name ?? row.label ?? row.id)}</h3>
          <button onClick={onClose} className="text-slate-400 hover:text-slate-700" aria-label="Close">✕</button>
        </div>

        <dl className="mb-4 max-h-56 space-y-1 overflow-y-auto text-sm">
          {Object.entries(row)
            .filter(([k]) => !SKIP_DRAWER_KEYS.has(k))
            .slice(0, 30)
            .map(([k, v]) => (
              <div key={k} className="flex gap-2">
                <dt className="w-28 shrink-0 text-xs uppercase text-slate-400">{k.replace(/_/g, " ")}</dt>
                <dd className="break-words text-slate-700">{cellText(v)}</dd>
              </div>
            ))}
        </dl>

        {visible.length > 0 && (
          <div className="border-t border-slate-100 pt-3">
            <p className="mb-2 text-xs font-semibold uppercase text-slate-400">Actions</p>
            <div className="space-y-2">
              {visible.map((a) => (
                <div key={a.key} className="rounded-md border border-slate-200">
                  <button
                    className="flex w-full items-center justify-between px-3 py-2 text-left text-sm font-medium text-slate-700 hover:bg-slate-50"
                    onClick={() => { setOpenKey(openKey === a.key ? null : a.key); setError(null); setSuccess(null); }}
                  >
                    {a.label}
                    <span className="text-xs text-slate-400">{openKey === a.key ? "▾" : "▸"}</span>
                  </button>
                  {a.hint && openKey !== a.key && (
                    <p className="px-3 pb-2 text-xs text-slate-400">{a.hint}</p>
                  )}
                  {openKey === a.key && (
                    <div className="border-t border-slate-100 p-3">
                      <ActionForm
                        fields={a.fields ?? []}
                        submitLabel={a.label}
                        busy={busyKey === a.key}
                        error={error}
                        success={success}
                        onSubmit={(values) => submit(a, values)}
                      />
                    </div>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}
        {error && openKey === null && <div className="mt-3"><ErrorState error={error} /></div>}
        {success && openKey === null && <p className="mt-3 text-xs text-emerald-700">{success}</p>}
      </div>
    </div>
  );
}
