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

  const activeCategory = group.categories.find((category) =>
    category.items.some((item) =>
      isActivePath(pathname, buildHref(pid, item.href))
    )
  );

  return (
    <div className="mb-6 rounded-xl border border-slate-200 bg-white px-3 py-3 shadow-sm sm:px-4">
      <div className="mb-2 flex items-center gap-2">
        <span className="text-xs font-semibold uppercase tracking-wider text-slate-400">
          {group.label} workspace
        </span>
      </div>

      <nav
        className="flex gap-1 overflow-x-auto pb-1"
        aria-label={`${group.label} categories`}
      >
        {group.categories.map((category) => {
          const active = category === activeCategory;
          const first = category.items[0];
          const href = first
            ? buildHref(pid, first.href)
            : "#";

          return (
            <Link
              key={category.label}
              href={href}
              aria-current={active ? "true" : undefined}
              className={[
                "shrink-0 whitespace-nowrap rounded-lg px-3 py-1.5",
                "text-xs font-semibold transition-colors",
                active
                  ? "bg-slate-900 text-white"
                  : "text-slate-500 hover:bg-slate-100 hover:text-slate-900",
              ].join(" ")}
            >
              {category.label}
            </Link>
          );
        })}
      </nav>

      {activeCategory && activeCategory.items.length > 1 && (
        <div className="mt-2 border-t border-slate-100 pt-2">
          <p className="mb-1 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
            {activeCategory.label}
          </p>
          <nav
            className="flex gap-1 overflow-x-auto"
            aria-label={`${activeCategory.label} pages`}
          >
            {activeCategory.items.map((item) => {
              const href = buildHref(pid, item.href);
              const active = isActivePath(pathname, href);

              return (
                <Link
                  key={item.id}
                  href={href}
                  aria-current={active ? "page" : undefined}
                  className={[
                    "shrink-0 whitespace-nowrap rounded-lg px-3 py-1.5",
                    "text-xs font-medium transition-colors",
                    active
                      ? "bg-blue-50 text-blue-700 ring-1 ring-inset ring-blue-200"
                      : "text-slate-500 hover:bg-slate-50 hover:text-slate-900",
                  ].join(" ")}
                >
                  {item.label}
                </Link>
              );
            })}
          </nav>
        </div>
      )}
    </div>
  );
}
