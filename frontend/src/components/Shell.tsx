import { forgetMe } from "../session";
import { useQueryClient } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { Link, NavLink, useLocation, useMatch, useNavigate } from "react-router-dom";
import { post, ROLE_LABEL, type Me } from "../api";
import { KEEP_V1_PAGES, pageOf, workspacePath } from "../links";
import Onboarding from "../onboarding/Onboarding";
import { OnboardingProvider, useOnboarding } from "../onboarding/store";
import { IconBuilding, IconCard, IconChart, IconDesign, IconGear, IconGlobe, IconList, IconLogout, IconReports, IconShield, IconSidebar, IconSparkle, IconUpload, IconUsers } from "./Icons";
import { Button } from "./Spinner";

export default function Shell({ me, children }: { me: Me; children: ReactNode }) {
  return <OnboardingProvider userId={me.user.id}><ShellInner me={me}>{children}</ShellInner></OnboardingProvider>;
}

/** Sidebar help card: replay the tour or reopen the getting-started checklist. */
function HelpCard({ collapsed }: { collapsed: boolean }) {
  const ob = useOnboarding()!;
  if (collapsed) return (
    <button type="button" className="help-mini" title="Take the product tour" aria-label="Take the product tour" onClick={() => ob.startTour("dashboard")}>?</button>
  );
  return (
    <div className="help-card">
      <p className="help-t">New to PublishPDF?</p>
      <p className="help-s">A one-minute tour of upload → verify → design → publish.</p>
      <div className="help-actions">
        <button type="button" className="link" onClick={() => ob.startTour("dashboard")}>Take the tour</button>
        <button type="button" className="link muted" onClick={() => { ob.update({ checklistHidden: false }); ob.setChecklistOpen(true); }}>Checklist</button>
      </div>
    </div>
  );
}

function ShellInner({ me, children }: { me: Me; children: ReactNode }) {
  const match = useMatch("/t/:tenantId/*");
  const tenantId = match?.params.tenantId ?? me.tenants[0]?.id;
  const tenant = me.tenants.find((t) => t.id === tenantId);
  const isAdmin = me.user.is_platform_admin || tenant?.role === "client_admin";
  const navigate = useNavigate();
  const qc = useQueryClient();
  // Usage and Billing keep today's look exactly, in every theme (see theme-folio.css).
  const page = pageOf(useLocation().pathname);
  const keepV1 = !!page && KEEP_V1_PAGES.has(page);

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
          {collapsed
            ? <img className="brand-mark" src="/brand/publishpdf-mark-color.svg" alt="PublishPDF" width="26" height="26" />
            : <img src="/brand/publishpdf-logo-full-color.svg" alt="PublishPDF" width="148" height="32" />}
          <button type="button" className="sidebar-toggle" onClick={toggle} aria-expanded={!collapsed}
            aria-label={collapsed ? "Open the sidebar" : "Fold the sidebar"} title={collapsed ? "Open the sidebar" : "Fold the sidebar"}><IconSidebar /></button>
        </div>
        {me.tenants.length > 1 && (
          <label className="ws-switch">
            <span className="sr-only">Workspace</span>
            <select value={tenantId ?? ""} onChange={(e) => navigate(`/t/${e.target.value}`)}>
              {me.tenants.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
            </select>
          </label>
        )}
        {tenantId && (
          <Link to={workspacePath(tenantId, "upload")} className="button primary new-report" title={collapsed ? "New report" : undefined}><IconUpload size={16} /> <span className="nav-text">New report</span></Link>
        )}
        {tenantId && (
          <nav className="nav" aria-label="Workspace">
            <div className="nav-label">Publish</div>
            <NavLink end to={`/t/${tenantId}`} title={collapsed ? "Reports" : undefined}><IconReports /> <span className="nav-text">Reports</span></NavLink>
            <NavLink to={`/t/${tenantId}/theme`} title={collapsed ? "Brand & design" : undefined}><IconDesign /> <span className="nav-text">Brand & design</span></NavLink>
            <NavLink to={`/t/${tenantId}/domain`} title={collapsed ? "Domain" : undefined}><IconGlobe /> <span className="nav-text">Domain</span></NavLink>
            <NavLink to={`/t/${tenantId}/analytics`} title={collapsed ? "Analytics" : undefined}><IconChart /> <span className="nav-text">Analytics</span></NavLink>
            <div className="nav-label">Workspace</div>
            <NavLink to={`/t/${tenantId}/team`} title={collapsed ? "Team" : undefined}><IconUsers /> <span className="nav-text">Team</span></NavLink>
            <NavLink to={`/t/${tenantId}/usage`} title={collapsed ? "Usage" : undefined}><IconSparkle /> <span className="nav-text">Usage</span></NavLink>
            <NavLink to={`/t/${tenantId}/billing`} title={collapsed ? "Billing" : undefined}><IconCard /> <span className="nav-text">Billing</span></NavLink>
            <NavLink to={`/t/${tenantId}/settings`} title={collapsed ? "Settings" : undefined}><IconGear /> <span className="nav-text">Settings</span></NavLink>
            {isAdmin && <NavLink to={`/t/${tenantId}/audit`} title={collapsed ? "Audit log" : undefined}><IconShield /> <span className="nav-text">Audit log</span></NavLink>}
          </nav>
        )}
        {me.user.is_platform_admin && (
          <nav className="nav" aria-label="Platform admin">
            <div className="nav-label">Platform admin</div>
            <NavLink to="/admin/tenants" title={collapsed ? "Tenants" : undefined}><IconBuilding /> <span className="nav-text">Tenants</span></NavLink>
            <NavLink to="/admin/jobs" title={collapsed ? "Job queue" : undefined}><IconList /> <span className="nav-text">Job queue</span></NavLink>
            <NavLink to="/admin/issues" title={collapsed ? "Validation quality" : undefined}><IconShield /> <span className="nav-text">Validation quality</span></NavLink>
          </nav>
        )}
        {tenantId && <HelpCard collapsed={collapsed} />}
        <div className="sidebar-foot">
          <span className="avatar" aria-hidden>{initial}</span>
          <div className="who">
            <div className="email" title={me.user.email}>{me.user.name || me.user.email}</div>
            {tenant && <div className="muted small">{ROLE_LABEL[tenant.role]}</div>}
          </div>
          <Button className="link" busy={leaving} busyLabel="Signing out" onClick={signOut} title="Sign out" aria-label="Sign out"><IconLogout /></Button>
        </div>
      </aside>
      {keepV1
        ? <main className="content ui-v1">{children}</main>
        : <main className="content"><div className="sheet">{children}</div></main>}
      <Onboarding tenantId={tenantId} />
    </div>
  );
}
