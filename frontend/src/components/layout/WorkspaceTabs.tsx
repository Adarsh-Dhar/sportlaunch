"use client";

import Link from "next/link";

import {
  NAVIGATION,
  buildHref,
  isActivePath,
} from "@/config/navigation";

export default function WorkspaceTabs({
  pid,
  pathname,
}: {
  pid: string;
  pathname: string;
}) {
  const group = NAVIGATION.find(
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

  if (!group || group.kind !== "group") {
    return null;
  }

  return (
    <div className="mb-6 rounded-xl border border-slate-200 bg-white px-3 py-3 shadow-sm sm:px-4">
      <div className="mb-2 flex items-center gap-2">
        <span className="text-xs font-semibold uppercase tracking-wider text-slate-400">
          {group.label} workspace
        </span>
      </div>

      <div className="space-y-3">
        {group.categories.map((category) => (
          <div
            key={category.label}
            className="flex min-w-0 flex-col gap-2 sm:flex-row sm:items-center"
          >
            <span className="w-32 shrink-0 text-[11px] font-semibold text-slate-400">
              {category.label}
            </span>

            <nav
              className="flex min-w-0 gap-1 overflow-x-auto"
              aria-label={`${category.label} navigation`}
            >
              {category.items.map((item) => {
                const href = buildHref(
                  pid,
                  item.href
                );

                const active = isActivePath(
                  pathname,
                  href
                );

                return (
                  <Link
                    key={item.id}
                    href={href}
                    aria-current={
                      active ? "page" : undefined
                    }
                    className={[
                      "shrink-0 whitespace-nowrap",
                      "rounded-lg px-3 py-2",
                      "text-xs font-medium transition-colors",
                      active
                        ? "bg-blue-50 text-blue-700"
                        : "text-slate-500 hover:bg-slate-50 hover:text-slate-900",
                    ].join(" ")}
                  >
                    {item.label}
                  </Link>
                );
              })}
            </nav>
          </div>
        ))}
      </div>
    </div>
  );
}
