import { useMutation, useQuery } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { api, put } from "../api";
import {
  daysAgo, formatDate, PLAN_NAME, planSummary, type AdminAccount, type AdminWorkspace, type PlanStateKey,
} from "../adminAccounts";
import AdminPlanPicker, { useRefreshAdmin } from "../components/AdminPlanPicker";
import { Button, SkeletonRows } from "../components/Spinner";

interface Overview {
  counts: {
    accounts: number; accounts_7d: number; workspaces: number; trial: number; trial_ended: number; paid: number;
    suspended: number; upgrade_requests: number; uploads_7d: number; uploads_30d: number; failed_jobs_7d: number;
    credits_month: number; revenue_month_inr: number; payments_month: number;
  };
  plans: Record<string, number>;
  upgrade_requests: AdminWorkspace[];
  trials_ending: AdminWorkspace[];
  trials_ended: AdminWorkspace[];
  recent_signups: (AdminAccount & { workspace: { id: string; slug: string; name: string; plan: string | null; state: PlanStateKey } | null })[];
}

function Stat({ n, label, to, note }: { n: ReactNode; label: string; to?: string; note?: ReactNode }) {
  const body = <><span className="stat-n">{n}</span><span className="stat-l">{label}</span>{note && <span className="muted small">{note}</span>}</>;
  return to ? <Link className="stat" to={to} style={{ textDecoration: "none", color: "inherit" }}>{body}</Link> : <div className="stat">{body}</div>;
}

export default function AdminOverview() {
  const q = useQuery({ queryKey: ["admin-overview"], queryFn: () => api<Overview>("/api/admin/overview"), refetchInterval: 60_000 });
  if (q.isPending) return <><h1>Overview</h1><SkeletonRows label="Loading the overview" /></>;
  if (q.isError) return <p className="error">{q.error.message}</p>;
  const d = q.data;
  const c = d.counts;
  const planMix = Object.entries(d.plans).sort((a, b) => b[1] - a[1])
    .map(([k, n]) => `${PLAN_NAME[k] ?? (k === "none" ? "No plan" : k)} ${n}`).join(" · ");

  return (
    <>
      <div className="page-head">
        <div><h1>Overview</h1><p className="muted small">PublishPDF across every workspace. Workspaces by plan: {planMix || "none yet"}.</p></div>
        <Link className="button secondary" to="/admin/accounts">All accounts</Link>
      </div>

      <div className="stat-row" style={{ marginBottom: 12 }}>
        <Stat n={c.accounts} label="Accounts" to="/admin/accounts" note={c.accounts_7d ? `+${c.accounts_7d} this week` : "none new this week"} />
        <Stat n={c.workspaces} label="Workspaces" to="/admin/tenants" note={c.suspended ? `${c.suspended} suspended` : undefined} />
        <Stat n={c.trial} label="On free trial" to="/admin/accounts?show=trial" />
        <Stat n={c.trial_ended} label="Trial ended, no plan" to="/admin/accounts?show=trial_ended" />
        <Stat n={c.paid} label="On a paid plan" to="/admin/accounts?show=paid" />
        <Stat n={c.upgrade_requests} label="Upgrade requests" to="/admin/accounts?show=requested" />
      </div>
      <div className="stat-row" style={{ marginBottom: 20 }}>
        <Stat n={c.uploads_7d} label="PDFs uploaded, 7 days" note={`${c.uploads_30d} in 30 days`} />
        <Stat n={c.failed_jobs_7d} label="Failed jobs, 7 days" to="/admin/jobs" />
        <Stat n={c.credits_month.toLocaleString()} label="AI credits used this month" />
        <Stat n={`₹${c.revenue_month_inr.toLocaleString("en-IN")}`} label="Paid this month"
          note={`${c.payments_month} payment${c.payments_month === 1 ? "" : "s"}`} />
      </div>

      <WorkspaceList title="Upgrade requests" empty="Nobody is waiting for an upgrade." items={d.upgrade_requests}
        extra={(w) => <>wants <strong>{PLAN_NAME[w.requested!] ?? w.requested}</strong>{w.requested_at && ` · asked ${daysAgo(w.requested_at)}`}</>}
        action={(w) => <ApproveRequest w={w} />} />
      <WorkspaceList title={`Trials ending in the next 3 days`} empty="No trials end in the next 3 days." items={d.trials_ending}
        extra={(w) => planSummary(w).detail} />
      <WorkspaceList title="Trials ended without a plan" empty="No ended trials." items={d.trials_ended}
        extra={(w) => planSummary(w).detail} />

      <div className="card">
        <div className="card-head"><h2>Recent sign-ups</h2><Link className="small" to="/admin/accounts">See all</Link></div>
        {d.recent_signups.length === 0 ? <p className="muted">No accounts yet.</p> : (
          <div className="table-scroll"><table>
            <thead><tr><th scope="col">Account</th><th scope="col">Workspace</th><th scope="col">Plan</th><th scope="col">Joined</th><th scope="col">Last sign-in</th></tr></thead>
            <tbody>{d.recent_signups.map((a) => (
              <tr key={a.id}>
                <td>{a.email}{a.name && <div className="muted small">{a.name}</div>}</td>
                <td>{a.workspace ? <Link to={`/admin/tenants/${a.workspace.slug}`}>{a.workspace.name}</Link> : <span className="muted small">No workspace yet</span>}</td>
                <td className="small">{a.workspace ? (a.workspace.state === "paid" ? PLAN_NAME[a.workspace.plan ?? ""] : a.workspace.state === "trial" ? "Free trial" : a.workspace.state === "trial_ended" ? "Trial ended" : PLAN_NAME[a.workspace.plan ?? ""] ?? "–") : "–"}</td>
                <td className="nowrap">{formatDate(a.created_at)}</td>
                <td className="nowrap">{daysAgo(a.last_sign_in)}</td>
              </tr>))}</tbody>
          </table></div>
        )}
      </div>
    </>
  );
}

/** A card listing workspaces, each with its members' emails, usage and a way to change its plan. */
function WorkspaceList({ title, empty, items, extra, action }: {
  title: string; empty: string; items: AdminWorkspace[];
  extra: (w: AdminWorkspace) => ReactNode; action?: (w: AdminWorkspace) => ReactNode;
}) {
  const [editing, setEditing] = useState<string | null>(null);
  return (
    <div className="card">
      <div className="card-head"><h2>{title} <span className="count">{items.length}</span></h2></div>
      {items.length === 0 ? <p className="muted small">{empty}</p> : (
        <div className="table-scroll"><table>
          <thead><tr><th scope="col">Workspace</th><th scope="col">People</th><th scope="col">Status</th><th scope="col" className="num">Credits used</th><th scope="col" className="num">PDFs</th><th scope="col"><span className="sr-only">Actions</span></th></tr></thead>
          <tbody>{items.map((w) => (
            editing === w.id ? (
              <tr key={w.id}><td colSpan={6} style={{ background: "var(--surface-2)" }}>
                <div className="small" style={{ marginBottom: 6 }}>Change the plan for <strong>{w.name}</strong></div>
                <AdminPlanPicker workspace={w} onDone={() => setEditing(null)} />
              </td></tr>
            ) : (
              <tr key={w.id}>
                <td><Link to={`/admin/tenants/${w.slug}`}>{w.name}</Link><div className="muted small mono">{w.slug}</div></td>
                <td className="small">{(w.emails ?? []).join(", ") || <span className="muted">–</span>}</td>
                <td className="small">{extra(w)}</td>
                <td className="num">{w.credits_used.toLocaleString()}{w.credit_limit !== null && <span className="muted small"> / {w.credit_limit.toLocaleString()}</span>}</td>
                <td className="num">{w.uploads}</td>
                <td className="right nowrap">
                  {action?.(w)}{" "}
                  <Button className="secondary" onClick={() => setEditing(w.id)}>Change plan</Button>
                </td>
              </tr>
            )
          ))}</tbody>
        </table></div>
      )}
    </div>
  );
}

/** Give the workspace the plan it asked for, in one click (Enterprise needs its credits set: use Change plan). */
function ApproveRequest({ w }: { w: AdminWorkspace }) {
  const refresh = useRefreshAdmin();
  const go = useMutation({ mutationFn: () => put(`/api/admin/tenants/${w.id}/plan`, { plan: w.requested }), onSuccess: refresh });
  if (!w.requested || w.requested === "enterprise") return null;
  return (
    <>
      <Button className="primary" busy={go.isPending} busyLabel="Saving the plan"
        onClick={() => { if (window.confirm(`Put ${w.name} on the ${PLAN_NAME[w.requested!]} plan? It runs until you change it, and nobody is charged.`)) go.mutate(); }}>
        Give {PLAN_NAME[w.requested] ?? w.requested}
      </Button>
      {go.isError && <span className="error small"> {go.error.message}</span>}
    </>
  );
}
