"use client";

import Link from "next/link";

import { useRouter } from "next/navigation";

import { Bell, Menu } from "lucide-react";

import {
  Button,
  Select,
  StatusBadge,
} from "@/components/ui";
import Breadcrumbs from "@/components/layout/Breadcrumbs";
import type { Overview, Programme } from "@/lib/api";

export default function AppHeader({
  pid,
  currentPage,
  programme,
  programmes,
  overview,
  resumePending,
  resumeError,
  onResume,
  onOpenNavigation,
}: {
  pid: string;
  currentPage: string;
  programme?: Programme;
  programmes: Programme[];
  overview?: Overview;
  resumePending: boolean;
  resumeError?: string | null;
  onResume: () => void;
  onOpenNavigation: () => void;
}) {
  const router = useRouter();

  return (
    <header className="sticky top-0 z-30 border-b border-slate-200 bg-white/95 backdrop-blur">
      <div className="flex min-h-[68px] items-center gap-3 px-4 sm:px-6">

        <button
          type="button"
          aria-label="Open navigation"
          className="rounded-lg border border-slate-200 p-2 text-slate-600 hover:bg-slate-50 lg:hidden"
          onClick={onOpenNavigation}
        >
          <Menu size={20} />
        </button>

        <Breadcrumbs
          programmeGoal={programme?.goal}
          currentPage={currentPage}
        />

        {/* Mobile current page */}
        <div className="min-w-0 sm:hidden">
          <p className="truncate text-sm font-semibold">
            {currentPage}
          </p>
          <p className="truncate text-xs text-slate-400">
            {programme?.goal}
          </p>
        </div>

        <div className="ml-auto flex items-center gap-2">

          {/* Programme selector */}
          <Select
            className="hidden max-w-[220px] text-xs md:block"
            value={pid}
            onChange={(e) =>
              router.push(
                `/programmes/${e.target.value}/overview`
              )
            }
            aria-label="Switch programme"
          >
            {programmes.map((p) => (
              <option key={p.id} value={p.id}>
                {(p.goal || p.id).slice(0, 36)}
              </option>
            ))}
          </Select>

          {/* Mode */}
          {programme?.mode && (
            <StatusBadge status={programme.mode} />
          )}

          {/* Agents */}
          {overview?.running ? (
            <StatusBadge status="running" />
          ) : (
            <Button
              size="sm"
              variant="secondary"
              onClick={onResume}
              disabled={resumePending}
            >
              {resumePending ? "Resuming…" : "Resume agents"}
            </Button>
          )}

          {/* Approvals */}
          <Link
            href={`/programmes/${pid}/approvals`}
            className="relative rounded-lg border border-slate-200 p-2 text-slate-500 hover:bg-slate-50"
            aria-label="Open approvals"
          >
            <Bell size={18} />

            {(overview?.pending_approvals ?? 0) > 0 && (
              <span className="absolute -right-1 -top-1 flex h-4 min-w-4 items-center justify-center rounded-full bg-red-600 px-1 text-[9px] font-bold text-white">
                {overview?.pending_approvals}
              </span>
            )}
          </Link>
        </div>
      </div>

      {resumeError && (
        <div className="px-6 pb-2 text-xs text-red-600">
          {resumeError}
        </div>
      )}
    </header>
  );
}
