import type { ReportQuery, WorkspacePage } from "./paths";
import type { StepKey } from "./steps";

// The links the redesigned screens build, with the same names and arguments as paths.ts
// (local/v2-urls). Until the readable addresses land, the dashboard's routes are still
// /t/{workspace id}/..., so these return those; when they land this file becomes
//   export { workspacePath, reportPath } from "./paths";
// plus the two route checks below, and no call site changes.

/** paths.ts page names -> today's address segment ("" = the workspace's Reports page). */
const TODAY: Record<WorkspacePage, string> = {
  reports: "", upload: "upload", brand: "theme", domain: "domain", analytics: "analytics", team: "team",
  usage: "usage", billing: "billing", settings: "settings", "audit-log": "audit", jobs: "jobs",
};

export function workspacePath(ws: string, page: WorkspacePage = "reports"): string {
  const seg = TODAY[page];
  return `/t/${ws}${seg ? `/${seg}` : ""}`;
}

export function reportPath(ws: string, report: { id: string; slug?: string | null } | string, step?: StepKey, q: ReportQuery = {}): string {
  const id = typeof report === "string" ? report : report.id;
  const search = new URLSearchParams();
  if (step) search.set("step", step);
  if (q.tab) search.set("tab", q.tab);
  const s = search.toString();
  return `/t/${ws}/reports/${id}${s ? `?${s}` : ""}`;
}

/** Which dashboard page an address shows: a workspace page, a report, or neither. */
export function pageOf(pathname: string): WorkspacePage | "report" | null {
  const m = /^\/t\/[^/]+(?:\/([^/]+))?(?:\/([^/]+))?\/?$/.exec(pathname);
  if (!m) return null;
  if (!m[1]) return "reports";
  if (m[1] === "reports") return m[2] ? "report" : "reports";
  const page = (Object.keys(TODAY) as WorkspacePage[]).find((k) => TODAY[k] === m[1]);
  return page ?? null;
}

/** Pages that keep today's look in every theme: the redesign's styles don't reach them
 *  (main.content gets the class "ui-v1"; see theme-folio.css). */
export const KEEP_V1_PAGES: ReadonlySet<WorkspacePage | "report"> = new Set(["usage", "billing"]);
