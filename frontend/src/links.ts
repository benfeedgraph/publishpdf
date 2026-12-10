import { APP_PAGES, type WorkspacePage } from "./paths";

// The links the redesigned screens build: the readable addresses of paths.ts, plus the two
// route checks the redesign needs (which page an address shows; which pages keep today's look).
export { reportPath, workspacePath } from "./paths";
import { workspacePath } from "./paths";

/** The plans, on the Billing page (its Plan section). */
export const billingPlansPath = (ws: string): string => `${workspacePath(ws, "billing")}#plans`;

const PAGES: ReadonlySet<string> = new Set<WorkspacePage>(["reports", "upload", "brand", "domain", "analytics", "team",
  "usage", "billing", "settings", "audit-log", "jobs"]);

/** Which dashboard page an address shows (/{workspace}/{page}, /{workspace}/reports/{report}[/{step}]):
 *  a workspace page, a report, or neither (an app page such as /admin or /login). */
export function pageOf(pathname: string): WorkspacePage | "report" | null {
  const parts = pathname.split("/").filter(Boolean);
  if (!parts.length || APP_PAGES.has(parts[0])) return null;
  if (parts.length === 1) return "reports";
  if (parts[1] === "reports") return parts.length > 2 ? "report" : "reports";
  return parts.length === 2 && PAGES.has(parts[1]) ? (parts[1] as WorkspacePage) : null;
}

/** Pages that keep today's look in every theme: the redesign's styles don't reach them
 *  (main.content gets the class "ui-v1"; see theme-folio.css). */
export const KEEP_V1_PAGES: ReadonlySet<WorkspacePage | "report"> = new Set(["usage", "billing"]);
