import { useQuery } from "@tanstack/react-query";
import { useLayoutEffect } from "react";
import { Navigate, Route, Routes, useLocation, useNavigationType } from "react-router-dom";
import { api, ApiError, type Me } from "./api";
import { cachedMe, forgetMe, rememberMe } from "./session";
import ErrorBoundary from "./components/ErrorBoundary";
import Shell from "./components/Shell";
import AdminAccounts from "./pages/AdminAccounts";
import AdminIssues from "./pages/AdminIssues";
import AdminJobs from "./pages/AdminJobs";
import AdminOverview from "./pages/AdminOverview";
import AdminPaymentTest from "./pages/AdminPaymentTest"; // TEMPORARY
import AdminTenantDetail from "./pages/AdminTenantDetail";
import Analytics from "./pages/Analytics";
import Domain from "./pages/Domain";
import ReportPage from "./pages/report/ReportPage";
import Billing from "./pages/Billing";
import UsagePage from "./pages/UsagePage";
import Settings from "./pages/Settings";
import Theme from "./pages/Theme";
import Upload from "./pages/Upload";
import AdminTenants from "./pages/AdminTenants";
import AuditLog from "./pages/AuditLog";
import Home from "./pages/Home";
import Landing from "./pages/Landing";
import Legal from "./pages/Legal";
import Plans from "./pages/Plans";
import Pricing from "./pages/Pricing";
import InviteAccept from "./pages/InviteAccept";
import Jobs from "./pages/Jobs";
import Login from "./pages/Login";
import Mfa from "./pages/Mfa";
import Team from "./pages/Team";
import Verify from "./pages/Verify";
import { LEGAL_PAGES } from "./legal";
import { PUBLIC_HOME, workspacePath } from "./paths";
import { NotFound, OldAddress, WorkspaceGate } from "./workspace";

export function useMe() {
  return useQuery({
    queryKey: ["me"],
    queryFn: async () => {
      try {
        const me = await api<Me>("/api/auth/me");
        rememberMe(me);
        return me;
      } catch (e) {
        if (e instanceof ApiError && e.status === 401) { forgetMe(); return null; }
        throw e;
      }
    },
    initialData: cachedMe,
    initialDataUpdatedAt: 0,          // always re-check with the server straight away
    staleTime: 30_000,                // …but a sign-in that just fetched it needn't ask twice
  });
}

/** Shown only on a first visit, while the server confirms who you are. */
function ShellSkeleton() {
  return (
    <div className="shell skeleton-shell" aria-busy="true" aria-label="Opening your workspace">
      <aside className="sidebar"><div className="sk sk-logo" />{[0, 1, 2, 3, 4, 5].map((i) => <div key={i} className="sk sk-nav" />)}</aside>
      <main className="content"><div className="sk sk-title" /><div className="sk sk-line" /><div className="sk sk-card" /><div className="sk sk-card" /></main>
    </div>
  );
}

/** A link to another page opens it at the top (or at its #section), not at the scroll position
 *   of the page you left. Back and forward keep the browser's own scroll restoring. */
function ScrollOnPageChange() {
  const { pathname, hash } = useLocation();
  const how = useNavigationType();
  useLayoutEffect(() => {
    if (how === "POP") return;
    const target = hash ? document.getElementById(decodeURIComponent(hash.slice(1))) : null;
    if (target) target.scrollIntoView();
    else window.scrollTo(0, 0);
  }, [pathname]); // eslint-disable-line react-hooks/exhaustive-deps
  return null;
}

export default function App() {
  const { search, hash } = useLocation();
  return (
    <>
    <ScrollOnPageChange />
    <Routes>
      <Route path="/" element={<Navigate replace to={{ pathname: PUBLIC_HOME, search, hash }} />} />
      <Route path={PUBLIC_HOME} element={<Landing />} />
      <Route path="/pricing" element={<Pricing />} />
      {LEGAL_PAGES.map((p) => <Route key={p.key} path={p.path} element={<Legal page={p.key} />} />)}
      <Route path="/login" element={<Login />} />
      <Route path="/auth/verify" element={<Verify />} />
      <Route path="/invite" element={<InviteAccept />} />
      <Route path="/mfa" element={<Mfa />} />
      <Route path="/*" element={<Authenticated />} />
    </Routes>
    </>
  );
}

function Authenticated() {
  const me = useMe();
  const location = useLocation();
  if (me.isPending) return <ShellSkeleton />;
  if (me.isError && !me.data) return <p className="center error">Couldn't reach the server. Refresh to try again.</p>;
  if (!me.data) return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  if (!me.data.fully_authenticated) return <Navigate to="/mfa" replace />;

  const data = me.data;
  const first = data.tenants[0];
  return (
    <Shell me={data}>
      <ErrorBoundary resetKey={location.pathname}>
      <Routes>
        <Route
          index
          element={
            first ? (
              <Navigate to={workspacePath(first.slug)} replace />
            ) : data.user.is_platform_admin ? (
              <Navigate to="/admin/overview" replace />
            ) : (
              <Navigate to="/login" replace />
            )
          }
        />
        {/* Old addresses (/t/{workspace id}/...) open the same page at its address today. */}
        <Route path="t/:tenantId/*" element={<OldAddress />} />
        {data.user.is_platform_admin && (
          <>
            <Route path="admin" element={<Navigate to="/admin/overview" replace />} />
            <Route path="admin/overview" element={<AdminOverview />} />
            <Route path="admin/accounts" element={<AdminAccounts />} />
            <Route path="admin/tenants" element={<AdminTenants />} />
            <Route path="admin/tenants/:ref" element={<AdminTenantDetail />} />
            <Route path="admin/jobs" element={<AdminJobs />} />
            <Route path="admin/issues" element={<AdminIssues />} />
            <Route path="admin/payment-test" element={<AdminPaymentTest />} />
          </>
        )}
        <Route path=":ws" element={<WorkspaceGate />}>
          <Route index element={<Navigate to="reports" replace />} />
          <Route path="reports" element={<Home />} />
          <Route path="reports/:report/:step?" element={<ReportPage />} />
          <Route path="upload" element={<Upload />} />
          <Route path="brand" element={<Theme />} />
          <Route path="domain" element={<Domain />} />
          <Route path="analytics" element={<Analytics />} />
          <Route path="settings" element={<Settings />} />
          <Route path="usage" element={<UsagePage />} />
          <Route path="billing" element={<Billing />} />
          <Route path="plans" element={<Plans />} />
          <Route path="team" element={<Team />} />
          <Route path="audit-log" element={<AuditLog />} />
          <Route path="jobs" element={<Jobs />} />
          <Route path="*" element={<NotFound />} />
        </Route>
        <Route path="*" element={<NotFound />} />
      </Routes>
      </ErrorBoundary>
    </Shell>
  );
}
