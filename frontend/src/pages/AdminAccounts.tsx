import { useQuery } from "@tanstack/react-query";
import { Fragment, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, ROLE_LABEL, type Role } from "../api";
import {
  daysAgo, formatDate, planSummary, type AdminAccount, type AdminWorkspace,
} from "../adminAccounts";
import AdminPlanPicker from "../components/AdminPlanPicker";
import { Button, SkeletonRows } from "../components/Spinner";

/** One line of the list: a person in one of their workspaces (or in none yet). */
interface Row { account: AdminAccount; workspace: AdminWorkspace | null; role: Role | null }

const FILTERS = [
  { key: "all", label: "All" },
  { key: "trial", label: "On trial" },
  { key: "trial_ended", label: "Trial ended" },
  { key: "paid", label: "Paid" },
  { key: "requested", label: "Wants upgrade" },
  { key: "no_workspace", label: "No workspace" },
] as const;
type FilterKey = (typeof FILTERS)[number]["key"];

function matches(r: Row, f: FilterKey): boolean {
  if (f === "all") return true;
  if (f === "no_workspace") return r.workspace === null;
  if (!r.workspace) return false;
  if (f === "requested") return r.workspace.requested !== null;
  return r.workspace.state === f;
}

export default function AdminAccounts() {
  const q = useQuery({
    queryKey: ["admin-accounts"],
    queryFn: () => api<{ accounts: AdminAccount[]; workspaces: AdminWorkspace[] }>("/api/admin/accounts"),
  });
  const [params, setParams] = useSearchParams();
  const filter = (FILTERS.find((f) => f.key === params.get("show"))?.key ?? "all") as FilterKey;
  const search = params.get("q") ?? "";
  const [editing, setEditing] = useState<string | null>(null);
  const setParam = (k: string, v: string) => {
    const next = new URLSearchParams(params);
    if (v && v !== "all") next.set(k, v); else next.delete(k);
    setParams(next, { replace: true });
  };

  const rows = useMemo<Row[]>(() => {
    if (!q.data) return [];
    const byId = new Map(q.data.workspaces.map((w) => [w.id, w]));
    return q.data.accounts.flatMap((a): Row[] =>
      a.workspaces.length === 0
        ? [{ account: a, workspace: null, role: null }]
        : a.workspaces.map((m) => ({ account: a, workspace: byId.get(m.id) ?? null, role: m.role })));
  }, [q.data]);

  const needle = search.trim().toLowerCase();
  const searched = needle
    ? rows.filter((r) => [r.account.email, r.account.name ?? "", r.workspace?.name ?? "", r.workspace?.slug ?? ""]
        .some((s) => s.toLowerCase().includes(needle)))
    : rows;
  const shown = searched.filter((r) => matches(r, filter));

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Accounts</h1>
          <p className="muted small">Everyone who has signed up, with their workspace's plan. A plan belongs to the workspace: changing it changes it for every member.</p>
        </div>
      </div>

      <div className="filters" style={{ marginBottom: 12 }}>
        <input type="search" aria-label="Search accounts" placeholder="Search email, name or workspace" value={search}
          style={{ minWidth: 280 }} onChange={(e) => setParam("q", e.target.value)} />
        <div className="seg" role="group" aria-label="Show">
          {FILTERS.map((f) => (
            <button key={f.key} type="button" className={filter === f.key ? "active" : ""} aria-pressed={filter === f.key}
              onClick={() => setParam("show", f.key)}>
              {f.label}<span className="count">{searched.filter((r) => matches(r, f.key)).length}</span>
            </button>
          ))}
        </div>
      </div>

      {q.isPending && <SkeletonRows label="Loading accounts" />}
      {q.isError && <p className="error">{q.error.message}</p>}
      {q.data && shown.length === 0 && <p className="empty">No accounts match.</p>}
      {q.data && shown.length > 0 && (
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th scope="col">Account</th>
                <th scope="col">Workspace</th>
                <th scope="col">Plan</th>
                <th scope="col" className="num">AI credits used</th>
                <th scope="col" className="num">PDFs</th>
                <th scope="col">Joined</th>
                <th scope="col">Last sign-in</th>
                <th scope="col"><span className="sr-only">Actions</span></th>
              </tr>
            </thead>
            <tbody>
              {shown.map((r) => {
                const rowKey = `${r.account.id}:${r.workspace?.id ?? "-"}`;
                const w = r.workspace;
                const p = w && planSummary(w);
                return (
                  <Fragment key={rowKey}>
                    <tr>
                      <td>
                        <strong>{r.account.email}</strong>
                        {r.account.name && <div className="muted small">{r.account.name}</div>}
                        {r.account.platform_admin && <span className="badge info" style={{ marginRight: 4 }}>platform admin</span>}
                        {r.account.disabled && <span className="badge bad">disabled</span>}
                      </td>
                      <td>
                        {w ? (
                          <>
                            <Link to={`/admin/tenants/${w.slug}`}>{w.name}</Link>
                            <div className="muted small">
                              <span className="mono">{w.slug}</span>{r.role && ` · ${ROLE_LABEL[r.role]}`}
                              {w.members > 1 && ` · ${w.members} members`}
                            </div>
                            {w.status === "suspended" && <span className="status status-suspended">suspended</span>}
                          </>
                        ) : <span className="muted small">No workspace yet</span>}
                      </td>
                      <td>
                        {p ? (
                          <>
                            <span className={`badge ${p.tone}`}>{p.badge}</span>
                            {w!.requested && <span className="badge warn" style={{ marginLeft: 4 }}>wants {w!.requested}</span>}
                            {p.detail && <div className="muted small">{p.detail}</div>}
                          </>
                        ) : <span className="muted">–</span>}
                      </td>
                      <td className="num">
                        {w ? <>{w.credits_used.toLocaleString()}{w.credit_limit !== null && <span className="muted small"> / {w.credit_limit.toLocaleString()}</span>}</> : "–"}
                        {w && w.credit_balance > 0 && <div className="muted small">+{w.credit_balance.toLocaleString()} bought</div>}
                      </td>
                      <td className="num">{w ? w.uploads : "–"}{w?.last_upload && <div className="muted small">last {daysAgo(w.last_upload)}</div>}</td>
                      <td className="nowrap">{formatDate(r.account.created_at)}</td>
                      <td className="nowrap">{daysAgo(r.account.last_sign_in)}</td>
                      <td className="right nowrap">
                        {w && editing !== rowKey && (
                          <Button className="secondary" onClick={() => setEditing(rowKey)}>Change plan</Button>
                        )}
                      </td>
                    </tr>
                    {w && editing === rowKey && (
                      <tr>
                        <td colSpan={8} style={{ background: "var(--surface-2)" }}>
                          <div className="small" style={{ marginBottom: 6 }}>Change the plan for <strong>{w.name}</strong></div>
                          <AdminPlanPicker workspace={w} onDone={() => setEditing(null)} />
                        </td>
                      </tr>
                    )}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
