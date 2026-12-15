import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type DragEvent, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { api, ApiError, isUpgradeNeeded, PERIOD_OPTIONS, post, REPORT_TYPE_LABEL, upload, type Report, type ReportType } from "../api";
import { currencyError, samePeriodReports, unitError, unitSuggestions } from "../reportFields";
import type { TrialState } from "../pages/Credits";
import { UpgradeDialog } from "./BillingUi";
import { IconCheck, IconClose, IconUpload } from "./Icons";
import { Button, Spinner } from "./Spinner";
import BuildModePicker, { BUILD_MODE_LABEL, LandingOption, type BuildMode, type BuildOptions } from "./BuildModePicker";
import { reportPath } from "../paths";
import { useWorkspaceSlug } from "../workspace";

interface Inspected {
  source_file_id: string;
  filename: string;
  page_count: number;
  size_bytes: number;
  detected: Partial<{ company_name: string; report_type: ReportType; fiscal_year: number; fiscal_year_label: string; period: string; currency: string; reporting_unit: string; confidence: Record<string, string> }>;
  build_options?: BuildOptions;
  /** The free trial, when it applies (backend/app/trial.py). */
  trial?: TrialState | null;
  /** How long the whole build takes, in each look (backend/app/estimates.py). */
  estimates?: Record<"web" | "exact", { seconds: number; minutes: number; label: string }>;
}

export function Dropzone({ tenantId, compact = false }: { tenantId: string; compact?: boolean }) {
  const [over, setOver] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [inspected, setInspected] = useState<Inspected | null>(null);
  const [progress, setProgress] = useState<number | null>(null);
  // The trial doesn't allow this upload: why, shown over the plans.
  const [upgrade, setUpgrade] = useState<string | null>(null);

  async function handle(file: File | undefined) {
    if (!file) return;
    if (!file.name.toLowerCase().endsWith(".pdf") && file.type !== "application/pdf") {
      setError("That isn't a PDF. Upload it as a PDF file.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const base = `/api/tenants/${tenantId}/reports`;
      const form = new FormData();
      // The PDF goes from the browser straight to storage (Vercel Blob, or a presigned URL
      // for S3 / Cloudflare R2), so an annual report isn't stopped by the ~4.5 MB limit on
      // requests to the API.
      const dest = await post<{ mode: "direct" | "presigned" | "form"; key?: string; pathname?: string; token?: string;
        url?: string; headers?: Record<string, string> }>(`${base}/upload-url`, { filename: file.name, size_bytes: file.size });
      if (dest.mode === "presigned" && dest.url && dest.key) {
        await putWithProgress(dest.url, file, dest.headers ?? {}, setProgress);
        form.append("incoming", dest.key);
        form.append("filename", file.name);
      } else if (dest.mode === "direct" && dest.pathname && dest.token && dest.key) {
        const { put } = await import("@vercel/blob/client");
        await put(dest.pathname, file, {
          access: "private", token: dest.token, contentType: "application/pdf", multipart: file.size > 8 * 1024 * 1024,
          onUploadProgress: ({ percentage }) => setProgress(Math.round(percentage)),
        });
        form.append("incoming", dest.key);
        form.append("filename", file.name);
      } else {
        form.append("file", file);
      }
      setProgress(null);
      setInspected(await upload<Inspected>(`${base}/inspect`, form));
    } catch (e) {
      if (isUpgradeNeeded(e)) setUpgrade(e.message);
      else setError((e as Error).message);
    } finally {
      setBusy(false);
      setProgress(null);
    }
  }
  function onDrop(e: DragEvent) {
    e.preventDefault();
    setOver(false);
    handle(e.dataTransfer.files?.[0]);
  }

  return (
    <>
      <label className={`dropzone ${over ? "over" : ""} ${busy ? "busy" : ""}`} style={compact ? { padding: "22px 18px" } : undefined} aria-busy={busy || undefined}
        onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)} onDrop={onDrop}>
        <input type="file" accept="application/pdf,.pdf" disabled={busy} onChange={(e) => handle(e.target.files?.[0])} aria-label="Upload a PDF" />
        <div className="dz-icon">{busy ? <Spinner size={22} label={progress !== null ? "Uploading" : "Reading your PDF"} /> : <IconUpload />}</div>
        <p className="dz-title">{busy ? (progress !== null ? `Uploading your PDF: ${progress}%` : "Reading your PDF") : "Drop a PDF here, or click to choose"}</p>
        {busy ? (
          <div className={`progress dz-progress ${progress === null ? "indeterminate" : ""}`} role="progressbar" aria-label="Upload progress"
            aria-valuemin={0} aria-valuemax={100} aria-valuenow={progress ?? undefined}><span style={{ width: `${progress ?? 35}%` }} /></div>
        ) : (
          <p className="muted small" style={{ margin: 0 }}>Brochures, guides, papers, menus and reports, up to 100+ pages. The PDF needs real text: a fully scanned PDF can't be converted yet.</p>
        )}
        {error && <p className="error" style={{ marginTop: 10 }}>{error}</p>}
      </label>
      {inspected && <ConfirmModal tenantId={tenantId} data={inspected} onClose={() => setInspected(null)} />}
      {upgrade && <UpgradeDialog tenantId={tenantId} reason={upgrade} onClose={() => setUpgrade(null)} />}
    </>
  );
}

type Estimate = { seconds: number; minutes: number; label: string };
type Edition = "web" | "exact";
type DesignChoice = "pdf" | "website" | "saved";
type Swatch = { colors?: Record<string, string> | null; typography?: Record<string, string> | null } | null;
const POPUPS = ["Details", "Look", "Design", "Start"] as const;

/** The upload's pop-ups, one after another: the report's details, how the page looks, its
 *  design, then how long it takes and Start. Everything is asked before anything is built,
 *  so the page is built once and the person can leave until it's ready. */
function ConfirmModal({ tenantId, data, onClose }: { tenantId: string; data: Inspected; onClose: () => void }) {
  const d = data.detected;
  const navigate = useNavigate();
  const ws = useWorkspaceSlug();
  const qc = useQueryClient();
  const [at, setAt] = useState(0);
  const [company, setCompany] = useState(d.company_name ?? "");
  // Anything the PDF doesn't give starts blank for the person to fill in. A default (this
  // year, Q1, "Quarterly results") looked like a detected value and got published by mistake.
  const [type, setType] = useState<ReportType | "">(d.report_type ?? "");
  // The year as the PDF writes it ("FY2025-26", "FY26"), else the year itself.
  const [fy, setFy] = useState(d.fiscal_year_label ?? (d.fiscal_year != null ? String(d.fiscal_year) : ""));
  const [period, setPeriod] = useState(d.period ?? "");
  // Same for currency and unit: "INR" / "₹ crore" as defaults showed on a US dollar report.
  const [currency, setCurrency] = useState(d.currency ?? "");
  const [unit, setUnit] = useState(d.reporting_unit ?? "");
  const bo = data.build_options;
  const firstAvailable = (m: BuildMode | undefined) =>
    bo?.options.find((o) => o.mode === m && o.available)?.mode
    ?? bo?.options.find((o) => o.available)?.mode ?? "full";
  const [mode, setMode] = useState<BuildMode>(firstAvailable(bo?.default));
  const [landing, setLanding] = useState(false);
  const [edition, setEdition] = useState<Edition>(bo?.editions?.default ?? "web");
  const [design, setDesign] = useState<DesignChoice>("pdf");
  const [siteUrl, setSiteUrl] = useState("");
  const [siteTheme, setSiteTheme] = useState<Record<string, unknown> | null>(null);
  const [reading, setReading] = useState(false);
  const [siteError, setSiteError] = useState<string | null>(null);
  const [designs, setDesigns] = useState<{ pdf: Swatch; saved: Swatch } | null>(null);
  const canNotify = typeof Notification !== "undefined";
  // (ticked unless the browser was told never to: the browser asks once, when the build starts)
  const [notifyMe, setNotifyMe] = useState(canNotify && Notification.permission !== "denied");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [upgrade, setUpgrade] = useState<string | null>(null);
  const trial = data.trial;
  const cut = trial && data.page_count > trial.pages;
  const found = (k: string) => (d as Record<string, unknown>)[k] !== undefined;
  // The server reads the Year box (one reader for the form, the auto-fill and the checks):
  // how the page will write it, or why it can't be read, shown under the box as you type.
  const shownPeriod = type === "annual_report" ? "fy" : period;
  const fyKey = `${fy}\u0000${shownPeriod}`;
  const [checked, setFyCheck] = useState<{ key: string; shown?: string; year?: number; error?: string } | null>(null);
  const fyCheck = checked?.key === fyKey ? checked : null;
  useEffect(() => {
    if (!fy.trim()) return;
    let live = true;
    const t = setTimeout(() => {
      const q = new URLSearchParams({ value: fy, ...(shownPeriod ? { period: shownPeriod } : {}) });
      api<{ shown: string; fiscal_year: number }>(`/api/tenants/${tenantId}/reports/fiscal-year?${q}`)
        .then((r) => { if (live) setFyCheck({ key: fyKey, shown: r.shown, year: r.fiscal_year }); })
        .catch((e: Error) => { if (live && e instanceof ApiError && e.field === "fiscal_year") setFyCheck({ key: fyKey, error: e.message }); });
    }, 300);
    return () => { live = false; clearTimeout(t); };
  }, [fy, shownPeriod, fyKey, tenantId]);
  // A report of this year, period and type already in the workspace: this PDF is a page of its
  // own unless the person chooses to make it that report's next version (a corrected PDF).
  // Never chosen for them: two brochures of one year used to become one report, and deleting
  // it deleted both.
  const reports = useQuery({ queryKey: ["reports", tenantId], queryFn: () => api<{ reports: Report[] }>(`/api/tenants/${tenantId}/reports`) });
  const matches = samePeriodReports(reports.data?.reports ?? [], fyCheck?.year, shownPeriod, type);
  const [versionOf, setVersionOf] = useState<string>("");
  const chosenVersionOf = matches.some((r) => r.id === versionOf) ? versionOf : "";
  // The design swatches are read while the person fills in the details (the PDF's design once per PDF).
  useEffect(() => {
    let live = true;
    api<{ pdf: Swatch; saved: Swatch }>(`/api/tenants/${tenantId}/reports/sources/${data.source_file_id}/designs`)
      .then((r) => { if (live) setDesigns(r); }).catch(() => { if (live) setDesigns({ pdf: null, saved: null }); });
    return () => { live = false; };
  }, [tenantId, data.source_file_id]);

  async function readSite() {
    if (!siteUrl.trim()) return;
    setReading(true);
    setSiteError(null);
    try {
      const p = await post<{ theme: Record<string, unknown> }>(`/api/tenants/${tenantId}/theme/analyze-website`, { url: siteUrl.trim() });
      const { logo: _logo, ...theme } = p.theme;
      setSiteTheme(theme);
    } catch (e) {
      setSiteTheme(null);
      setSiteError(e instanceof ApiError && e.status === 403 ? "Only workspace admins can take a design from a website. Choose another design." : (e as Error).message);
    } finally {
      setReading(false);
    }
  }

  const estimate: Estimate | undefined = data.estimates?.[edition];
  const curError = currencyError(currency);
  const unitErr = unitError(unit, currency);
  const detailsOk = !!company.trim() && !!type && !!fy.trim() && !fyCheck?.error && (type === "annual_report" || !!period)
    && !!currency.trim() && !curError && !!unit.trim() && !unitErr;
  const designOk = design !== "website" || !!siteTheme;
  const canNext = at === 0 ? detailsOk : at === 2 ? designOk : true;

  async function start() {
    setBusy(true);
    setError(null);
    if (notifyMe && canNotify && Notification.permission === "default") {
      try { await Notification.requestPermission(); } catch { /* the email still comes */ }
    }
    try {
      const r = await post<{ report_id: string; report_slug?: string | null; version: { id: string } }>(`/api/tenants/${tenantId}/reports/create`, {
        source_file_id: data.source_file_id, company_name: company, report_type: type, fiscal_year: fy,
        period: type === "annual_report" ? "fy" : period, currency, reporting_unit: unit,
        build_mode: mode, credits_shown: bo?.options.find((o) => o.mode === mode)?.max_credits ?? 0,
        landing: landing && edition === "web" && !!bo?.landing?.available, edition, design,
        theme_override: design === "website" ? siteTheme : null,
        version_of: chosenVersionOf || null,
      });
      rememberBuild(r.version.id, estimate, notifyMe, {
        tenantId, reportId: r.report_id, name: company.trim() || "Your report",
        href: reportPath(ws, { id: r.report_id, slug: r.report_slug }),
      });
      await qc.invalidateQueries({ queryKey: ["reports", tenantId] });
      void qc.invalidateQueries({ queryKey: ["plan", tenantId] });     // the trial's PDFs today
      // the new version is the report's newest: its address has no ?version
      navigate(reportPath(ws, { id: r.report_id, slug: r.report_slug }));
    } catch (err) {
      if (err instanceof ApiError && err.field === "fiscal_year") { setFyCheck({ key: fyKey, error: err.message }); setAt(0); }
      else if (err instanceof ApiError && (err.field === "currency" || err.field === "reporting_unit" || err.field === "version_of")) { setError(err.message); setAt(0); }
      else if (isUpgradeNeeded(err)) setUpgrade(err.message);
      else setError((err as Error).message);
      setBusy(false);
    }
  }
  function submit(e: FormEvent) {
    e.preventDefault();
    if (at < POPUPS.length - 1) { if (canNext) setAt(at + 1); return; }
    void start();
  }
  const conf = (d.confidence ?? {}) as Record<string, string>;
  // Only a value we're sure of is labelled "detected". A guess (a short name without its
  // legal suffix, a year read from the cover date) is filled in without a label.
  const Tag = ({ k }: { k: string }) => (found(k) && conf[k] !== "low" && conf[k] !== "medium"
    ? <span className="detected"><IconCheck size={12} /> detected</span>
    : null);
  const heads: [string, string][] = [
    ["Check the details", `${data.filename} · ${data.page_count} pages · ${formatSize(data.size_bytes)}. We filled these in from the PDF.`],
    ["How should the page look?", "Choose how your PDF appears on the web, and how much AI to use."],
    ["Choose a design", "The page is built once, in this design. You can change it later."],
    ["Ready to start", "Everything is set. Here's how long it will take."],
  ];
  const editionOpts: { key: Edition; title: string; description: string }[] = bo?.editions?.options ?? [
    { key: "web", title: "Web page", description: "Rebuilt as a readable web page." },
    { key: "exact", title: "Exact PDF look", description: "Every page looks exactly as printed." },
  ];
  const designName: Record<DesignChoice, string> = { pdf: "Colours from your PDF", website: "Match your website", saved: "Your saved Brand & design" };
  const siteSwatch: Swatch = siteTheme
    ? { colors: siteTheme.colors as Record<string, string>, typography: siteTheme.typography as Record<string, string> } : null;

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="confirm-h" onClick={(e) => e.target === e.currentTarget && !busy && onClose()}>
      <form className="modal upload-steps" onSubmit={submit}>
        <div className="modal-head">
          <div>
            <ol className="popup-dots" aria-label={`Step ${at + 1} of ${POPUPS.length}`}>
              {POPUPS.map((p, i) => (
                <li key={p} className={i === at ? "on" : i < at ? "done" : ""}>
                  <span className="pd-n" aria-hidden>{i < at ? <IconCheck size={11} /> : i + 1}</span><span>{p}</span>
                </li>
              ))}
            </ol>
            <h2 id="confirm-h">{heads[at][0]}</h2>
            <p className="muted small" style={{ margin: 0 }}>{heads[at][1]}</p>
          </div>
          <button type="button" className="link" onClick={onClose} disabled={busy} aria-label="Close"><IconClose /></button>
        </div>
        {/* Only the body scrolls: the buttons stay on screen however tall the options are. */}
        <div className="modal-body popup-body" key={at}>
        {at === 0 && <>
          {cut && trial && (
            <div className="callout warn small trial-cut" role="note">
              <div>
                <strong>Your free trial converts the first {trial.pages} of {data.page_count} pages.</strong> Pages {trial.pages + 1}–{data.page_count} will
                be shown blurred on the web page and in the PDF. Upgrade to convert every page.
              </div>
              <button type="button" className="secondary" onClick={() => setUpgrade(
                `The free trial converts the first ${trial.pages} pages of each PDF. This one has ${data.page_count} pages: choose a plan to convert all of them.`)}>See plans</button>
            </div>
          )}
          <div className="form-grid">
            <label className="field span2"><span className="label">Company <Tag k="company_name" /></span><input required value={company} placeholder="Company or organisation, as printed on the PDF" onChange={(e) => setCompany(e.target.value)} />
              {!company && <span className="hint">We couldn't find the company name in this PDF. Please type it.</span>}</label>
            <label className="field"><span className="label">Report type <Tag k="report_type" /></span>
              <select required value={type} onChange={(e) => setType(e.target.value as ReportType)}><option value="" disabled hidden />{Object.entries(REPORT_TYPE_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
            <label className="field"><span className="label">Fiscal year (year it ends) <Tag k="fiscal_year" /></span>
              <input value={fy} placeholder="e.g. 2026 or FY2025-26" aria-invalid={!!fyCheck?.error || undefined}
                aria-describedby="fy-note" onChange={(e) => setFy(e.target.value)} />
              {fyCheck?.error ? <span className="error small" id="fy-note" role="alert">{fyCheck.error}</span>
                : fyCheck?.shown ? <span className="hint" id="fy-note">Shown as {fyCheck.shown}</span> : null}</label>
            <label className="field"><span className="label">Period <Tag k="period" /></span>
              <select required value={type === "annual_report" ? "fy" : period} disabled={type === "annual_report"} onChange={(e) => setPeriod(e.target.value)}><option value="" disabled hidden />{PERIOD_OPTIONS.map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
            <label className="field"><span className="label">Currency <Tag k="currency" /></span>
              <input required maxLength={3} value={currency} placeholder="e.g. INR" aria-invalid={!!curError || undefined} aria-describedby="currency-note"
                onChange={(e) => setCurrency(e.target.value.toUpperCase().replace(/[^A-Z]/g, ""))} />
              {curError && <span className="error small" id="currency-note" role="alert">{curError}</span>}</label>
            <label className="field span2"><span className="label">Reporting unit <Tag k="reporting_unit" /></span>
              <input required value={unit} list="unit-options" placeholder="e.g. ₹ crore" aria-invalid={!!unitErr || undefined} aria-describedby="unit-note"
                onChange={(e) => setUnit(e.target.value)} />
              <datalist id="unit-options">{unitSuggestions(currency).map((u) => <option key={u} value={u} />)}</datalist>
              {unitErr ? <span className="error small" id="unit-note" role="alert">{unitErr}</span>
                : <span className="hint" id="unit-note">Used only where a table doesn't state its unit. Those tables are flagged for you to confirm.</span>}</label>
          </div>
          {matches.length > 0 && (
            <fieldset className="callout info small same-period" aria-describedby="same-period-note">
              <legend><strong>You already have {matches.length === 1 ? "a report" : `${matches.length} reports`} for {fyCheck?.shown ?? "this period"}</strong></legend>
              <p className="muted" id="same-period-note" style={{ margin: "0 0 6px" }}>Is this PDF a different document, or a corrected copy of one of them?</p>
              <label className="check"><input type="radio" name="version-of" checked={!chosenVersionOf} onChange={() => setVersionOf("")} /> A different document: make it a page of its own</label>
              {matches.map((r) => (
                <label key={r.id} className="check"><input type="radio" name="version-of" checked={chosenVersionOf === r.id} onChange={() => setVersionOf(r.id)} />
                  {" "}A corrected copy: make it the next version of <strong>{r.company_name} · {r.period_label} {REPORT_TYPE_LABEL[r.report_type]}</strong>{r.live_version_id ? " (its live page stays until you publish this one)" : ""}</label>
              ))}
            </fieldset>
          )}
        </>}
        {at === 1 && <>
          <fieldset className="build-picker">
            <legend>What should the page look like?</legend>
            <div className="build-options" role="radiogroup">
              {editionOpts.map((o) => (
                <label key={o.key} className={`build-option${edition === o.key ? " on" : ""}`}>
                  <input type="radio" name="edition" value={o.key} checked={edition === o.key} onChange={() => setEdition(o.key)} />
                  <span className="bo-head"><span className="bo-radio" aria-hidden /><span className="bo-title">{o.title}</span></span>
                  <span className="bo-summary">{o.description}</span>
                  {data.estimates?.[o.key] && <span className="bo-best">Takes {data.estimates[o.key].label.toLowerCase()}</span>}
                </label>
              ))}
            </div>
          </fieldset>
          {bo && <BuildModePicker data={bo} value={mode} onChange={setMode} />}
          {bo && edition === "web" && <LandingOption data={bo} value={landing} onChange={setLanding} />}
        </>}
        {at === 2 && (
          <div className="design-choices" role="radiogroup" aria-label="Design">
            {(["pdf", "website", "saved"] as DesignChoice[]).filter((k) => k !== "saved" || !!designs?.saved?.colors).map((k) => {
              const sw = k === "pdf" ? designs?.pdf : k === "saved" ? designs?.saved : siteSwatch;
              const on = design === k;
              return (
                <div key={k} className={`source-card design-choice ${on ? "active" : ""}`} role="radio" aria-checked={on} tabIndex={0}
                  onClick={() => setDesign(k)} onKeyDown={(e) => { if (e.target === e.currentTarget && (e.key === " " || e.key === "Enter")) { e.preventDefault(); setDesign(k); } }}>
                  <span className="dc-head"><span className="source-radio" aria-hidden /><strong>{designName[k]}</strong>{k === "pdf" && <span className="badge info">Default</span>}</span>
                  <Swatches swatch={sw} loading={k === "pdf" && !designs} />
                  {k === "pdf" && <span className="muted small">The colours and fonts printed in this PDF.</span>}
                  {k === "saved" && <span className="muted small">Your workspace's colours and fonts.</span>}
                  {k === "website" && !on && <span className="muted small">Paste your website's address; we take its colours and fonts.</span>}
                  {k === "website" && on && (
                    <span className="dc-url" onClick={(e) => e.stopPropagation()}>
                      <input type="text" inputMode="url" placeholder="yourcompany.com" value={siteUrl} aria-label="Website address" autoFocus
                        onChange={(e) => { setSiteUrl(e.target.value); setSiteTheme(null); }}
                        onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); void readSite(); } }} />
                      <Button type="button" className="secondary" busy={reading} busyLabel="Reading" disabled={!siteUrl.trim()} onClick={() => void readSite()}>
                        {siteTheme ? "Read again" : "Use this site"}
                      </Button>
                    </span>
                  )}
                  {k === "website" && on && siteError && <span className="error small" role="alert">{siteError}</span>}
                  {k === "website" && on && !siteTheme && !siteError && !reading && <span className="hint">Read a site to continue.</span>}
                </div>
              );
            })}
          </div>
        )}
        {at === 3 && (
          <div className="stack">
            <div className="ready-time">
              <span className="muted small">Estimated time</span>
              <strong>{estimate?.label ?? "A few minutes"}</strong>
              <span className="muted small">We read every page, build your {edition === "exact" ? "exact copy" : "web page"} and check every figure.</span>
            </div>
            <dl className="ready-summary">
              <dt>PDF</dt><dd>{company} · {type ? REPORT_TYPE_LABEL[type as ReportType] : ""} · {fyCheck?.shown ?? fy}</dd>
              <dt>Look</dt><dd>{editionOpts.find((o) => o.key === edition)?.title} · {BUILD_MODE_LABEL[mode]}{landing && edition === "web" ? " · with an overview page" : ""}</dd>
              <dt>Design</dt><dd>{designName[design]}{design === "website" && siteUrl ? ` (${siteUrl})` : ""}</dd>
            </dl>
            <p className="callout info small" style={{ margin: 0 }}>
              You don't need to wait here. Close this page if you like: we'll email you when it's ready.
              If any figures need your decision, you'll confirm them all at once, then publish.
            </p>
            {canNotify && Notification.permission !== "denied" && (
              <label className="row small" style={{ gap: 8 }}>
                <input type="checkbox" checked={notifyMe} onChange={(e) => setNotifyMe(e.target.checked)} />
                Also show a browser notification when it's ready
              </label>
            )}
          </div>
        )}
        </div>
        <div className="modal-foot">
          {error && <p className="error" role="alert">{error}</p>}
          <div className="btn-row" style={{ justifyContent: "flex-end" }}>
            {at > 0 ? <button type="button" className="secondary" disabled={busy} onClick={() => setAt(at - 1)}>Back</button>
              : <button type="button" className="secondary" onClick={onClose}>Cancel</button>}
            {at < POPUPS.length - 1
              ? <button type="submit" className="primary" disabled={!canNext}>Next: {POPUPS[at + 1]} →</button>
              : <Button className="primary" busy={busy} busyLabel="Starting">Start building</Button>}
          </div>
        </div>
      </form>
      {upgrade && <UpgradeDialog tenantId={tenantId} reason={upgrade} onClose={() => setUpgrade(null)} />}
    </div>
  );
}

function Swatches({ swatch, loading }: { swatch: Swatch | undefined; loading?: boolean }) {
  if (loading) return <span className="swatches"><Spinner size={14} label="Reading the PDF's colours" /></span>;
  const c = swatch?.colors;
  if (!c) return null;
  const keys = ["primary", "secondary", "text", "background"].filter((k) => c[k]);
  const font = swatch?.typography?.heading_font ?? swatch?.typography?.body_font;
  return (
    <span className="swatches" aria-hidden>
      {keys.map((k) => <span key={k} className="swatch" style={{ background: c[k] }} title={k} />)}
      {font && <span className="swatch-font" style={{ fontFamily: `${font}, system-ui, sans-serif` }}>Aa {font.split(",")[0].replace(/["']/g, "")}</span>}
    </span>
  );
}

/** What the progress screen needs after the upload: when it started, how long it should take,
 *  and whether to show a browser notification when it's done (this browser only). */
function rememberBuild(versionId: string, estimate: Estimate | undefined, notify: boolean,
                       where: { tenantId: string; reportId: string; name: string; href: string }) {
  try {
    localStorage.setItem(`ppdf:build:${versionId}`, JSON.stringify({ started: Date.now(), seconds: estimate?.seconds ?? null, notify, ...where }));
  } catch { /* storage off: fine */ }
}

/** PUT a file to a presigned storage URL, reporting progress (fetch can't report upload progress). */
function putWithProgress(url: string, file: File, headers: Record<string, string>, onProgress: (p: number) => void): Promise<void> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("PUT", url);
    for (const [k, v] of Object.entries(headers)) xhr.setRequestHeader(k, v);
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) onProgress(Math.round((e.loaded / e.total) * 100)); };
    xhr.onload = () => (xhr.status >= 200 && xhr.status < 300 ? resolve()
      : reject(new Error(`The upload to storage failed (${xhr.status}). Please try again.`)));
    // A CORS rule missing on the bucket shows up as a network error with no status.
    xhr.onerror = () => reject(new Error("The upload couldn't reach storage. If this keeps happening, the storage bucket's CORS settings need this site's address."));
    xhr.send(file);
  });
}

/** File size as the computer's own file browser shows it (decimal MB, like Finder and
 *  Windows Explorer's "size" in most locales), so "4.9 MB" on disk reads 4.9 MB here too. */
export function formatSize(bytes: number): string {
  if (bytes < 1000) return `${bytes} bytes`;
  if (bytes < 1000 * 1000) return `${Math.round(bytes / 1000)} KB`;
  return `${(bytes / 1000 / 1000).toFixed(1)} MB`;
}
