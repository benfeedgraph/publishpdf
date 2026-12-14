// How the audit log reads: a plain label and a colour for each action, a one-line summary,
// and the fields an entry changed (before → after). Pure functions, shared with the tests.

export type Tone = "ok" | "bad" | "warn" | "info" | "role" | "muted";

export interface AuditEntry {
  id: number;
  at: string;
  actor: string | null;
  action: string;
  target_type: string | null;
  target_id: string | null;
  before: Record<string, unknown> | null;
  after: Record<string, unknown> | null;
}

export interface Change { field: string; before?: string; after?: string }

const CATEGORY: Record<string, string> = {
  settings: "Settings", theme: "Brand & design", analytics: "Analytics", domain: "Domain", team: "Team",
  report: "Reports", figure: "Reports", comment: "Reports", issue: "Reports", pipeline: "Builds", job: "Builds",
  billing: "Billing", payment: "Billing", auth: "Sign-in", platform_admin: "Team",
};

/** The filter group an action belongs to ("Team", "Billing", ...). */
export function actionCategory(action: string): string {
  const [head, rest = ""] = action.split(".");
  if (head === "tenant") return /payment|plan|credits|ai_limit/.test(rest) ? "Billing" : "Workspace";
  return CATEGORY[head] ?? "Other";
}

/** "team.member_removed" -> "Team member removed"; "tenant.plan_changed" -> "Plan changed". */
export function actionLabel(action: string): string {
  const [head, rest = ""] = action.split(".");
  const text = (head === "tenant" ? rest : `${head} ${rest}`).replace(/[._]/g, " ").replace(/\bai\b/g, "AI").trim();
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** The colour of an action: red for removals and failures, green for things made or published,
 *  purple for roles and access, amber for money, blue for settings, grey for automatic steps. */
export function actionTone(action: string): Tone {
  if (/(removed|deleted|revoked|rejected|failed|cancelled|refunded)\b/.test(action)) return "bad";
  if (/(published|created|accepted|paid|added|granted|enrolled|bought|reconciled|uploaded)\b/.test(action)) return "ok";
  if (/^(team|platform_admin|auth)\./.test(action) || /role/.test(action)) return "role";
  if (/^(billing|payment)\./.test(action) || /^tenant\.(payment|plan|credits)/.test(action)) return "warn";
  if (/^(pipeline|job)\./.test(action) || /ai_check/.test(action)) return "muted";
  return "info";
}

function show(v: unknown): string {
  if (v === null || v === undefined || v === "") return "(none)";
  if (typeof v === "boolean") return v ? "on" : "off";
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
}

const fieldName = (k: string) => k.replace(/_/g, " ").replace(/\bga4\b/i, "GA4").replace(/\bid\b/i, "ID");

/** The fields an entry changed. With no "before", every field it recorded counts as new. */
export function changes(e: Pick<AuditEntry, "before" | "after">): Change[] {
  const before = e.before ?? {}, after = e.after ?? {};
  const keys = [...new Set([...Object.keys(before), ...Object.keys(after)])];
  const out: Change[] = [];
  for (const k of keys) {
    const has0 = k in before, has1 = k in after;
    if (has0 && has1 && JSON.stringify(before[k]) === JSON.stringify(after[k])) continue;
    out.push({ field: fieldName(k), before: has0 ? show(before[k]) : undefined, after: has1 ? show(after[k]) : undefined });
  }
  return out;
}

/** One line on what happened. */
export function summary(e: AuditEntry): string {
  const ch = changes(e);
  if (e.before && ch.length) {
    const names = ch.map((c) => c.field);
    return `Changed ${names.slice(0, 3).join(", ")}${names.length > 3 ? ` and ${names.length - 3} more` : ""}`;
  }
  if (e.before && !ch.length) return "No change";
  const simple = Object.entries(e.after ?? {}).filter(([, v]) => v === null || typeof v !== "object").slice(0, 4);
  if (simple.length) return simple.map(([k, v]) => `${fieldName(k)}: ${show(v)}`).join(" · ");
  return e.target_type ? `${e.target_type.replace(/_/g, " ")}` : "";
}

const csvCell = (v: string) => (/[",\n]/.test(v) ? `"${v.replace(/"/g, '""')}"` : v);

/** The entries shown, as a CSV file's text. */
export function toCsv(entries: AuditEntry[]): string {
  const rows = [["When", "Who", "Action", "Summary", "Before", "After"]];
  for (const e of entries) {
    rows.push([e.at, e.actor ?? "System", e.action, summary(e),
      e.before ? JSON.stringify(e.before) : "", e.after ? JSON.stringify(e.after) : ""]);
  }
  return rows.map((r) => r.map(csvCell).join(",")).join("\n") + "\n";
}
