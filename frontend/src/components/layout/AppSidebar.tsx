"use client";

import { useState } from "react";

import Link from "next/link";

import {
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  LogOut,
} from "lucide-react";

import {
  NAVIGATION,
  buildHref,
  isActivePath,
} from "@/config/navigation";

type Props = {
  pid: string;
  pathname: string;
  email?: string;
  isAdmin: boolean;
  collapsed: boolean;
  mobileOpen: boolean;
  onToggleCollapse: () => void;
  onNavigate: () => void;
  onSignOut: () => void;
};

export default function AppSidebar({
  pid,
  pathname,
  email,
  isAdmin,
  collapsed,
  mobileOpen,
  onToggleCollapse,
  onNavigate,
  onSignOut,
}: Props) {
  const activeGroup = NAVIGATION.find(
    (node) =>
      node.kind === "group" &&
      node.categories.some((category) =>
        category.items.some((item) =>
          isActivePath(
            pathname,
            buildHref(pid, item.href)
          )
        )
      )
  );

  // Groups default to open while they contain the active page; explicit
  // user toggles are kept as overrides so route changes never require a
  // state update during render.
  const activeGroupId =
    activeGroup?.kind === "group" ? activeGroup.id : null;
  const [overrides, setOverrides] = useState<
    Record<string, boolean>
  >({});
  const isOpen = (id: string) =>
    overrides[id] ?? id === activeGroupId;

  // The mobile drawer always shows full labels, even when the desktop
  // sidebar is collapsed to icons.
  const showLabels = !collapsed || mobileOpen;

  const toggleGroup = (id: string) => {
    if (collapsed && !mobileOpen) {
      onToggleCollapse();
      setOverrides((old) => ({ ...old, [id]: true }));
      return;
    }

    setOverrides((old) => ({
      ...old,
      [id]: !(old[id] ?? id === activeGroupId),
    }));
  };

  const linkClass = (active: boolean) =>
    [
      "flex items-center gap-3 rounded-lg px-3 py-2",
      "text-[13px] font-medium transition-colors",
      active
        ? "bg-white/10 text-white"
        : "text-slate-400 hover:bg-white/5 hover:text-white",
    ].join(" ");

  return (
    <aside
      className={[
        "fixed inset-y-0 left-0 z-50 flex h-screen",
        "flex-col border-r border-white/5",
        "bg-[#111827] text-white shadow-2xl",
        "transition-all duration-200",
        "w-[280px] lg:sticky lg:top-0",
        collapsed
          ? "lg:w-[76px]"
          : "lg:w-[256px]",
        mobileOpen
          ? "translate-x-0"
          : "-translate-x-full lg:translate-x-0",
      ].join(" ")}
    >
      {/* Brand */}
      <div className="flex h-[72px] items-center justify-between border-b border-white/10 px-4">
        <Link
          href="/programmes"
          onClick={onNavigate}
          className="flex min-w-0 items-center gap-3"
        >
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-blue-600">
            <span className="text-lg font-bold text-white">
              S
            </span>
          </div>

          {showLabels && (
            <div className="min-w-0">
              <p className="text-base font-bold tracking-tight">
                SportLaunch
              </p>
              <p className="text-[10px] uppercase tracking-[0.15em] text-slate-500">
                Sports operations
              </p>
            </div>
          )}
        </Link>

        <button
          type="button"
          onClick={onToggleCollapse}
          className="hidden rounded-md p-1.5 text-slate-400 hover:bg-white/10 hover:text-white lg:block"
          aria-label="Toggle sidebar"
        >
          {collapsed ? (
            <ChevronRight size={17} />
          ) : (
            <ChevronLeft size={17} />
          )}
        </button>
      </div>

      {/* Navigation */}
      <nav
        className="flex-1 space-y-2 overflow-y-auto px-3 py-5"
        aria-label="Main navigation"
      >
        {NAVIGATION.map((node) => {
          if (
            node.id === "administration" &&
            !isAdmin
          ) {
            return null;
          }

          if (node.kind === "link") {
            const href = buildHref(pid, node.href);
            const active = isActivePath(pathname, href);
            const Icon = node.icon;

            return (
              <Link
                key={node.id}
                href={href}
                onClick={onNavigate}
                aria-current={
                  active ? "page" : undefined
                }
                title={collapsed ? node.label : undefined}
                className={linkClass(active)}
              >
                <Icon size={18} className="shrink-0" />

                {showLabels && (
                  <span>{node.label}</span>
                )}
              </Link>
            );
          }

          const Icon = node.icon;
          const open = isOpen(node.id);

          const active = node.categories.some(
            (category) =>
              category.items.some((item) =>
                isActivePath(
                  pathname,
                  buildHref(pid, item.href)
                )
              )
          );

          return (
            <div key={node.id}>
              <button
                type="button"
                onClick={() => toggleGroup(node.id)}
                title={collapsed ? node.label : undefined}
                aria-expanded={open}
                className={[
                  linkClass(active),
                  "w-full text-left",
                ].join(" ")}
              >
                <Icon
                  size={18}
                  className="shrink-0"
                />

                {showLabels && (
                  <>
                    <span className="flex-1">
                      {node.label}
                    </span>

                    <ChevronDown
                      size={15}
                      className={[
                        "transition-transform",
                        open ? "rotate-180" : "",
                      ].join(" ")}
                    />
                  </>
                )}
              </button>

              {open && showLabels && (
                <div className="ml-4 mt-1 space-y-3 border-l border-white/10 pl-3">
                  {node.categories.map(
                    (category) => (
                      <div key={category.label}>
                        <p className="mb-1.5 px-2 text-[10px] font-semibold uppercase tracking-wider text-slate-600">
                          {category.label}
                        </p>

                        <div className="space-y-0.5">
                          {category.items.map(
                            (item) => {
                              const href =
                                buildHref(
                                  pid,
                                  item.href
                                );

                              const selected =
                                isActivePath(
                                  pathname,
                                  href
                                );

                              const ChildIcon =
                                item.icon;

                              return (
                                <Link
                                  key={item.id}
                                  href={href}
                                  onClick={onNavigate}
                                  aria-current={
                                    selected
                                      ? "page"
                                      : undefined
                                  }
                                  className={[
                                    "flex items-center gap-2",
                                    "rounded-md px-2 py-2",
                                    "text-xs transition-colors",
                                    selected
                                      ? "bg-blue-600/20 text-blue-300"
                                      : "text-slate-400 hover:bg-white/5 hover:text-white",
                                  ].join(" ")}
                                >
                                  <ChildIcon
                                    size={15}
                                  />
                                  {item.label}
                                </Link>
                              );
                            }
                          )}
                        </div>
                      </div>
                    )
                  )}
                </div>
              )}
            </div>
          );
        })}
      </nav>

      {/* Account */}
      <div className="border-t border-white/10 p-3">
        {showLabels && (
          <div className="mb-3 truncate px-2 text-xs text-slate-500">
            {email}
          </div>
        )}

        <button
          type="button"
          onClick={onSignOut}
          title="Sign out"
          className="flex w-full items-center gap-3 rounded-lg px-3 py-2 text-sm text-slate-400 hover:bg-white/5 hover:text-white"
        >
          <LogOut size={17} />
          {showLabels && "Sign out"}
        </button>
      </div>
    </aside>
  );
}
