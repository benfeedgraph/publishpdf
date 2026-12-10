import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { Link, Navigate, Outlet, useMatch, useParams, useSearchParams } from "react-router-dom";
import { api, type Issue, type Me, type Report } from "./api";
import { useMe } from "./App";
import { Loading } from "./components/Spinner";
import { APP_PAGES, OLD_PAGE_NAMES, reportPath, reportRef } from "./paths";
import { cachedReports, rememberReports } from "./session";
import { STEPS } from "./steps";

export interface Workspace { id: string; slug: string; name: string }

/** The workspace the address names (/{slug}/...): one of yours, or, for a platform admin, any
 *  workspace. A slug that isn't one of these is simply not found, whether or not it exists. */
export function useWorkspace(): { slug?: string; workspace?: Workspace; pending: boolean } {
  const match = useMatch("/:ws/*");
  const me = useMe().data;
  const ws = match?.params.ws;
  const slug = ws && !APP_PAGES.has(ws) ? ws : undefined;
  const mine = slug ? me?.tenants.find((t) => t.slug === slug) : undefined;
  const lookUp = !!slug && !mine && !!me?.user.is_platform_admin;
  const all = useQuery({
    queryKey: ["admin-tenants"],
    queryFn: () => api<{ tenants: Workspace[] }>("/api/admin/tenants"),
    enabled: lookUp,
    staleTime: 60_000,
  });
  return { slug, workspace: mine ?? (lookUp ? all.data?.tenants.find((t) => t.slug === slug) : undefined), pending: lookUp && all.isPending };
}

/** The id of the workspace on screen (the API is addressed by ids). */
export const useTenantId = (): string | undefined => useWorkspace().workspace?.id;

/** The workspace's name in addresses. */
export const useWorkspaceSlug = (): string => useWorkspace().slug ?? "";

export const NotFound = () => <p className="muted">Page not found.</p>;

/** Opens a workspace's pages once the address's workspace is known. */
export function WorkspaceGate() {
  const { workspace, pending } = useWorkspace();
  if (pending) return <Loading label="Opening the workspace" />;
  if (!workspace) return <NotFound />;
  return <Outlet />;
}

/** The workspace's reports (the Reports page's list; also how a report's id gives its address). */
export function useReports(tenantId: string | undefined) {
  return useQuery({
    queryKey: ["reports", tenantId],
    queryFn: async () => {
      const data = await api<{ reports: Report[] }>(`/api/tenants/${tenantId}/reports`);
      rememberReports(tenantId, data);
      return data;
    },
    // Last visit's list shows at once; it's marked stale so the server is asked right away.
    initialData: () => cachedReports<{ reports: Report[] }>(tenantId),
    initialDataUpdatedAt: 0,
    enabled: !!tenantId,
    refetchInterval: (q) => (q.state.data?.reports.some((r) => r.status === "Processing") ? 2500 : false),
  });
}

/** A report's address name from its id, for lists that name reports by id (usage, credits).
 *  Undefined for a report that isn't in the workspace's list (a deleted one). */
export function useReportRef(tenantId: string | undefined): (reportId: string) => string | undefined {
  const list = useReports(tenantId).data?.reports;
  return (id) => {
    const r = list?.find((x) => x.id === id);
    return r ? reportRef(r) : undefined;
  };
}

/** A link to a report that a list names by its id (usage and credit history); plain text for
 *  a report that is no longer in the workspace (deleted). */
export function ReportLink({ tenantId, reportId, children }: { tenantId: string; reportId: string; children: ReactNode }) {
  const ws = useWorkspaceSlug();
  const ref = useReportRef(tenantId)(reportId);
  return ref && ws ? <Link to={reportPath(ws, ref)}>{children}</Link> : <>{children}</>;
}

/** An old address (/t/{workspace id}/..., with ?v={version id}&issue={item id}) goes to the
 *  address of the same page today, in place. Anything it can't open is "Page not found.", the
 *  same as an address that never existed. */
export function OldAddress() {
  const { tenantId = "", "*": rest = "" } = useParams();
  const [params] = useSearchParams();
  const me = useMe().data;
  const target = useQuery({
    queryKey: ["old-address", tenantId, rest, params.toString()],
    queryFn: () => newAddress(me, tenantId, rest, params),
    retry: false,
    staleTime: Infinity,
    gcTime: 0,
  });
  if (target.isPending) return <Loading label="Opening" />;
  if (!target.data) return <NotFound />;
  return <Navigate to={target.data} replace />;
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export async function newAddress(me: Me | null | undefined, tenantId: string, rest: string, params: URLSearchParams): Promise<string | null> {
  let ws = me?.tenants.find((t) => t.id === tenantId)?.slug;
  if (!ws) {
    // a platform admin's view of a workspace they aren't in (anyone else: not found)
    if (!me?.user.is_platform_admin || !UUID.test(tenantId)) return null;
    try { ws = (await api<{ slug: string }>(`/api/tenants/${tenantId}`)).slug; } catch { return null; }
  }
  const [page = "", reportId, ...more] = rest.split("/");
  const keep = new URLSearchParams(params);
  for (const k of ["v", "step", "issue"]) keep.delete(k);
  if (page === "reports" && reportId) {
    if (!UUID.test(reportId)) return null;
    const base = `/api/tenants/${tenantId}/reports/${reportId}`;
    let r: Report;
    try { r = await api<Report>(base); } catch { return null; }
    const versions = r.versions ?? [];
    const v = versions.find((x) => x.id === params.get("v")) ?? versions[0];
    // (the design page is no longer a step, but its address still opens it)
    const step = params.get("step") === "design" ? "design" as const : STEPS.find((s) => s.key === params.get("step"))?.key;
    let item: number | undefined;
    const issueId = params.get("issue");
    if (issueId && v) {
      try {
        const list = await api<{ issues: Issue[] }>(`${base}/versions/${v.id}/issues`);
        item = list.issues.find((i) => i.id === issueId)?.no ?? undefined;
      } catch { /* the report opens without the item picked */ }
    }
    return reportPath(ws, r, step, { version: v && v.id !== versions[0]?.id ? v.version_no : undefined, item, tab: keep.get("tab") ?? undefined });
  }
  const name = page === "reports" ? "reports" : OLD_PAGE_NAMES[page] ?? page;
  const tail = [reportId, ...more].filter(Boolean).join("/");
  const q = keep.toString();
  return `/${ws}/${name}${tail ? `/${tail}` : ""}${q ? `?${q}` : ""}`;
}
