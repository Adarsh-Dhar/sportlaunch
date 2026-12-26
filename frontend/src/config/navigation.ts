import type { LucideIcon } from "lucide-react";
import {
  Activity,
  Bot,
  CalendarRange,
  CircleDollarSign,
  ClipboardCheck,
  FileText,
  Globe,
  HeartPulse,
  LayoutDashboard,
  Mail,
  Package,
  Radio,
  Settings,
  ShieldCheck,
  Terminal,
  Trophy,
  Users,
  Wallet,
  Wrench,
} from "lucide-react";

export type NavLink = {
  id: string;
  label: string;
  href: string;
  icon: LucideIcon;
};

export type NavCategory = {
  label: string;
  items: NavLink[];
};

export type NavSingle = {
  kind: "link";
  id: string;
  label: string;
  href: string;
  icon: LucideIcon;
};

export type NavGroup = {
  kind: "group";
  id: string;
  label: string;
  icon: LucideIcon;
  categories: NavCategory[];
};

export type NavNode = NavSingle | NavGroup;

export const NAVIGATION: NavNode[] = [
  {
    kind: "link",
    id: "overview",
    label: "Overview",
    href: "overview",
    icon: LayoutDashboard,
  },

  {
    kind: "group",
    id: "programme",
    label: "Programme",
    icon: ClipboardCheck,
    categories: [
      {
        label: "People & Partners",
        items: [
          {
            id: "community",
            label: "Community",
            href: "community",
            icon: Users,
          },
          {
            id: "sponsorship",
            label: "Sponsorship",
            href: "sponsorship",
            icon: Wallet,
          },
          {
            id: "participants",
            label: "Participants",
            href: "participants",
            icon: HeartPulse,
          },
        ],
      },
      {
        label: "Competition",
        items: [
          {
            id: "tournament",
            label: "Tournament",
            href: "tournament",
            icon: Trophy,
          },
          {
            id: "venues",
            label: "Venues",
            href: "venues",
            icon: CalendarRange,
          },
          {
            id: "workforce",
            label: "Workforce",
            href: "workforce",
            icon: Users,
          },
        ],
      },
      {
        label: "Resources",
        items: [
          {
            id: "finance",
            label: "Finance",
            href: "finance",
            icon: CircleDollarSign,
          },
          {
            id: "procurement",
            label: "Procurement",
            href: "procurement",
            icon: Package,
          },
        ],
      },
    ],
  },

  {
    kind: "group",
    id: "matchday",
    label: "Matchday",
    icon: Radio,
    categories: [
      {
        label: "Event Control",
        items: [
          {
            id: "control-tower",
            label: "Control Tower",
            href: "matchday",
            icon: Radio,
          },
          {
            id: "safety",
            label: "Safety & Medical",
            href: "safety",
            icon: ShieldCheck,
          },
          {
            id: "operations",
            label: "Operations",
            href: "operations",
            icon: Wrench,
          },
        ],
      },
      {
        label: "Recovery & Planning",
        items: [
          {
            id: "disruptions",
            label: "Disruptions & Recovery",
            href: "disruptions",
            icon: Activity,
          },
          {
            id: "rehearsal",
            label: "Rehearsal",
            href: "rehearsal",
            icon: ClipboardCheck,
          },
        ],
      },
    ],
  },

  {
    kind: "group",
    id: "ai",
    label: "AI Workspace",
    icon: Bot,
    categories: [
      {
        label: "Agent Execution",
        items: [
          {
            id: "agents",
            label: "Agents",
            href: "agents",
            icon: Bot,
          },
          {
            id: "tasks",
            label: "Tasks & Dependencies",
            href: "tasks",
            icon: ClipboardCheck,
          },
        ],
      },
      {
        label: "Human Oversight",
        items: [
          {
            id: "approvals",
            label: "Approvals & Questions",
            href: "approvals",
            icon: ShieldCheck,
          },
          {
            id: "activity",
            label: "Activity & Audit",
            href: "activity",
            icon: Activity,
          },
          {
            id: "logs",
            label: "Live Logs",
            href: "logs",
            icon: Terminal,
          },
        ],
      },
    ],
  },

  {
    kind: "link",
    id: "communications",
    label: "Communications",
    href: "communications",
    icon: Mail,
  },

  {
    kind: "group",
    id: "insights",
    label: "Insights & Reports",
    icon: FileText,
    categories: [
      {
        label: "Reporting",
        items: [
          {
            id: "reports",
            label: "Community Impact",
            href: "reports",
            icon: FileText,
          },
          {
            id: "evidence",
            label: "Evidence Pack",
            href: "evidence",
            icon: ClipboardCheck,
          },
        ],
      },
      {
        label: "Public Experience",
        items: [
          {
            id: "portal",
            label: "Tournament Portal",
            href: "portal",
            icon: Globe,
          },
        ],
      },
    ],
  },

  {
    kind: "group",
    id: "administration",
    label: "Administration",
    icon: Settings,
    categories: [
      {
        label: "Programme",
        items: [
          {
            id: "settings",
            label: "Programme Settings",
            href: "settings",
            icon: Settings,
          },
        ],
      },
      {
        label: "Platform",
        items: [
          {
            id: "users",
            label: "Users & Permissions",
            href: "/admin",
            icon: Users,
          },
        ],
      },
    ],
  },
];

export function buildHref(pid: string, href: string): string {
  if (href.startsWith("/")) return href;
  return `/programmes/${pid}/${href}`;
}

export function isActivePath(
  pathname: string,
  href: string
): boolean {
  return (
    pathname === href ||
    pathname.startsWith(`${href}/`)
  );
}

export function getActiveGroup(
  pathname: string,
  pid: string
): NavGroup | null {
  for (const node of NAVIGATION) {
    if (node.kind !== "group") continue;

    const active = node.categories.some((category) =>
      category.items.some((item) =>
        isActivePath(
          pathname,
          buildHref(pid, item.href)
        )
      )
    );

    if (active) return node;
  }

  return null;
}

export function getCurrentPageLabel(
  pathname: string,
  pid: string
): string {
  for (const node of NAVIGATION) {
    if (node.kind === "link") {
      if (
        isActivePath(
          pathname,
          buildHref(pid, node.href)
        )
      ) {
        return node.label;
      }
    } else {
      for (const category of node.categories) {
        for (const item of category.items) {
          if (
            isActivePath(
              pathname,
              buildHref(pid, item.href)
            )
          ) {
            return item.label;
          }
        }
      }
    }
  }

  return "Workspace";
}
