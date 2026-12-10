import { useState } from "react";
import { Link } from "react-router-dom";
import { formatDateTime, REPORT_TYPE_LABEL, useTenantRole, type Report } from "../api";
import { useMe } from "../App";
import { Dropzone } from "../components/UploadFlow";
import { SkeletonCards } from "../components/Spinner";
import { reportPath } from "../paths";
import { useReports, useTenantId, useWorkspaceSlug } from "../workspace";

const STATUS_CLASS: Record<string, string> = {
  Live: "ok", "Needs review": "info", "Validation issues": "bad", Processing: "warn", Failed: "bad", "Draft changes": "info",
};

function progress(r: Report): ("done" | "bad" | "")[] {
  const v = r.latest_version;
  const s = v?.status;
  return [
    "done",                                                             // uploaded
    s && s !== "processing" ? (s === "failed" ? "bad" : "done") : "",   // extracted & checked
    s === "needs_review" || s === "published" || r.live_version_id ? "done" : s === "validation_issues" ? "bad" : "",
    r.live_version_id ? "done" : "",                                    // live
  ];
}

/** "Good afternoon, Aarav": the time of day and the first name, when we have one. */
export function greeting(name: string | null | undefined, hour = new Date().getHours()) {
  const part = hour < 12 ? "Good morning" : hour < 17 ? "Good afternoon" : "Good evening";
  const first = (name ?? "").trim().split(/\s+/)[0];
  return first ? `${part}, ${first}` : part;
}

export default function Home() {
  const tenantId = useTenantId();
  const me = useMe().data;
  const { isAdmin } = useTenantRole(me, tenantId);
  const ws = useWorkspaceSlug();
  const reports = useReports(tenantId);
  const [q, setQ] = useState("");
  const all = reports.data?.reports ?? [];
  const needle = q.trim().toLowerCase();
  const list = needle
    ? all.filter((r) => `${r.company_name} ${r.period_label} ${REPORT_TYPE_LABEL[r.report_type]}`.toLowerCase().includes(needle))
    : all;

  return (
    <div className="stack" style={{ gap: 24 }}>
      <div className="page-head" style={{ marginBottom: 0 }}>
        <h1>{greeting(me?.user.name)}</h1>
      </div>

      {isAdmin ? <div data-tour="upload"><Dropzone tenantId={tenantId!} compact={all.length > 0} /></div> : (
        <div className="callout info">You're a reviewer in this workspace: you can review reports, comment and flag issues. Ask an admin to upload new reports.</div>
      )}

      {reports.isPending && <SkeletonCards count={3} label="Loading reports" />}
      {reports.isError && <p className="error">{reports.error.message}</p>}
      {all.length > 0 && (
        <section data-tour="reports">
          <div className="toolbar reports-toolbar" style={{ marginBottom: 12 }}>
            <h2 style={{ margin: 0 }}>Your reports</h2>
            <span className="muted small">{needle ? `${list.length} of ${all.length}` : all.length}</span>
            <span className="spacer" />
            <input className="search" type="search" placeholder="Search reports" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search reports" />
          </div>
          <div className="report-grid">
            {list.map((r) => {
              const v = r.latest_version;
              const steps = progress(r);
              return (
                <Link key={r.id} className="report-card" to={reportPath(ws, r)}>
                  <div className="rc-top">
                    <div className="rc-thumb">{v && v.schema_sha256 && <img loading="lazy" decoding="async" alt="" src={`/api/tenants/${tenantId}/reports/${r.id}/versions/${v.id}/thumb.webp`}
                      onError={(e) => { e.currentTarget.style.display = "none"; }} />}</div>
                    <div style={{ minWidth: 0 }}>
                      <div className="rc-title">{r.period_label} {REPORT_TYPE_LABEL[r.report_type]}</div>
                      <div className="muted small" style={{ whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>{r.company_name}</div>
                      <div style={{ marginTop: 6 }}><span className={`badge ${STATUS_CLASS[r.status] ?? ""}`}>{r.status}</span></div>
                    </div>
                  </div>
                  <div className="rc-steps" aria-label="Progress: uploaded, checked, ready to publish, live">
                    {steps.map((s, i) => <span key={i} className={s} />)}
                  </div>
                  <div className="rc-foot">
                    <span>
                      {r.status === "Processing" && v?.stage ? v.stage.replace(/^(\w+):\s*/, "") :
                        v?.validation ? `${v.validation.passed.toLocaleString()} of ${v.validation.figures_checked.toLocaleString()} figures verified` : "–"}
                    </span>
                    <span>{formatDateTime(r.updated_at).split(",")[0]}</span>
                  </div>
                </Link>
              );
            })}
          </div>
          {list.length === 0 && <p className="muted">No reports match. <button type="button" className="link" onClick={() => setQ("")}>Clear search</button></p>}
        </section>
      )}
    </div>
  );
}
