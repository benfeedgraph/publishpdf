import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type DragEvent, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { api, ApiError, isUpgradeNeeded, PERIOD_OPTIONS, post, REPORT_TYPE_LABEL, upload, type ReportType } from "../api";
import type { TrialState } from "../pages/Credits";
import { UpgradeDialog } from "./BillingUi";
import { IconCheck, IconClose, IconUpload } from "./Icons";
import { Button, Spinner } from "./Spinner";
import BuildModePicker, { LandingOption, type BuildMode, type BuildOptions } from "./BuildModePicker";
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
      setError("That isn't a PDF. Upload the report as a PDF file.");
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
        <input type="file" accept="application/pdf,.pdf" disabled={busy} onChange={(e) => handle(e.target.files?.[0])} aria-label="Upload a report PDF" />
        <div className="dz-icon">{busy ? <Spinner size={22} label={progress !== null ? "Uploading" : "Reading your PDF"} /> : <IconUpload />}</div>
        <p className="dz-title">{busy ? (progress !== null ? `Uploading your PDF: ${progress}%` : "Reading your PDF") : "Drop a report PDF here, or click to choose"}</p>
        {busy ? (
          <div className={`progress dz-progress ${progress === null ? "indeterminate" : ""}`} role="progressbar" aria-label="Upload progress"
            aria-valuemin={0} aria-valuemax={100} aria-valuenow={progress ?? undefined}><span style={{ width: `${progress ?? 35}%` }} /></div>
        ) : (
          <p className="muted small" style={{ margin: 0 }}>Quarterly results, investor presentations and annual reports. 100+ pages is fine.</p>
        )}
        {error && <p className="error" style={{ marginTop: 10 }}>{error}</p>}
      </label>
      {inspected && <ConfirmModal tenantId={tenantId} data={inspected} onClose={() => setInspected(null)} />}
      {upgrade && <UpgradeDialog tenantId={tenantId} reason={upgrade} onClose={() => setUpgrade(null)} />}
    </>
  );
}

function ConfirmModal({ tenantId, data, onClose }: { tenantId: string; data: Inspected; onClose: () => void }) {
  const d = data.detected;
  const navigate = useNavigate();
  const ws = useWorkspaceSlug();
  const qc = useQueryClient();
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
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [upgrade, setUpgrade] = useState<string | null>(null);
  const trial = data.trial;
  const cut = trial && data.page_count > trial.pages;
  const found = (k: string) => (d as Record<string, unknown>)[k] !== undefined;
  // The server reads the Year box (one reader for the form, the auto-fill and the checks):
  // how the page will write it, or why it can't be read, shown under the box as you type.
  // A result is shown only for the text and period it was worked out for, never a moment
  // later under a different value.
  const shownPeriod = type === "annual_report" ? "fy" : period;
  const fyKey = `${fy}\u0000${shownPeriod}`;
  const [checked, setFyCheck] = useState<{ key: string; shown?: string; error?: string } | null>(null);
  const fyCheck = checked?.key === fyKey ? checked : null;
  useEffect(() => {
    if (!fy.trim()) return;
    let live = true;
    const t = setTimeout(() => {
      const q = new URLSearchParams({ value: fy, ...(shownPeriod ? { period: shownPeriod } : {}) });
      api<{ shown: string }>(`/api/tenants/${tenantId}/reports/fiscal-year?${q}`)
        .then((r) => { if (live) setFyCheck({ key: fyKey, shown: r.shown }); })
        .catch((e: Error) => { if (live && e instanceof ApiError && e.field === "fiscal_year") setFyCheck({ key: fyKey, error: e.message }); });
    }, 300);
    return () => { live = false; clearTimeout(t); };
  }, [fy, shownPeriod, fyKey, tenantId]);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const r = await post<{ report_id: string; report_slug?: string | null; version: { id: string } }>(`/api/tenants/${tenantId}/reports/create`, {
        source_file_id: data.source_file_id, company_name: company, report_type: type, fiscal_year: fy,
        period: type === "annual_report" ? "fy" : period, currency, reporting_unit: unit,
        build_mode: mode, credits_shown: bo?.options.find((o) => o.mode === mode)?.max_credits ?? 0,
        landing: landing && !!bo?.landing?.available,
      });
      await qc.invalidateQueries({ queryKey: ["reports", tenantId] });
      void qc.invalidateQueries({ queryKey: ["plan", tenantId] });     // the trial's PDFs today
      // the new version is the report's newest: its address has no ?version
      navigate(reportPath(ws, { id: r.report_id, slug: r.report_slug }));
    } catch (err) {
      if (err instanceof ApiError && err.field === "fiscal_year") setFyCheck({ key: fyKey, error: err.message });
      else if (isUpgradeNeeded(err)) setUpgrade(err.message);
      else setError((err as Error).message);
      setBusy(false);
    }
  }
  const conf = (d.confidence ?? {}) as Record<string, string>;
  // Only a value we're sure of is labelled "detected". A guess (a short name without its
  // legal suffix, a year read from the cover date) is filled in without a label.
  const Tag = ({ k }: { k: string }) => (found(k) && conf[k] !== "low" && conf[k] !== "medium"
    ? <span className="detected"><IconCheck size={12} /> detected</span>
    : null);

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="confirm-h" onClick={(e) => e.target === e.currentTarget && onClose()}>
      <form className="modal" onSubmit={submit}>
        <div className="modal-head">
          <div>
            <p className="folio-eyebrow">Before we start · confirm details</p>
            <h2 id="confirm-h">Confirm report details</h2>
            <p className="file-chip"><span className="fc-ico" aria-hidden>PDF</span><span className="fc-name" title={data.filename}>{data.filename}</span><span className="fc-meta">{data.page_count} pages · {formatSize(data.size_bytes)}</span></p>
            <p className="muted small" style={{ margin: 0 }}>We filled these in from the PDF. Check them before we start.</p>
          </div>
          <button type="button" className="link" onClick={onClose} aria-label="Close"><IconClose /></button>
        </div>
        {/* Only the body scrolls: the buttons stay on screen however tall the options are. */}
        <div className="modal-body">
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
          <label className="field span2"><span className="label">Company <Tag k="company_name" /></span><input required value={company} placeholder="Company name, as printed on the report" onChange={(e) => setCompany(e.target.value)} />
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
          <label className="field"><span className="label">Currency <Tag k="currency" /></span><input required maxLength={3} value={currency} onChange={(e) => setCurrency(e.target.value.toUpperCase())} /></label>
          <label className="field span2"><span className="label">Reporting unit <Tag k="reporting_unit" /></span><input required value={unit} onChange={(e) => setUnit(e.target.value)} />
            <span className="hint">Used only where a table doesn't state its unit. Those tables are flagged for you to confirm.</span></label>
        </div>
        {bo && <BuildModePicker data={bo} value={mode} onChange={setMode} />}
        {bo && <LandingOption data={bo} value={landing} onChange={setLanding} />}
        </div>
        <div className="modal-foot">
          {error && <p className="error" role="alert">{error}</p>}
          <div className="btn-row" style={{ justifyContent: "flex-end" }}>
            <button type="button" className="secondary" onClick={onClose}>Cancel</button>
            <Button className="primary" busy={busy} busyLabel="Starting processing" disabled={!fy.trim() || !!fyCheck?.error}>Start processing</Button>
          </div>
        </div>
      </form>
      {upgrade && <UpgradeDialog tenantId={tenantId} reason={upgrade} onClose={() => setUpgrade(null)} />}
    </div>
  );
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
