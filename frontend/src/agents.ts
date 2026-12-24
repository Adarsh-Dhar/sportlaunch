/** The eleven specialist agents — mirrors sportlaunch/agents.py SPECS. */

export interface AgentSpec {
  id: string;
  name: string;
  blurb: string;
  icon: LucideIcon;
}
import {
  Building2,
  CalendarDays,
  ClipboardList,
  Flag,
  HeartPulse,
  Landmark,
  MapPin,
  PieChart,
  Trophy,
  Users,
  Wallet,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";

export interface AgentSpec {
  id: string;
  name: string;
  blurb: string;
  icon: LucideIcon;
}

export const AGENTS: AgentSpec[] = [
  { id: "community", name: "Community Development", blurb: "Schools, NGOs, outreach", icon: Building2 },
  { id: "venue", name: "Venue", blurb: "Grounds, quotes, bookings", icon: MapPin },
  { id: "sponsorship", name: "Sponsorship & Grants", blurb: "Funders and proposals", icon: Landmark },
  { id: "tournament", name: "Tournament Director", blurb: "Teams, fixtures, standings", icon: Trophy },
  { id: "workforce", name: "Workforce & Volunteers", blurb: "Staffing matrix, officials", icon: Users },
  { id: "safeguarding", name: "Registration & Safeguarding", blurb: "Consent and eligibility", icon: HeartPulse },  { id: "procurement", name: "Procurement & Transport", blurb: "Equipment and orders", icon: ClipboardList },
  { id: "finance", name: "Finance", blurb: "Budgets, commitments, invoices", icon: Wallet },
  { id: "operations", name: "Event Operations", blurb: "Run sheets and check-ins", icon: CalendarDays },
  { id: "impact", name: "Impact & Reporting", blurb: "Outcomes and reports", icon: PieChart },
  { id: "safety", name: "Event Safety & Medical", blurb: "Risk, medical, sign-off", icon: Flag },
];

export type { LucideIcon };
