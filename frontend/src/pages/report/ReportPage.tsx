import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api, ApiError, del, DESIGN_SOURCE_LABEL, designSourceOf, put, REPORT_TYPE_LABEL, toDecide, useTenantRole, type Report, type VersionDetail } from "../../api";
import { useMe } from "../../App";
import DesignPicker, { type DesignDraft, type ThemeT } from "../../components/DesignPicker";
import PreviewTab, { PublishPanel } from "./PreviewTab";
import SchemaTab from "./SchemaTab";
import ValidationTab, { issuesQuery } from "./ValidationTab";
import VerifyStep from "./VerifyStep";
import VersionsTab from "./VersionsTab";
import { IconCheck } from "../../components/Icons";
import { Button, Loading, Spinner } from "../../components/Spinner";
import WizardFooter from "./WizardFooter";
import { StatusChip, type Tone } from "../../components/ui";
import { STEP, STEPS, type StepKey as Step } from "../../steps";
import { reportPath, workspacePath } from "../../paths";
import { NotFound, useTenantId, useWorkspaceSlug } from "../../workspace";

// The steps' names, numbers and order come from one definition (backend/app/steps.py).
const STEP_ORDER: Step[] = STEPS.map((s) => s.key);
export const STATUS_CLASS: Record<string, string> = {
  processing: "warn", failed: "bad", needs_review: "info", validation_issues: "bad", published: "ok", superseded: "",
};

export default function ReportPage() {
  // /{workspace}/reports/{report}[/{step}][?version=3][&item=12]
  const { report: reportRef = "", step: stepInPath } = useParams();
  const tenantId = useTenantId();
  const ws = useWorkspaceSlug();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const location = useLocation();
  const qc = useQueryClient();
  const me = useMe().data;
  const { isAdmin } = useTenantRole(me, tenantId);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  // The report the address names: from the workspace's list when it's loaded, else asked by name.
  const ref = useQuery({
    queryKey: ["report-ref", tenantId, reportRef],
    queryFn: async () => (await api<Report>(`/api/tenants/${tenantId}/reports/by-slug/${encodeURIComponent(reportRef)}`)).id,
    initialData: () => qc.getQueryData<{ reports: Report[] }>(["reports", tenantId])?.reports.find((r) => (r.slug ?? r.id) === reportRef)?.id,
    staleTime: Infinity,
  });
  const reportId = ref.data;
  const remove = useMutation({
    mutationFn: () => del(`/api/tenants/${tenantId}/reports/${reportId}`),
    onSuccess: async () => {
      await qc.invalidateQueries({ queryKey: ["reports", tenantId] });
      navigate(workspacePath(ws));
    },
    onError: (e: Error) => setDeleteError(e.message),
  });
  const report = useQuery({
    queryKey: ["report", reportId],
    queryFn: () => api<Report>(`/api/tenants/${tenantId}/reports/${reportId}`),
    enabled: !!reportId,
    refetchInterval: (q) => (q.state.data?.versions?.[0]?.status === "processing" ? 2500 : false),
  });
  // The newest version has no ?version in the address; an older one is ?version=<its number>.
  const versions = report.data?.versions ?? [];
  const asked = params.get("version");
  const shown = (asked ? versions.find((x) => String(x.version_no) === asked) : undefined) ?? versions[0];
  const versionId = shown?.id;
  const older = shown && shown.id !== versions[0]?.id ? shown.version_no : undefined;
  const version = useQuery({
    queryKey: ["version", versionId],
    queryFn: async () => {
      const next = await api<VersionDetail>(`/api/tenants/${tenantId}/reports/${reportId}/versions/${versionId}`);
      const prev = qc.getQueryData<VersionDetail>(["version", versionId]);
      // A re-check started or finished: load the review list for the new state before
      // showing it, so the numbers, the agent cards and the list all change at once.
      if (prev && (prev.status !== next.status || prev.schema_sha256 !== next.schema_sha256))
        await qc.prefetchQuery(issuesQuery(tenantId!, reportId!, next));
      return next;
    },
    enabled: !!versionId && !!reportId,
    refetchInterval: (q) => (q.state.data?.status === "processing" ? 1500 : false),
  });
  const v = version.data;
  const blocked = !!v && (v.status === "validation_issues" || v.status === "failed");
  // Opened fresh: Step 1 until it's done, then Design (Review only once you've been there).
  const defaultStep: Step = !v || v.status === "processing" || blocked ? "verify" : v.published_at ? "publish"
    : reachedStep(v.id) >= STEP_ORDER.indexOf("review") ? "review" : "design";
  // An unknown step (an old link, say) opens the step this version is at.
  const askedStep = (stepInPath ?? null) as Step | null;
  const step: Step = askedStep && STEP_ORDER.includes(askedStep) ? askedStep : defaultStep;
  // Where a step is: this report's address with the step, the version when it's an older one,
  // the item picked on the review list, and a tab when one is asked for.
  const stepAddress = (s: Step, tab?: string) => {
    const n = new URLSearchParams(params);
    for (const k of ["version", "tab"]) n.delete(k);
    if (older !== undefined) n.set("version", String(older));
    if (tab) n.set("tab", tab);
    const q = n.toString();
    return { pathname: reportPath(ws, report.data ?? reportRef, s), search: q ? `?${q}` : "" };
  };
  const go = (s: Step, tab?: string) => { navigate(stepAddress(s, tab)); window.scrollTo(0, 0); };
  // Once a step is on screen it stays there: a re-check finishing (a status change) never
  // moves you to another step. The step goes into the address; you move on with the buttons.
  // An address naming the newest version, or none that exists, drops its ?version.
  const pinned = !!v && askedStep === step && (asked ?? undefined) === (older === undefined ? undefined : String(older));
  useEffect(() => {
    if (!v || pinned) return;
    const to = stepAddress(step, params.get("tab") ?? undefined);
    if (to.pathname !== location.pathname || to.search !== location.search) navigate(to, { replace: true });
  });
  useEffect(() => { if (v) rememberStep(v.id, STEP_ORDER.indexOf(step)); }, [v, step]);

  // a report this workspace doesn't have reads as an address that doesn't exist
  if (ref.isError) return ref.error instanceof ApiError && ref.error.status === 404 ? <NotFound /> : <p className="error">{ref.error.message}</p>;
  if (report.isPending) return <><div className="sk sk-title" /><div className="sk sk-line" /><div className="sk sk-block" /></>;
  // A failed background refresh keeps the page as it was (the next poll retries); only a
  // report that never loaded shows the error.
  if (!report.data) return (
    <div className="card" role="alert">
      <p className="error" style={{ marginTop: 0 }}>{report.error?.message ?? "This report couldn't be loaded."}</p>
      <Button className="secondary" busy={report.isFetching} busyLabel="Trying again" onClick={() => report.refetch()}>Try again</Button>
    </div>
  );
  const r = report.data;
  const verifyDone = !!v && !["processing", "failed", "validation_issues"].includes(v.status);
  const at = STEP_ORDER.indexOf(step);
  // Design is optional: once you've moved past it, the workspace design is the choice. It is
  // never shown done while Step 1 still has items to resolve.
  const source = designSourceOf(v, r);
  const steps: { key: Step; sub: string; state: "done" | "blocked" | "" }[] = [
    { key: "verify", sub: v?.status === "processing" ? "In progress" : blocked ? (v?.status === "failed" ? "Failed" : `${v ? toDecide(v) : ""} to resolve`) : "All figures checked", state: verifyDone ? "done" : blocked ? "blocked" : "" },
    { key: "design", sub: DESIGN_SOURCE_LABEL[source] ?? "Workspace design", state: verifyDone && (r.theme_override || at > 1) ? "done" : "" },
    { key: "review", sub: "Check it against the PDF", state: v?.published_at || (verifyDone && at > 2) ? "done" : "" },
    { key: "publish", sub: v?.is_live ? "Live" : r.live_version_id ? "Older version live" : "Not published", state: v?.is_live ? "done" : "" },
  ];
  const back = at > 0 ? { label: STEP[STEP_ORDER[at - 1]].title, onClick: () => go(STEP_ORDER[at - 1]) } : undefined;

  return (
    <>
      <nav className="folio-crumbs" aria-label="Breadcrumb"><Link to={workspacePath(ws)}>Reports</Link><span>{r.period_label} {REPORT_TYPE_LABEL[r.report_type]}</span></nav>
      <div className="page-head report-head">
        <div className="report-head-main">
          <div className="report-cover" aria-hidden>
            {v?.schema_sha256 && <img alt="" src={`/api/tenants/${tenantId}/reports/${r.id}/versions/${v.id}/thumb.webp`} onError={(e) => { e.currentTarget.style.display = "none"; }} />}
          </div>
          <div>
            <h1>{r.period_label} {REPORT_TYPE_LABEL[r.report_type]}</h1>
            <p className="meta-chips">
              <span className="mchip strong">{r.company_name}</span>
              <span className="mchip">{r.currency}</span>
              <span className="mchip">{r.reporting_unit}</span>
              {v?.page_count ? <span className="mchip">{v.page_count} pages</span> : null}
              {v && <VersionChip v={v} />}
            </p>
          </div>
        </div>
        <div className="btn-row">
          {isAdmin && (
            <Button className="link danger-link small" type="button" busy={remove.isPending} busyLabel="Deleting" onClick={() => {
              const name = `${r.period_label} ${REPORT_TYPE_LABEL[r.report_type]}`;
              const live = r.live_version_id ? " It will also come off your public site." : "";
              if (confirm(`Delete ${name}?${live} The audit log keeps a record of this.`)) remove.mutate();
            }}>
              Delete report
            </Button>
          )}
        </div>
      </div>
      {deleteError && <p className="error" role="alert">{deleteError}</p>}

      <nav className="stepper folio-stepper" aria-label="Steps" data-tour="stepper">
        {steps.map((s, i) => {
          const current = step === s.key;
          const said = current ? "current step" : s.state === "done" ? "done" : s.state === "blocked" ? "needs attention" : "not started";
          return (
            <button key={s.key} className={`step tone-${s.key} ${current ? "active" : ""} ${s.state}`} onClick={() => go(s.key)} aria-current={current ? "step" : undefined}>
              <span className={`step-n ${!current && !s.state && i > at ? "upcoming" : ""}`} aria-hidden>
                {s.state === "done" ? <IconCheck size={14} /> : s.state === "blocked" ? "!" : i + 1}
              </span>
              <span><span className="step-t">{STEP[s.key].title}</span><span className="sr-only"> ({said})</span><br /><span className="step-s">{s.sub}</span></span>
            </button>
          );
        })}
      </nav>
      <div className="step-eyebrow">
        <p className="small muted">{STEP[step].help}</p>
      </div>

      {(report.isError || version.isError) && (
        <p className="callout warn small" role="status">Lost touch with the server for a moment. Retrying automatically; nothing you've done is lost.</p>
      )}
      {!v && version.isError && <p className="error">{version.error.message}</p>}
      {!v && !version.isError && <Loading label="Loading this version" />}
      <div data-tour="step-body">
      {v && step === "verify" && <VerifyStep tenantId={tenantId!} report={r} version={v} onContinue={() => go("design")} />}
      {v && step === "design" && <DesignStep tenantId={tenantId!} report={r} versionId={v.id} isAdmin={isAdmin} back={back} onDone={() => go("review")} />}
      {v && step === "review" && <ReviewStep tenantId={tenantId!} report={r} version={v} back={back} onContinue={() => go("publish")} />}
      {v && step === "publish" && <PublishStep tenantId={tenantId!} report={r} version={v} isAdmin={isAdmin} back={back} onGo={go} />}
      </div>
    </>
  );
}

/** Where this version is, as one status chip (a dot, never a spinner). */
function VersionChip({ v }: { v: VersionDetail }) {
  const [tone, text]: [Tone, string] = v.is_live ? ["publish", "Live"]
    : v.status === "processing" ? ["processing", "Checking figures"]
    : v.status === "failed" ? ["issue", "Failed"]
    : v.status === "validation_issues" ? ["issue", "Needs your decision"]
    : v.published_at ? ["neutral", "Replaced by a newer version"]
    : ["review", "Ready for review"];
  return <StatusChip tone={tone} pulse={v.status === "processing"}>{text}</StatusChip>;
}

// The furthest step opened for each version, in this browser only (a fresh open of a report
// whose Step 1 is done goes to Design unless Review was reached before).
const reachedKey = (vid: string) => `ppdf:reached:${vid}`;
function reachedStep(vid: string): number {
  try { return Number(localStorage.getItem(reachedKey(vid)) ?? -1); } catch { return -1; }
}
function rememberStep(vid: string, at: number) {
  try { if (at > reachedStep(vid)) localStorage.setItem(reachedKey(vid), String(at)); } catch { /* storage off: fine */ }
}

type Back = { label: string; onClick: () => void } | undefined;

function DesignStep({ tenantId, report, versionId, isAdmin, back, onDone }: { tenantId: string; report: Report; versionId: string; isAdmin: boolean; back: Back; onDone: () => void }) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const ws = useWorkspaceSlug();
  const [err, setErr] = useState<string | null>(null);
  // What the picker currently shows; "dirty" means it differs from the design already applied.
  const [draft, setDraft] = useState<DesignDraft | null>(null);
  const settings = useQuery({ queryKey: ["settings", tenantId], queryFn: () => api<{ theme: ThemeT }>(`/api/tenants/${tenantId}/settings`) });
  const apply = useMutation({
    mutationFn: async ({ theme, makeDefault, mode }: { theme: ThemeT; makeDefault: boolean; mode: string }) => {
      if (makeDefault) await put(`/api/tenants/${tenantId}/theme`, { mode, theme });
      const { logo: _logo, ...override } = theme;
      return put<{ version_id: string | null }>(`/api/tenants/${tenantId}/reports/${report.id}/theme`, { theme_override: override });
    },
    onSuccess: async (res) => {
      await Promise.all(["report", "version", "settings", "reports"].map((k) => qc.invalidateQueries({ queryKey: [k] })));
      if (res.version_id) {
        // the version the design went into (a new one is the newest: no ?version)
        const fresh = qc.getQueryData<Report>(["report", report.id])?.versions ?? [];
        const built = fresh.find((x) => x.id === res.version_id);
        navigate(reportPath(ws, report, "review", { version: built && built.id !== fresh[0]?.id ? built.version_no : undefined }));
      }
      else onDone();
    },
    onError: (e: Error) => setErr(e.message),
  });
  // Memoised: the picker resets to `current` whenever it changes identity.
  const current = useMemo(() => settings.data && { ...settings.data.theme, ...(report.theme_override as Partial<ThemeT> | null ?? {}) } as ThemeT,
    [settings.data, report.theme_override]);
  const next = { label: `Next: ${STEP.review.title} →`, onClick: onDone };
  if (settings.isError) return <p className="error">{settings.error.message}</p>;
  if (!current) return <Loading label="Loading your design" />;
  if (!isAdmin) return (
    <>
      <p className="callout info">Only workspace admins can change the design. You can review the page in the next step.</p>
      <WizardFooter back={back} next={next} />
    </>
  );
  const changed = !!draft?.dirty;
  return (
    <div className="stack">
      <p className="muted small" style={{ margin: 0 }}>Only colours, fonts and spacing change. The figures, tables and structure stay the same.</p>
      {err && <p className="error">{err}</p>}
      <DesignPicker tenantId={tenantId} reportId={report.id} versionId={versionId}
        keepOwnDesign={!!report.theme_override && report.design_source !== "pdf"} current={current} busy={apply.isPending} hideApply onDraftChange={setDraft}
        applyLabel="Use this design and rebuild the page" onApply={(theme, opts) => apply.mutate({ theme, ...opts })} />
      <WizardFooter back={back}
        hint={changed ? "Your changes are applied when you continue, and the page is rebuilt in the new design." : "Keeping the current design. Change anything above to use a new one."}
        next={changed
          ? { label: "Apply design & review →", busy: apply.isPending, busyLabel: "Applying the design", onClick: () => draft && apply.mutate({ theme: draft.theme, makeDefault: draft.makeDefault, mode: draft.mode }) }
          : next} />
    </div>
  );
}

function ReviewStep({ tenantId, report, version, back, onContinue }: { tenantId: string; report: Report; version: VersionDetail; back: Back; onContinue: () => void }) {
  // Opens on the web page, or on the tab a link asked for (?tab=issues from Step 4's summary).
  const [params] = useSearchParams();
  const [tab, setTab] = useState<"page" | "issues" | "data">(() => {
    const t = params.get("tab");
    return t === "issues" || t === "data" ? t : "page";
  });
  const rebuilding = version.status === "processing";
  const open = toDecide(version);
  return (
    <div className="stack">
      <div className="toolbar" style={{ justifyContent: "space-between" }}>
        <div className="seg" role="tablist" aria-label="Review">
          <button className={tab === "page" ? "active" : ""} onClick={() => setTab("page")}>Web page</button>
          <button className={tab === "issues" ? "active" : ""} onClick={() => setTab("issues")}>Checks & issues{open ? ` (${open})` : ""}</button>
          <button className={tab === "data" ? "active" : ""} onClick={() => setTab("data")}>Extracted data</button>
        </div>
      </div>
      {rebuilding && <div className="callout info row" style={{ gap: 10 }}><Spinner label="Rebuilding" /> Rebuilding the page. This view updates when it's ready.</div>}
      {tab === "page" && <PreviewTab tenantId={tenantId} report={report} version={version} hidePublish />}
      {tab === "issues" && <ValidationTab tenantId={tenantId} report={report} version={version} />}
      {tab === "data" && <SchemaTab tenantId={tenantId} report={report} version={version} />}
      <WizardFooter back={back}
        hint={tab === "page" ? "Check that headings, tables and key numbers match the PDF. Looks right? Continue to approve and publish." : "When you're happy with the page, continue to approve and publish."}
        next={{
          label: `Next: ${STEP.publish.title} →`, onClick: onContinue,
          disabled: rebuilding || open > 0, waiting: rebuilding,
          reason: rebuilding ? undefined : `Resolve ${open} blocking figure${open === 1 ? "" : "s"} first (Checks & issues).`,
        }} />
    </div>
  );
}

function PublishStep({ tenantId, report, version, isAdmin, back, onGo }: { tenantId: string; report: Report; version: VersionDetail; isAdmin: boolean; back: Back; onGo: (s: Step, tab?: string) => void }) {
  const settings = useQuery({ queryKey: ["settings", tenantId], queryFn: () => api<{ site_origin: string }>(`/api/tenants/${tenantId}/settings`) });
  const ws = useWorkspaceSlug();
  const [copied, setCopied] = useState(false);
  const liveUrl = version.is_live && settings.data?.site_origin ? `${settings.data.site_origin}${report.path}` : null;
  const overviewUrl = liveUrl && version.has_overview ? `${liveUrl}overview/` : null;
  const copy = async () => {
    if (!liveUrl) return;
    try { await navigator.clipboard.writeText(liveUrl); setCopied(true); window.setTimeout(() => setCopied(false), 2000); }
    catch { window.prompt("Copy the link to the live page:", liveUrl); }
  };
  return (
    <div className="stack">
      <PublishPanel tenantId={tenantId} report={report} version={version} isAdmin={isAdmin}
        siteOrigin={settings.data?.site_origin} onGo={onGo} />
      <div className="card">
        <h2>Version history</h2>
        <VersionsTab tenantId={tenantId} report={report} current={version} />
      </div>
      {version.is_live ? (
        <WizardFooter back={back}
          hint={<>Your page is live. <Link to={workspacePath(ws)}>Back to all reports</Link></>}
          extra={<>
            {overviewUrl && <a className="button secondary" href={overviewUrl} target="_blank" rel="noreferrer">View overview ↗</a>}
            {liveUrl && <button type="button" className="secondary" onClick={copy} aria-live="polite">{copied ? <><IconCheck size={14} /> Copied</> : "Copy link"}</button>}
          </>}
          next={liveUrl ? { label: "View live page ↗", href: liveUrl } : { label: "View live page ↗", disabled: true, waiting: true, reason: "Getting the page address…" }} />
      ) : (
        <WizardFooter back={back}
          hint={version.published_at ? "This version was replaced by a newer one. Roll back from Version history to make it live again."
            : !isAdmin ? "A workspace admin approves and publishes this page."
            : version.status === "processing" || version.open_blocking > 0 || !version.validated_current || !!version.disclaimer_problem
              ? "Publishing unlocks once the items listed above are sorted."
              : "Last step: tick the review box above, then Approve and publish."} />
      )}
    </div>
  );
}
