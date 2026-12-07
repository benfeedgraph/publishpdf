/* The shared pieces of the redesigned screens. Colours come from the theme files: one colour per
 * pipeline stage (verify, design, review, publish), plus "working on it" and "needs you". */
import type { ReactNode } from "react";
import type { Report } from "../api";
import { STEPS } from "../steps";

export type Tone = "verify" | "design" | "review" | "publish" | "processing" | "issue" | "neutral";

/** The four places a report can be in the pipeline, in order. */
export type Lane = "checking" | "decide" | "review" | "live";
export const LANES: { key: Lane; title: string; blurb: string; tone: Tone }[] = [
  { key: "checking", title: "Reading & checking", blurb: "We extract every figure and check it", tone: "processing" },
  { key: "decide", title: "Needs your decision", blurb: "A few figures to confirm", tone: "issue" },
  { key: "review", title: "Ready to review", blurb: "Pick a design, compare with the PDF", tone: "review" },
  { key: "live", title: "Live on your site", blurb: "Crawlable HTML, published", tone: "publish" },
];

/** Which lane a report sits in, from the status the API reports. */
export function laneOf(r: Report): Lane {
  switch (r.status) {
    case "Processing": return "checking";
    case "Validation issues": case "Failed": return "decide";
    case "Live": return r.latest_version && r.latest_version.status !== "published" ? "review" : "live";
    default: return "review";
  }
}

export const STATUS_TONE: Record<string, Tone> = {
  Live: "publish", "Needs review": "review", "Validation issues": "issue", Processing: "processing", Failed: "issue", "Draft changes": "design",
};

/** A small pill with a coloured dot: the one way a status is shown everywhere. */
export function StatusChip({ tone = "neutral", children, pulse = false }: { tone?: Tone; children: ReactNode; pulse?: boolean }) {
  return (
    <span className={`chip chip-${tone}${pulse ? " chip-pulse" : ""}`}>
      <span className="chip-dot" aria-hidden />
      {children}
    </span>
  );
}

type TrackState = "done" | "now" | "bad" | "";
const TRACK_SAID: Record<TrackState, string> = { done: "done", now: "in progress", bad: "needs attention", "": "not started" };

/** Four linked dots, one per step (verify, design, review, publish), coloured as each is done. */
export function StageTrack({ states }: { states: TrackState[] }) {
  return (
    <span className="stage-track" role="img" aria-label={STEPS.map((s, i) => `${s.title}: ${TRACK_SAID[states[i] ?? ""]}`).join(", ")}>
      {STEPS.map((s, i) => <span key={s.key} className={`st st-${s.key} ${states[i] ?? ""}`} title={s.title} />)}
    </span>
  );
}

/** Track states for a report card, from the report's status. */
export function trackOf(r: Report): TrackState[] {
  const s = r.latest_version?.status;
  const live = !!r.live_version_id;
  if (s === "processing") return ["now", "", "", live ? "done" : ""];
  if (s === "failed" || s === "validation_issues") return ["bad", "", "", live ? "done" : ""];
  if (s === "needs_review") return ["done", r.theme_override ? "done" : "now", r.theme_override ? "now" : "", live ? "done" : ""];
  if (s === "published" || live) return ["done", "done", "done", "done"];
  return ["done", "", "", ""];
}

/** The page title block: optional crumbs and eyebrow, a big title, a one-line subtitle, actions. */
export function PageHeader({ eyebrow, title, subtitle, actions, crumbs }: {
  eyebrow?: ReactNode; title: ReactNode; subtitle?: ReactNode; actions?: ReactNode; crumbs?: ReactNode;
}) {
  return (
    <header className="folio-head">
      {crumbs && <nav className="folio-crumbs" aria-label="Breadcrumb">{crumbs}</nav>}
      <div className="folio-head-row">
        <div className="folio-head-text">
          {eyebrow && <p className="folio-eyebrow">{eyebrow}</p>}
          <h1>{title}</h1>
          {subtitle && <p className="folio-sub">{subtitle}</p>}
        </div>
        {actions && <div className="folio-head-actions">{actions}</div>}
      </div>
    </header>
  );
}

/** A tick drawn as a line (the check character isn't in every font). */
export function Tick({ size = 12 }: { size?: number }) {
  return <svg className="check-svg" width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="3.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden><path d="M20 6 9 17l-5-5" /></svg>;
}
