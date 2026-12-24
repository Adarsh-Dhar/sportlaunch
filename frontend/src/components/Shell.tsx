import { useMutation, useQueryClient } from "@tanstack/react-query";
import { NavLink, useNavigate } from "react-router-dom";
import {
  Activity,
  BadgeCheck,
  Inbox,
  LayoutDashboard,
  ListChecks,
  LogOut,
  Menu,
  MessagesSquare,
  Radio,
  ScrollText,
  X,
} from "lucide-react";
import { useState } from "react";
import { authApi } from "../api/endpoints";
import type { Programme, User } from "../api/types";
import { cn } from "../lib/utils";
import { ModeBadge } from "./Badge";
import { Select } from "./Inputs";

const NAV = [
  { to: "/", label: "Overview", icon: LayoutDashboard, end: true },
  { to: "/agents", label: "Agents & Tasks", icon: Activity },
  { to: "/approvals", label: "Approvals", icon: BadgeCheck },
  { to: "/questions", label: "Questions", icon: MessagesSquare },
  { to: "/comms", label: "Communications", icon: Inbox },
  { to: "/audit", label: "Audit Log", icon: ScrollText },
];

export function Shell({
  user,
  programmes,
  selected,
  onSelect,
  running,
  liveMode,
  children,
}: {
  user: User;
  programmes: Programme[];
  selected: string;
  onSelect: (id: string) => void;
  running: boolean;
  liveMode: boolean;
  children: React.ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const qc = useQueryClient();
  const navigate = useNavigate();
  const logout = useMutation({
    mutationFn: authApi.logout,
    onSuccess: () => {
      qc.clear();
      navigate("/login", { replace: true });
    },
  });

  const sidebar = (
    <div className="flex h-full flex-col bg-navy-900 text-navy-100">
      <div className="flex items-center gap-2 px-5 pt-6 pb-5">
        <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-pitch-500">
          <Radio className="h-5 w-5 text-white" />
        </div>
        <div>
          <p className="text-sm font-bold tracking-wide text-white">
            SPORTLAUNCH
          </p>
          <p className="flex items-center gap-1.5 text-[11px] text-navy-300">
            <span
              className={cn(
                "h-1.5 w-1.5 rounded-full",
                running ? "animate-pulse bg-pitch-300" : "bg-slate-500",
              )}
            />
            {running ? "Engine running" : "Engine idle"}
          </p>
        </div>
      </div>

      <nav className="flex-1 space-y-1 px-3">
        {NAV.map(({ to, label, icon: Icon, end }) => (
          <NavLink
            key={to}
            to={to}
            end={end}
            onClick={() => setOpen(false)}
            className={({ isActive }) =>
              cn(
                "flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition-colors",
                isActive
                  ? "bg-navy-700 text-white"
                  : "text-navy-200 hover:bg-navy-800 hover:text-white",
              )
            }
          >
            <Icon className="h-4 w-4 shrink-0" />
            {label}
          </NavLink>
        ))}
      </nav>

      <div className="border-t border-navy-700 px-5 py-4 text-xs text-navy-300">
        <p className="font-medium text-white">{user.email}</p>
        <p className="mt-0.5 capitalize">
          {user.role}
          {user.tenant_id ? ` · ${user.tenant_id}` : " · platform"}
        </p>
        <button
          onClick={() => logout.mutate()}
          className="mt-3 inline-flex items-center gap-1.5 text-navy-200 hover:text-white"
        >
          <LogOut className="h-3.5 w-3.5" /> Sign out
        </button>
      </div>
    </div>
  );

  return (
    <div className="flex h-full">
      <aside className="hidden w-60 shrink-0 md:block">{sidebar}</aside>
      {open && (
        <div className="fixed inset-0 z-40 md:hidden">
          <div
            className="absolute inset-0 bg-navy-950/60"
            onClick={() => setOpen(false)}
          />
          <div className="absolute top-0 left-0 h-full w-64">{sidebar}</div>
        </div>
      )}

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center gap-3 border-b border-slate-200 bg-white px-4 py-3 md:px-6">
          <button
            className="text-slate-500 md:hidden"
            onClick={() => setOpen(true)}
          >
            {open ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}
          </button>
          <Select
            className="max-w-xs"
            value={selected}
            onChange={(e) => onSelect(e.target.value)}
          >
            {programmes.length === 0 && <option value="">No programmes yet</option>}
            {programmes.map((p) => (
              <option key={p.id} value={p.id}>
                {p.id} — {(p.goal ?? "").slice(0, 60)}
              </option>
            ))}
          </Select>
          <ModeBadge mode={liveMode ? "live" : "simulator"} />
          <div className="ml-auto">
            <ListChecks className="hidden h-4 w-4 text-slate-300 md:block" />
          </div>
        </header>
        <main className="min-w-0 flex-1 overflow-y-auto p-4 md:p-6">
          {children}
        </main>
      </div>
    </div>
  );
}
