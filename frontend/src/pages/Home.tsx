import { useQuery } from "@tanstack/react-query";
import { useState, type ReactElement } from "react";
import { Link } from "react-router-dom";
import { api, formatDateTime, REPORT_TYPE_LABEL, useTenantRole, type Report } from "../api";
import { useMe } from "../App";
import { Dropzone } from "../components/UploadFlow";
import { SkeletonCards } from "../components/Spinner";
import { LANES, laneOf, PageHeader, StageTrack, StatusChip, STATUS_TONE, trackOf, type Lane } from "../components/ui";
import { reportPath } from "../paths";
import { useOnboarding } from "../onboarding/store";
import { useReports, useTenantId, useWorkspaceSlug } from "../workspace";

const ico = (d: string) => <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden>{d.split("|").map((p, i) => <path key={i} d={p} />)}</svg>;
const LANE_ICON: Record<Lane, ReactElement> = {
  checking: ico("M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14z|M20 20l-4-4|M8 11h6"),
  decide: ico("M12 3l9 16H3z|M12 10v4|M12 17h.01"),
  review: ico("M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z|M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6z"),
  live: ico("M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20z|M2 12h20|M12 2a15 15 0 0 1 0 20|M12 2a15 15 0 0 0 0 20"),
};

/** "Good morning / afternoon / evening": the time of day, no name. */
function greeting() {
  const h = new Date().getHours();
  return h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening";
}

/** One report: its cover, where it is in the four steps, and its checks so far. */
function ReportCard({ r, tenantId, ws }: { r: Report; tenantId: string; ws: string }) {
  const v = r.latest_version;
  const val = v?.validation;
  const pct = val && val.figures_checked ? Math.round((val.passed / val.figures_checked) * 100) : null;
  const lane = laneOf(r);
  return (
    <Link className={`rcard lane-${lane}`} to={reportPath(ws, r)}>
      <div className="rcard-top">
        <div className="rcard-thumb">
          {v && v.schema_sha256 && <img loading="lazy" decoding="async" alt="" src={`/api/tenants/${tenantId}/reports/${r.id}/versions/${v.id}/thumb.webp`}
            onError={(e) => { e.currentTarget.style.display = "none"; }} />}
          <span className="rcard-fold" />
        </div>
        <div className="rcard-id">
          <div className="rcard-title">{r.period_label} {REPORT_TYPE_LABEL[r.report_type]}</div>
          <div className="rcard-co">{r.company_name}</div>
          <StatusChip tone={STATUS_TONE[r.status] ?? "neutral"} pulse={r.status === "Processing"}>{r.status}</StatusChip>
        </div>
      </div>
      <div className="rcard-track">
        <StageTrack states={trackOf(r)} />
        <span className="rcard-stage">
          {r.status === "Processing" && v?.stage ? v.stage.replace(/^(\w+):\s*/, "") : LANES.find((l) => l.key === lane)?.title}
        </span>
      </div>
      <div className="rcard-foot">
        {pct !== null && val ? (
          <span className="rcard-meter" title={`${val.passed.toLocaleString()} of ${val.figures_checked.toLocaleString()} figures verified`}>
            <span className="m"><span style={{ width: `${pct}%` }} /></span>
            <b>{val.passed.toLocaleString()}</b>/{val.figures_checked.toLocaleString()} verified
          </span>
        ) : <span>Checks running…</span>}
        <span className="rcard-date">{formatDateTime(r.updated_at).split(",")[0]}</span>
      </div>
    </Link>
  );
}

export default function Home() {
  const tenantId = useTenantId();
  const me = useMe().data;
  const { isAdmin } = useTenantRole(me, tenantId);
  const ws = useWorkspaceSlug();
  const ob = useOnboarding();
  const reports = useReports(tenantId);
  const domain = useQuery({
    queryKey: ["domain", tenantId],
    queryFn: () => api<{ domain: { hostname: string; status: string } | null; site_origin: string; custom_domain_live: boolean }>(`/api/tenants/${tenantId}/domain`),
  });
  const [view, setView] = useState<"board" | "grid">(() => { try { return localStorage.getItem("ppdf:reports-view") === "grid" ? "grid" : "board"; } catch { return "board"; } });
  const choose = (v: "board" | "grid") => { setView(v); try { localStorage.setItem("ppdf:reports-view", v); } catch { /* private mode */ } };
  const [lane, setLane] = useState<Lane | null>(null);
  const [q, setQ] = useState("");
  const all = reports.data?.reports ?? [];
  const counts = Object.fromEntries(LANES.map((l) => [l.key, all.filter((r) => laneOf(r) === l.key).length])) as Record<Lane, number>;
  const needle = q.trim().toLowerCase();
  const list = all.filter((r) => (!lane || laneOf(r) === lane)
    && (!needle || `${r.company_name} ${r.period_label} ${REPORT_TYPE_LABEL[r.report_type]}`.toLowerCase().includes(needle)));
  const empty = reports.isSuccess && all.length === 0;
  const firstKind = ob?.state.firstKind;

  return (
    <div className="home">
      <PageHeader
        title={greeting()}
        subtitle={empty ? "Let's put your first report online. It takes about ten minutes of your time." : "Upload a report, check its numbers, pick a design, publish. Here's where everything stands."}
        actions={<>
          {domain.data && <a className="button secondary" href={domain.data.site_origin} target="_blank" rel="noreferrer">View your site ↗</a>}
          {ob && <button type="button" className="secondary" onClick={() => ob.startTour("dashboard")}>Product tour</button>}
        </>}
      />

      <section className="lanes" aria-label="Where your reports are">
        {LANES.map((l) => (
          <button key={l.key} type="button" data-tour={`lane-${l.key}`} className={`lane-tile tone-${l.tone} ${lane === l.key ? "on" : ""}`}
            aria-pressed={lane === l.key} onClick={() => setLane(lane === l.key ? null : l.key)}>
            <span className="lane-ico" aria-hidden>{LANE_ICON[l.key]}</span>
            <span className="lane-n">{counts[l.key]}</span>
            <span className="lane-t">{l.title}</span>
            <span className="lane-b">{l.blurb}</span>
          </button>
        ))}
      </section>

      {empty ? (
        <section className="empty-hero" data-tour="upload">
          <div className="empty-copy">
            <p className="folio-eyebrow">Start here · upload</p>
            <h2>{firstKind === "annual_report" ? "Drop in your annual report" : firstKind === "investor_presentation" ? "Drop in your investor deck"
              : firstKind === "quarterly_results" ? "Drop in your quarterly results" : "Drop in your first report"}</h2>
            <p className="muted">We'll read the company, year and period for you. Nothing is published until you approve it.</p>
            <ul className="empty-steps">
              <li className="tone-verify"><b>1</b>Every figure checked</li>
              <li className="tone-design"><b>2</b>Your brand applied</li>
              <li className="tone-review"><b>3</b>Side-by-side review</li>
              <li className="tone-publish"><b>4</b>Live, crawlable HTML</li>
            </ul>
          </div>
          {isAdmin ? <Dropzone tenantId={tenantId!} /> : <div className="callout info">You're a reviewer here. Ask an admin to upload the first report.</div>}
        </section>
      ) : isAdmin ? (
        <div data-tour="upload"><Dropzone tenantId={tenantId!} compact={all.length > 0} /></div>
      ) : (
        <div className="callout info">You're a reviewer in this workspace: you can review reports, comment and flag issues. Ask an admin to upload new reports.</div>
      )}

      {reports.isPending && <SkeletonCards count={3} label="Loading reports" />}
      {reports.isError && <p className="error">{reports.error.message}</p>}
      {all.length > 0 && (
        <section className="reports-sec" aria-labelledby="reports-h">
          <div className="reports-bar">
            <h2 id="reports-h">Your reports <span className="count-pill">{list.length}{lane || needle ? ` of ${all.length}` : ""}</span></h2>
            {lane && <button type="button" className="chip chip-neutral chip-x" onClick={() => setLane(null)} aria-label={`Show all reports (now: ${LANES.find((l) => l.key === lane)?.title})`}>{LANES.find((l) => l.key === lane)?.title} ✕</button>}
            <span className="spacer" />
            <input className="search" type="search" placeholder="Search reports" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search reports" />
            <div className="seg-toggle" role="group" aria-label="View">
              <button type="button" aria-pressed={view === "board"} className={view === "board" ? "on" : ""} onClick={() => choose("board")}>Board</button>
              <button type="button" aria-pressed={view === "grid"} className={view === "grid" ? "on" : ""} onClick={() => choose("grid")}>Grid</button>
            </div>
          </div>
          {view === "board" ? (
            <div className="board">
              {LANES.filter((l) => !lane || l.key === lane).map((l) => {
                const items = list.filter((r) => laneOf(r) === l.key);
                return (
                  <div key={l.key} className={`board-col tone-${l.tone}`}>
                    <div className="board-head"><span className="chip-dot" aria-hidden />{l.title}<span className="board-n">{items.length}</span></div>
                    {items.map((r) => <ReportCard key={r.id} r={r} tenantId={tenantId!} ws={ws} />)}
                    {items.length === 0 && <div className="board-empty">{l.key === "live" ? "Nothing live yet" : "Nothing here"}</div>}
                  </div>
                );
              })}
            </div>
          ) : (
            <div className="rgrid">{list.map((r) => <ReportCard key={r.id} r={r} tenantId={tenantId!} ws={ws} />)}</div>
          )}
          {list.length === 0 && <p className="muted">No reports match. <button type="button" className="link" onClick={() => { setQ(""); setLane(null); }}>Clear filters</button></p>}
        </section>
      )}
    </div>
  );
}
