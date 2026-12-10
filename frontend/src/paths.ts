import type { StepKey } from "./steps";

export const PUBLIC_HOME = "/en-us/";

// Dashboard addresses, all made of names and small numbers:
//   /{workspace}/reports                          the workspace's reports
//   /{workspace}/{page}                           brand, domain, analytics, team, usage, billing, settings, audit-log
//   /{workspace}/reports/{report}[/{step}]        a report (at its current step), or one step of it
//     ?version=3                                  an older version (the newest has no ?version)
//     &item=12                                    an item on the review list (its number in the version)

/** The workspace pages, by the name each has in the address. */
export type WorkspacePage = "reports" | "upload" | "brand" | "domain" | "analytics" | "team" | "usage" | "billing"
  | "settings" | "audit-log" | "jobs";

/** The first part of an address that is a page of the app rather than a workspace (a
 *  workspace is never given one of these names; see backend/app/slugs.py). */
export const APP_PAGES = new Set(["admin", "api", "auth", "en-us", "invite", "login", "mfa", "pricing", "t"]);

export const workspacePath = (ws: string, page: WorkspacePage = "reports"): string => `/${ws}/${page}`;

/** The plans, in Billing (the Plans page was folded into it). */
export const billingPlansPath = (ws: string): string => `${workspacePath(ws, "billing")}#plans`;

/** A report's name in its address: its slug (a report made before slugs existed: its id). */
export const reportRef = (r: { id: string; slug?: string | null }): string => r.slug ?? r.id;

export interface ReportQuery {
  /** An older version's number; leave it out for the newest. */
  version?: number;
  /** An item on the review list, by its number in the version. */
  item?: number;
  /** A tab of the step ("issues", "data"). */
  tab?: string;
}

export function reportPath(ws: string, report: { id: string; slug?: string | null } | string, step?: StepKey | "design", q: ReportQuery = {}): string {
  const ref = typeof report === "string" ? report : reportRef(report);
  const search = new URLSearchParams();
  if (q.version !== undefined) search.set("version", String(q.version));
  if (q.item !== undefined) search.set("item", String(q.item));
  if (q.tab) search.set("tab", q.tab);
  const s = search.toString();
  return `/${ws}/reports/${encodeURIComponent(ref)}${step ? `/${step}` : ""}${s ? `?${s}` : ""}`;
}

/** The page names the old addresses (/t/{id}/...) used, where they differ from today's. */
export const OLD_PAGE_NAMES: Record<string, WorkspacePage> = { "": "reports", theme: "brand", audit: "audit-log", credits: "usage" };
