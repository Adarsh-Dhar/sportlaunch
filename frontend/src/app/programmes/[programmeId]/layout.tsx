"use client";

import { authApi, v1, type Programme } from "@/lib/api";
import { Button, ErrorState, Select, Skeleton, StatusBadge } from "@/components/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity, Bot, CalendarRange, CircleDollarSign, ClipboardCheck, FileText,
  Globe, HeartPulse, LayoutDashboard, LogOut, Mail, Menu, Package, Radio,
  Settings, ShieldCheck, Trophy, Users, Wallet, Wrench, X, type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import { useParams, usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";

type NavItem = { href: string; label: string; icon: LucideIcon; soon?: boolean };

const NAV: { group: string; items: NavItem[] }[] = [
  {
    group: "Command Centre",
    items: [
      { href: "overview", label: "Overview", icon: LayoutDashboard },
      { href: "matchday", label: "Matchday Control Tower", icon: Radio },
      { href: "agents", label: "AI Agents", icon: Bot },
      { href: "tasks", label: "Tasks & Dependencies", icon: ClipboardCheck },
      { href: "approvals", label: "Approvals & Questions", icon: ShieldCheck },
      { href: "activity", label: "Activity & Audit", icon: Activity },
    ],
  },
  {
    group: "Programme Management",
    items: [
      { href: "community", label: "Community", icon: Users },
      { href: "sponsorship", label: "Sponsorship", icon: Wallet },
      { href: "participants", label: "Participants & Safeguarding", icon: HeartPulse },
      { href: "venues", label: "Venues", icon: CalendarRange },
      { href: "workforce", label: "Workforce", icon: Users },
      { href: "tournament", label: "Tournament", icon: Trophy },
      { href: "finance", label: "Finance", icon: CircleDollarSign },
      { href: "procurement", label: "Procurement", icon: Package },
    ],
  },
  {
    group: "Event Operations",
    items: [
      { href: "safety", label: "Safety & Medical", icon: ShieldCheck },
      { href: "operations", label: "Operations", icon: Wrench },
      { href: "disruptions", label: "Disruptions & Recovery", icon: Radio },
      { href: "rehearsal", label: "Rehearsal Mode", icon: ClipboardCheck },
      { href: "communications", label: "Communications", icon: Mail },
      { href: "reports", label: "Impact & Reports", icon: FileText },
      { href: "evidence", label: "Evidence Pack", icon: FileText },
    ],
  },
  {
    group: "Public Experience",
    items: [
      { href: "portal", label: "Tournament Portal", icon: Globe },
    ],
  },
  {
    group: "Administration",
    items: [
      { href: "settings", label: "Programme Settings", icon: Settings },
      { href: "/admin", label: "Users & Permissions", icon: Users },
    ],
  },
];

export default function ProgrammeLayout({ children }: { children: React.ReactNode }) {
  const params = useParams<{ programmeId: string }>();
  const pid = params.programmeId;
  const router = useRouter();
  const pathname = usePathname();
  const qc = useQueryClient();
  const [navOpen, setNavOpen] = useState(false);
  const [navPath, setNavPath] = useState(pathname);

  const me = useQuery({ queryKey: ["me"], queryFn: authApi.me });
  const programmes = useQuery({ queryKey: ["programmes"], queryFn: v1.programmes });
  const overview = useQuery({
    queryKey: ["overview", pid],
    queryFn: () => v1.overview(pid),
    refetchInterval: 10_000,
  });

  const resume = useMutation({
    mutationFn: () => v1.resume(pid),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["overview", pid] }),
  });

  useEffect(() => {
    if (me.isError) router.replace("/login");
  }, [me.isError, router]);

  if (navPath !== pathname) {
    setNavPath(pathname);
    setNavOpen(false);
  }

  useEffect(() => {
    if (!navOpen) return;
    const close = (event: KeyboardEvent) => {
      if (event.key === "Escape") setNavOpen(false);
    };
    document.addEventListener("keydown", close);
    return () => document.removeEventListener("keydown", close);
  }, [navOpen]);

  if (me.isLoading || programmes.isLoading) {
    return (
      <div className="flex min-h-screen">
        <div className="w-60 bg-navy-900 p-4"><Skeleton className="h-6 w-32 bg-navy-700" /></div>
        <div className="flex-1 p-6"><Skeleton className="h-8 w-64" /></div>
      </div>
    );
  }
  if (me.isError) return null;

  const programme = programmes.data?.find((p: Programme) => p.id === pid);

  return (
    <div className="flex min-h-screen">
      {navOpen && (
        <button
          type="button"
          aria-label="Close navigation"
          className="fixed inset-0 z-30 bg-black/50 lg:hidden"
          onClick={() => setNavOpen(false)}
        />
      )}
      {/* Sidebar */}
      <aside
        className={`fixed inset-y-0 left-0 z-40 flex w-64 shrink-0 flex-col bg-navy-900 text-slate-300 transition-transform lg:static lg:translate-x-0 ${
          navOpen ? "translate-x-0" : "-translate-x-full"
        }`}
      >
        <div className="border-b border-navy-700 px-4 py-4">
          <Link href="/programmes" className="text-lg font-semibold text-white">
            SportLaunch
          </Link>
          <p className="mt-0.5 truncate text-xs text-slate-400">{me.data?.email}</p>
          <button
            type="button"
            aria-label="Close navigation"
            className="absolute right-3 top-4 rounded p-1 text-slate-400 hover:bg-navy-800 hover:text-white lg:hidden"
            onClick={() => setNavOpen(false)}
          >
            <X className="h-4 w-4" />
          </button>
        </div>
        <nav className="flex-1 overflow-y-auto px-2 py-3">
          {NAV.map((section) => (
            <div key={section.group} className="mb-4">
              <p className="mb-1 px-2 text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                {section.group}
              </p>
              <ul className="space-y-0.5">
                {section.items.map((item) => {
                  const Icon = item.icon;
                  const href = item.href.startsWith("/") ? item.href : `/programmes/${pid}/${item.href}`;
                  const active = !item.soon && pathname.startsWith(href);
                  if (item.soon) {
                    return (
                      <li key={item.href}>
                        <span className="flex cursor-not-allowed items-center gap-2 rounded-md px-2 py-1.5 text-sm text-slate-600">
                          <Icon className="h-4 w-4" />
                          {item.label}
                          <span className="ml-auto rounded bg-navy-800 px-1.5 py-0.5 text-[10px] text-slate-500">soon</span>
                        </span>
                      </li>
                    );
                  }
                  return (
                    <li key={item.href}>
                      <Link
                        href={href}
                        className={`flex items-center gap-2 rounded-md px-2 py-1.5 text-sm transition-colors ${
                          active ? "bg-navy-700 text-white" : "hover:bg-navy-800 hover:text-white"
                        }`}
                      >
                        <Icon className="h-4 w-4" />
                        {item.label}
                      </Link>
                    </li>
                  );
                })}
              </ul>
            </div>
          ))}
        </nav>
        <div className="border-t border-navy-700 p-3">
          <Button
            variant="ghost"
            size="sm"
            className="w-full justify-start text-slate-400 hover:bg-navy-800 hover:text-white"
            onClick={async () => {
              await authApi.logout();
              router.replace("/login");
            }}
          >
            <LogOut className="h-4 w-4" /> Sign out
          </Button>
        </div>
      </aside>

      {/* Main */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-10 flex flex-wrap items-center gap-3 border-b border-slate-200 bg-white px-4 py-3 sm:px-6">
          <button
            type="button"
            aria-label="Open navigation"
            className="rounded-md border border-slate-200 p-2 text-slate-600 hover:bg-slate-50 lg:hidden"
            onClick={() => setNavOpen(true)}
          >
            <Menu className="h-5 w-5" />
          </button>
          <Select
            className="max-w-xs"
            value={pid}
            onChange={(e) => router.push(`/programmes/${e.target.value}/overview`)}
            aria-label="Programme"
          >
            {(programmes.data ?? []).map((p: Programme) => (
              <option key={p.id} value={p.id}>
                {p.id} — {(p.goal || "").slice(0, 48)}
              </option>
            ))}
          </Select>
          {programme?.mode && <StatusBadge status={programme.mode} />}
          {overview.data?.running ? (
            <StatusBadge status="running" />
          ) : (
            <Button size="sm" variant="secondary" onClick={() => resume.mutate()} disabled={resume.isPending}>
              {resume.isPending ? "Resuming…" : "Resume agents"}
            </Button>
          )}
          {resume.isError && <span className="text-xs text-red-600">{(resume.error as Error).message}</span>}
          <div className="ml-auto flex items-center gap-2 text-xs text-slate-500">
            {overview.data && (
              <>
                <span>{overview.data.pending_approvals} approvals</span>
                <span>·</span>
                <span>{overview.data.pending_questions} questions</span>
              </>
            )}
          </div>
        </header>
        <main className="flex-1 p-6">
          {overview.isError && <ErrorState error={overview.error} className="mb-4" />}
          {children}
        </main>
      </div>
    </div>
  );
}
