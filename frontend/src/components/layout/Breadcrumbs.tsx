import Link from "next/link";

import { ChevronRight } from "lucide-react";

export default function Breadcrumbs({
  programmeGoal,
  currentPage,
}: {
  programmeGoal?: string | null;
  currentPage: string;
}) {
  return (
    <div className="hidden min-w-0 items-center gap-2 text-sm sm:flex">
      <Link
        href="/programmes"
        className="shrink-0 text-slate-400 hover:text-slate-700"
      >
        Programmes
      </Link>

      <ChevronRight size={14} className="shrink-0 text-slate-300" />

      <span className="max-w-[220px] truncate font-semibold text-slate-800">
        {programmeGoal || "Programme"}
      </span>

      <ChevronRight size={14} className="shrink-0 text-slate-300" />

      <span className="truncate text-slate-500">{currentPage}</span>
    </div>
  );
}
