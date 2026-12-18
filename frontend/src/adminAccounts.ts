// What /api/admin/accounts and /api/admin/overview return (backend app/admin_overview.py), and
// how the admin pages word a workspace's plan.
import type { Role } from "./api";

export type PlanStateKey = "trial" | "trial_ended" | "paid" | "free" | "none";

export interface AdminWorkspace {
  id: string;
  slug: string;
  name: string;
  status: "active" | "suspended";
  created_at: string;
  plan: string | null;
  state: PlanStateKey;
  trial: { started_at: string; ends_at: string; ended: boolean; days_left: number } | null;
  paid_through: string | null;
  cancelled_at: string | null;
  requested: string | null;
  requested_at: string | null;
  credits_used: number;
  credit_limit: number | null;
  credit_balance: number;
  members: number;
  uploads: number;
  last_upload: string | null;
  emails?: string[];
}

export interface AdminAccount {
  id: string;
  email: string;
  name: string | null;
  created_at: string;
  last_sign_in: string | null;
  platform_admin: boolean;
  disabled: boolean;
  mfa: boolean;
  workspaces: { id: string; role: Role }[];
}

export interface AdminPlanDef { key: string; name: string; credits: number | null; price_inr_month: number | null }

export const PLAN_NAME: Record<string, string> = { free: "Free", starter: "Starter", pro: "Pro", enterprise: "Enterprise" };

export const STATE_LABEL: Record<PlanStateKey, string> = {
  trial: "On trial", trial_ended: "Trial ended", paid: "Paid", free: "Free", none: "No plan",
};

export const formatDate = (iso: string | null) =>
  iso ? new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "–";

/** "3 days ago", "today": how long ago, in whole days. */
export function daysAgo(iso: string | null): string {
  if (!iso) return "never";
  const d = Math.floor((Date.now() - new Date(iso).getTime()) / 86_400_000);
  return d <= 0 ? "today" : d === 1 ? "yesterday" : `${d} days ago`;
}

/** The badge and the line under it that say where a workspace's plan stands. */
export function planSummary(w: AdminWorkspace): { badge: string; tone: "ok" | "warn" | "bad" | "info" | "muted"; detail: string } {
  const name = PLAN_NAME[w.plan ?? ""] ?? w.plan ?? "No plan";
  switch (w.state) {
    case "paid":
      return { badge: name, tone: "ok",
        detail: w.paid_through
          ? `${w.cancelled_at ? "Ends" : "Paid through"} ${formatDate(w.paid_through)}`
          : "Given by an admin · no end date" };
    case "trial":
      return { badge: "Free trial", tone: "info", detail: `${w.trial!.days_left} day${w.trial!.days_left === 1 ? "" : "s"} left · ends ${formatDate(w.trial!.ends_at)}` };
    case "trial_ended":
      return { badge: "Trial ended", tone: "bad", detail: `Ended ${formatDate(w.trial!.ends_at)} · can't upload` };
    case "free":
      return { badge: "Free", tone: "muted", detail: "Free plan" };
    default:
      return { badge: "No plan", tone: "muted", detail: "" };
  }
}
