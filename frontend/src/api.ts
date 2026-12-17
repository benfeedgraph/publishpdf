export class ApiError extends Error {
  constructor(
    public status: number,
    public detail: string,
    /** The form field the problem is about (e.g. "fiscal_year"), when the server says. */
    public field?: string,
  ) {
    super(detail);
  }
}



export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const method = (init.method ?? "GET").toUpperCase();
  const headers = new Headers(init.headers);
  if (init.body !== undefined) headers.set("Content-Type", "application/json");
  if (method !== "GET") headers.set("X-PPDF-CSRF", "1");
  const res = await fetch(path, { ...init, headers, credentials: "same-origin" });
  if (res.status === 204) return undefined as T;
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = typeof body.detail === "string" ? body.detail : "Something went wrong. Please try again.";
    throw new ApiError(res.status, detail, typeof body.field === "string" ? body.field : undefined);
  }
  return body as T;
}

export const post = <T>(path: string, body?: unknown) =>
  api<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });

export type Role = "client_admin" | "client_reviewer";

/** The server's answer when the free trial doesn't allow something (backend/app/trial.py):
 *  the dashboard then offers the plans. */
export const isUpgradeNeeded = (e: unknown): e is ApiError => e instanceof ApiError && e.field === "upgrade";

export interface Me {
  user: { id: string; email: string; name: string | null; is_platform_admin: boolean };
  /** recovery_codes_left: unused recovery codes, null when two-factor is off. */
  mfa: { required: boolean; enrolled: boolean; verified: boolean; recovery_codes_left?: number | null };
  fully_authenticated: boolean;
  tenants: { id: string; slug: string; name: string; status: string; role: Role }[];
}

export interface Job {
  id: string;
  kind: string;
  status: "queued" | "running" | "succeeded" | "failed" | "cancelled";
  attempts: number;
  max_attempts: number;
  error: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  tenant_id?: string;
  last_error?: string | null;
}

export const ROLE_LABEL: Record<Role, string> = {
  client_admin: "Admin",
  client_reviewer: "Reviewer",
};

export function formatDateTime(iso: string | null): string {
  return iso ? new Date(iso).toLocaleString() : "–";
}

export async function upload<T>(path: string, form: FormData): Promise<T> {
  const res = await fetch(path, { method: "POST", body: form, headers: { "X-PPDF-CSRF": "1" }, credentials: "same-origin" });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new ApiError(res.status, typeof body.detail === "string" ? body.detail : "Upload failed. Please try again.",
    typeof body.field === "string" ? body.field : undefined);
  return body as T;
}

export const put = <T>(path: string, body: unknown) => api<T>(path, { method: "PUT", body: JSON.stringify(body) });
export const del = <T>(path: string) => api<T>(path, { method: "DELETE" });

export type ReportType = "quarterly_results" | "investor_presentation" | "annual_report" | "other";
export const REPORT_TYPE_LABEL: Record<ReportType, string> = {
  quarterly_results: "Quarterly results",
  investor_presentation: "Investor presentation",
  annual_report: "Annual report",
  other: "Other",
};
export const PERIOD_OPTIONS: [string, string][] = [
  ["q1", "Q1"], ["q2", "Q2"], ["q3", "Q3"], ["q4", "Q4"], ["h1", "H1 (half year)"], ["h2", "H2"], ["9m", "Nine months"], ["fy", "Full year"],
];

export interface ValidationSummary {
  figures_checked: number;
  passed: number;
  warnings: number;
  blocking: number;
  resolved: number;
  by_check: Record<string, number>;
}

export interface Version {
  id: string;
  version_no: number;
  status: "processing" | "failed" | "needs_review" | "validation_issues" | "published" | "superseded";
  stage: string | null;
  error: string | null;
  created_at: string;
  published_at: string | null;
  is_live: boolean;
  source_sha256: string;
  schema_sha256: string | null;
  bundle_sha256: string | null;
  validation: ValidationSummary | null;
  validated_current: boolean;
  /** Edited values / Not a figure saved but not on the page yet: Apply changes builds them in, once. */
  changes_pending?: boolean;
  /** How long Apply changes takes (only while changes are waiting). */
  rebuild_estimate?: { seconds: number; minutes: number; label: string };
  created_from_version_id: string | null;
  theme_adjustments: { token: string; from: string; to: string; reason: string }[] | null;
}

export interface VersionDetail extends Version {
  jobs: Job[];
  open_blocking: number;
  /** Step 1's numbers, all worked out from the items open now (absent on an older API, null
   *  before the first check): one status per figure, so passed + need_attention + notes =
   *  figures; the items that aren't about one figure; to_decide, what is left to decide
   *  (one per flagged figure plus one per other blocking item, as the review list groups them);
   *  and not_confirmed, the figures no check and no person confirmed (null: not recorded). */
  headline?: { figures: number; passed: number; need_attention: number; notes: number;
               other_need_attention: number; other_notes: number; to_decide: number;
               not_confirmed: number | null } | null;
  page_count: number | null;
  pages: { page: number; width: number; height: number; method: "text_layer" | "ocr"; method_reason?: string }[];
  sections: { id: string; slug: string; type: string; heading_text: string; page: number | null }[];
  /** How the page is built (null: uploaded before build options existed). */
  build_mode?: import("./components/BuildModePicker").BuildMode | null;
  /** Whether the extractive "overview" landing page is included (long reports only). */
  landing?: boolean;
  /** Whether the built bundle actually contains the overview page (so the link is safe to show). */
  has_overview?: boolean;
  /** The options to rebuild with, and their credits (unpublished, not processing). */
  build_options?: import("./components/BuildModePicker").BuildOptions;
  /** Set while the next step is queued: how long it has waited and whether any worker is running. */
  queue: { waiting: boolean; waiting_seconds: number; workers_alive: number | null; stalled: boolean } | null;
  /** Seconds this version has been processing (server clock); null unless processing has begun. */
  elapsed_seconds?: number | null;
  /** Why the page's footer disclaimer stops publishing (unfinished, or older than Settings); null when fine. */
  disclaimer_problem?: string | null;
  /** Where the page's design came from (absent on an older API). */
  design_source?: DesignSource | null;
}

export type DesignSource = "pdf" | "custom";

export const DESIGN_SOURCE_LABEL: Record<DesignSource, string> = { pdf: "From your PDF", custom: "Custom design" };

/** Where this version's design came from (an older API: a report design of its own is custom). */
export const designSourceOf = (v: Pick<VersionDetail, "design_source"> | undefined, r: Pick<Report, "design_source" | "theme_override">): DesignSource =>
  v?.design_source ?? r.design_source ?? (r.theme_override ? "custom" : "pdf");

export interface Report {
  id: string;
  /** Its name in dashboard addresses (/{workspace}/reports/{slug}); null before it has one. */
  slug?: string | null;
  company_name: string;
  report_type: ReportType;
  fiscal_year: number;
  /** How the company writes the year ("FY2025-26", "FY26"); null for reports made before it was kept. */
  fiscal_year_label?: string | null;
  period: string;
  period_label: string;
  currency: string;
  reporting_unit: string;
  status: string;
  live_version_id: string | null;
  latest_version: Version | null;
  path: string;
  /** Reader-facing address. Older servers supply only the original bundle path. */
  public_path?: string;
  updated_at: string;
  versions?: Version[];
  theme_override: Record<string, unknown> | null;
  /** Where the report's design came from (absent on an older API). */
  design_source?: DesignSource | null;
}

export interface Figure {
  id: string;
  kind: string;
  raw: string;
  value: string | null;
  iso: string | null;
  unit: string | null;
  currency: string | null;
  period: { raw: string; key: string } | null;
  row_label: string | null;
  col_label: string | null;
  table_id: string | null;
  section_id: string;
  role: string;
  source: { page: number; bbox: [number, number, number, number] };
  method: "text_layer" | "ocr";
  confidence: number;
  status: "active" | "not_a_figure";
  review: Record<string, unknown> | null;
  edited: { original_raw: string; by: string; at: string } | null;
}

export type Run = { t: string } | { f: string };

/** Where one PDF page is on the web page, as the page build recorded it. */
export interface PageMapEntry {
  page: number;
  /** The page's own title as printed, when it has one. */
  title: string | null;
  shown: "text" | "picture" | "rearranged" | "cover" | "left_out" | "none";
  /** A section with the page's own heading opens on it. */
  own_section: boolean;
  /** The heading its content sits under, and that heading's page. */
  heading: string | null;
  heading_page: number | null;
  /** The web page (sidebar entry) it is on, for a report split into pages. */
  chapter: string | null;
}

export interface SchemaDoc {
  metadata: Record<string, unknown> & { company: string; period_label: string; source_pdf: { sha256: string; page_count: number } };
  pages: VersionDetail["pages"];
  sections: {
    id: string; type: string; heading: Run[]; heading_text: string; slug: string;
    blocks: {
      id: string; type: "paragraph" | "table" | "chart"; runs?: Run[]; caption?: Run[]; unit?: string; currency?: string;
      header_rows?: { colspan: number; runs: Run[] }[][];
      rows?: { label: Run[]; label_text: string; cells: { runs: Run[] }[] }[];
      extracted?: boolean; points?: { label: Run[]; value: Run[] }[]; note?: string;
      source: { page: number; bbox: number[] };
    }[];
  }[];
  figures: Record<string, Figure>;
}

export interface Issue {
  id: string;
  /** Its number in the version (?item=12 in the address); absent on an older API. */
  no?: number | null;
  check: string;
  severity: "blocking" | "warning";
  fid: string | null;
  page: number | null;
  section_id: string | null;
  bbox: [number, number, number, number] | null;
  message: string;
  expected: string | null;
  actual: string | null;
  status: "open" | "resolved";
  resolution: string | null;
  figure: Partial<Figure> | null;
  /** From Step 1's list: a value tied to a spot in the PDF, so it can be confirmed side by side. */
  decidable?: boolean;
}

/** How many decisions are left before publishing: one per flagged figure, however many checks
 *  flagged it, plus one per other blocking item. */
export const toDecide = (v: Pick<VersionDetail, "headline" | "open_blocking">) => v.headline?.to_decide ?? v.open_blocking;

export const CHECK_LABEL: Record<string, string> = {
  traceability: "Found in the PDF",
  second_parser: "Second reading of the text",
  re_extraction: "Second reading of the page image",
  arithmetic: "Totals add up",
  cross_table: "Same in every table",
  period_unit: "Period & unit",
  rendered_page: "Web page check",
  completeness: "Nothing left out",
  low_confidence: "Please check this value",
  schema: "Data format",
  reviewer_flag: "Flagged by a colleague",
};

export const VERSION_STATUS_LABEL: Record<Version["status"], string> = {
  processing: "Processing",
  failed: "Failed",
  needs_review: "Ready for review",
  validation_issues: "Validation issues",
  published: "Published",
  superseded: "Superseded",
};

export function useTenantRole(me: Me | null | undefined, tenantId: string | undefined) {
  const t = me?.tenants.find((x) => x.id === tenantId);
  const admin = !!me?.user.is_platform_admin || t?.role === "client_admin";
  return { tenant: t, isAdmin: admin };
}
