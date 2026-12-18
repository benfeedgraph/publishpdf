import { forgetMe } from "../session";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { Link, NavLink, useNavigate } from "react-router-dom";
import { api, post, ROLE_LABEL, type Me } from "../api";
import type { PlanState } from "../pages/Credits";
import { IconBuilding, IconChart, IconDesign, IconGauge, IconGlobe, IconHistory, IconLayers, IconList, IconLock, IconLogout, IconReceipt, IconReports, IconShield, IconSidebar, IconSliders, IconUsers } from "./Icons";
import { Logo, Mark } from "./Brand";
import { Button } from "./Spinner";
import TrialBanner from "./TrialBanner";
import ThemeToggle from "./ThemeToggle";
import { PUBLIC_HOME, workspacePath } from "../paths";
import { useWorkspace } from "../workspace";
import { useBuildWatcher } from "../pages/report/buildNotice";

export default function Shell({ me, children }: { me: Me; children: ReactNode }) {
  // The workspace in the address (/{slug}/...), else your first one.
  const ws = useWorkspace().workspace ?? me.tenants[0];
  const tenantId = ws?.id;
  const slug = ws?.slug;
  const tenant = me.tenants.find((t) => t.id === tenantId);
  const isAdmin = me.user.is_platform_admin || tenant?.role === "client_admin";
  const navigate = useNavigate();
  const qc = useQueryClient();
  useBuildWatcher();          // "your web page is ready" from any page, for builds started here
  // What the plan unlocks: a locked page shows a lock in the sidebar (it opens, and offers the plans).
  const plan = useQuery({ queryKey: ["plan", tenantId], queryFn: () => api<PlanState>(`/api/tenants/${tenantId}/plan`), enabled: !!tenantId });
  const domainLocked = plan.data?.features?.custom_domain === false;

  const [leaving, setLeaving] = useState(false);
  // The sidebar can fold to its icons; the choice is remembered in this browser only.
  const [collapsed, setCollapsed] = useState(() => { try { return window.localStorage.getItem("ppdf:sidebar") === "collapsed"; } catch { return false; } });
  const toggle = () => setCollapsed((c) => { try { window.localStorage.setItem("ppdf:sidebar", c ? "open" : "collapsed"); } catch { /* private mode */ } return !c; });
  async function signOut() {
    setLeaving(true);
    try { await post("/api/auth/logout"); } finally { setLeaving(false); }
    forgetMe();
    qc.clear();
    navigate("/login");
  }
  const initial = (me.user.name || me.user.email).slice(0, 1).toUpperCase();

  return (
    <div className={`shell ${collapsed ? "collapsed" : ""}`}>
      <aside className="sidebar">
        <div className="brand">
          <Link to={PUBLIC_HOME} className="brand-home" title="PublishPDF website" aria-label="PublishPDF website">
            {collapsed ? <Mark size={26} className="brand-mark" /> : <Logo size={17} />}
          </Link>
          <button type="button" className="sidebar-toggle" onClick={toggle} aria-expanded={!collapsed}
            aria-label={collapsed ? "Open the sidebar" : "Fold the sidebar"} title={collapsed ? "Open the sidebar" : "Fold the sidebar"}><IconSidebar /></button>
        </div>
        {me.tenants.length > 1 && (
          <label className="ws-switch">
            <span className="sr-only">Workspace</span>
            <select value={slug ?? ""} onChange={(e) => navigate(workspacePath(e.target.value))}>
              {me.tenants.map((t) => <option key={t.id} value={t.slug}>{t.name}</option>)}
            </select>
          </label>
        )}
        {slug && (
          <nav className="nav" aria-label="Workspace">
            <NavLink end to={workspacePath(slug)} title={collapsed ? "PDFs" : undefined}><IconReports /> <span className="nav-text">PDFs</span></NavLink>
            <NavLink to={workspacePath(slug, "brand")} title={collapsed ? "Brand & design" : undefined}><IconDesign /> <span className="nav-text">Brand & design</span></NavLink>
            <NavLink to={workspacePath(slug, "domain")} title={collapsed ? "Domain" : undefined}><IconGlobe /> <span className="nav-text">Domain</span>
              {domainLocked && <span className="nav-lock nav-text" title={`Needs the ${plan.data?.feature_plans?.custom_domain ?? "Starter"} plan`} aria-label="Locked on your plan"><IconLock size={14} /></span>}</NavLink>
            <NavLink to={workspacePath(slug, "analytics")} title={collapsed ? "Analytics" : undefined}><IconChart /> <span className="nav-text">Analytics</span></NavLink>
            <NavLink to={workspacePath(slug, "team")} title={collapsed ? "Team" : undefined}><IconUsers /> <span className="nav-text">Team</span></NavLink>
            <NavLink to={workspacePath(slug, "usage")} title={collapsed ? "Usage" : undefined}><IconGauge /> <span className="nav-text">Usage</span></NavLink>
            <NavLink to={workspacePath(slug, "plans")} title={collapsed ? "Plans" : undefined}><IconLayers /> <span className="nav-text">Plans</span></NavLink>
            <NavLink to={workspacePath(slug, "billing")} title={collapsed ? "Billing" : undefined}><IconReceipt /> <span className="nav-text">Billing</span></NavLink>
            <NavLink to={workspacePath(slug, "settings")} title={collapsed ? "Settings" : undefined}><IconSliders /> <span className="nav-text">Settings</span></NavLink>
            {isAdmin && <NavLink to={workspacePath(slug, "audit-log")} title={collapsed ? "Audit log" : undefined}><IconHistory /> <span className="nav-text">Audit log</span></NavLink>}
          </nav>
        )}
        {me.user.is_platform_admin && (
          <nav className="nav" aria-label="Platform admin">
            <div className="nav-label">Platform admin</div>
            <NavLink to="/admin/overview" title={collapsed ? "Overview" : undefined}><IconGauge /> <span className="nav-text">Overview</span></NavLink>
            <NavLink to="/admin/accounts" title={collapsed ? "Accounts" : undefined}><IconUsers /> <span className="nav-text">Accounts</span></NavLink>
            <NavLink to="/admin/tenants" title={collapsed ? "Workspaces" : undefined}><IconBuilding /> <span className="nav-text">Workspaces</span></NavLink>
            <NavLink to="/admin/jobs" title={collapsed ? "Job queue" : undefined}><IconList /> <span className="nav-text">Job queue</span></NavLink>
            <NavLink to="/admin/issues" title={collapsed ? "Validation quality" : undefined}><IconShield /> <span className="nav-text">Validation quality</span></NavLink>
          </nav>
        )}
        <div className="sidebar-foot">
          <span className="avatar" aria-hidden>{initial}</span>
          <div className="who">
            <div className="email" title={me.user.email}>{me.user.name || me.user.email}</div>
            {tenant && <div className="muted small">{ROLE_LABEL[tenant.role]}</div>}
          </div>
          <ThemeToggle />
          <Button className="link" busy={leaving} busyLabel="Signing out" onClick={signOut} title="Sign out" aria-label="Sign out"><IconLogout /></Button>
        </div>
      </aside>
      <main className="content">
        {tenantId && slug && <TrialBanner tenantId={tenantId} slug={slug} />}
        {children}
      </main>
    </div>
  );
}
