"use client";

import { useCallback, useEffect, useState } from "react";

import { usePathname } from "next/navigation";

import { ErrorState } from "@/components/ui";
import AppHeader from "@/components/layout/AppHeader";
import AppSidebar from "@/components/layout/AppSidebar";
import MobileNavigation from "@/components/layout/MobileNavigation";
import WorkspaceTabs from "@/components/layout/WorkspaceTabs";
import { getCurrentPageLabel } from "@/config/navigation";
import type { Overview, Programme } from "@/lib/api";

export default function AppShell({
  pid,
  email,
  isAdmin,
  programme,
  programmes,
  overview,
  overviewError,
  resumePending,
  resumeError,
  onResume,
  onSignOut,
  children,
}: {
  pid: string;
  email?: string;
  isAdmin: boolean;
  programme?: Programme;
  programmes: Programme[];
  overview?: Overview;
  overviewError?: unknown;
  resumePending: boolean;
  resumeError?: string | null;
  onResume: () => void;
  onSignOut: () => void;
  children: React.ReactNode;
}) {
  const pathname = usePathname();
  const [collapsed, setCollapsed] = useState(false);
  const [mobileNav, setMobileNav] = useState({
    pathname,
    open: false,
  });

  const mobileOpen =
    mobileNav.pathname === pathname && mobileNav.open;

  const setMobileOpen = useCallback(
    (open: boolean) => setMobileNav({ pathname, open }),
    [pathname]
  );

  useEffect(() => {
    const frame = window.requestAnimationFrame(() => {
      setMobileNav((nav) =>
        nav.pathname === pathname && !nav.open
          ? nav
          : { pathname, open: false }
      );
    });
    return () => window.cancelAnimationFrame(frame);
  }, [pathname]);

  useEffect(() => {
    if (!mobileOpen) return;

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setMobileOpen(false);
      }
    };

    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [mobileOpen, setMobileOpen]);

  const currentPage = getCurrentPageLabel(pathname, pid);

  return (
    <div className="flex min-h-screen bg-[#F7F8FA]">
      <MobileNavigation
        open={mobileOpen}
        onClose={() => setMobileOpen(false)}
      />

      <AppSidebar
        pid={pid}
        pathname={pathname}
        email={email}
        isAdmin={isAdmin}
        collapsed={collapsed}
        mobileOpen={mobileOpen}
        onToggleCollapse={() => setCollapsed(!collapsed)}
        onNavigate={() => setMobileOpen(false)}
        onSignOut={onSignOut}
      />

      <div className="flex min-w-0 flex-1 flex-col">
        <AppHeader
          pid={pid}
          currentPage={currentPage}
          programme={programme}
          programmes={programmes}
          overview={overview}
          resumePending={resumePending}
          resumeError={resumeError}
          onResume={onResume}
          onOpenNavigation={() => setMobileOpen(true)}
        />

        <main className="min-w-0 flex-1 px-4 py-5 sm:px-6 sm:py-7">
          {overviewError != null && (
            <ErrorState error={overviewError} className="mb-4" />
          )}

          <div className="mx-auto w-full max-w-[1600px]">
            <WorkspaceTabs pid={pid} pathname={pathname} />
            {children}
          </div>
        </main>
      </div>
    </div>
  );
}
