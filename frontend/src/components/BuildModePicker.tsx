import { pagesFor } from "../allowance";
import { IconCheck, IconSparkle } from "./Icons";

export type BuildMode = "layout" | "full";

export interface BuildOption {
  mode: BuildMode;
  max_credits: number;
  max_usd: number;
  parts: { layout: number; labels: number; check: number };
  available: boolean;
  unavailable_reason: string | null;
  labels_available: boolean;
}

export interface BuildOptions {
  default: BuildMode;
  options: BuildOption[];
  allowance: { limit: number | null; used: number; remaining: number | null; balance?: number; available?: number | null } | null;
  credit_usd: number;
  /** The extractive "overview" landing page, offered only for long reports. */
  landing?: { available: boolean; min_pages: number };
  /** How many of the nine checks can run on one figure of this PDF (null: not known). */
  checks?: { total: number; max_per_figure: number; scanned: "none" | "some" | "all" } | null;
  /** How the page looks (backend/app/editions.py): a rebuilt web page, or every page as printed. */
  editions?: { default: "web" | "exact"; options: { key: "web" | "exact"; title: string; description: string }[] };
}

/** The figure-checks claim, true for every figure of this PDF: the second PDF parser needs a
 *  text layer, so a scanned PDF gets at most 8 of the 9 checks. */
function checksText(c: BuildOptions["checks"]): string {
  if (!c) return "Up to 9 checks run on each figure, where they apply (8 on scanned pages)";
  if (c.scanned === "all") return `Up to ${c.max_per_figure} checks run on each figure (a scanned PDF has no text layer for the second PDF parser)`;
  if (c.scanned === "some") return `Up to ${c.max_per_figure} checks run on each figure, where they apply (${c.max_per_figure - 1} on this PDF's scanned pages)`;
  return `Up to ${c.max_per_figure} checks run on each figure, where they apply`;
}

/** Opt-in extractive "overview" landing page for long reports. No AI, no credits: a second
 *  page composed entirely of content already in the report. Shown only when it's available. */
export function LandingOption({ data, value, onChange }: {
  data: BuildOptions; value: boolean; onChange: (v: boolean) => void;
}) {
  if (!data.landing?.available) return null;
  return (
    <fieldset className="build-picker landing-picker">
      <legend>A short overview page?</legend>
      <label className={`landing-option${value ? " on" : ""}`}>
        <input type="checkbox" checked={value} onChange={(e) => onChange(e.target.checked)} />
        <span className="lo-body">
          <span className="lo-title">Add an overview page</span>
          <span className="bo-summary">A short landing page that pulls this report's own highlights, key figures and
            contents onto one page, linking into the full report. It is free: no AI, and every word and number is copied
            unchanged from the report.</span>
          <span className="bo-best">Best for: long reports ({data.landing.min_pages}+ pages). The full report keeps its own address.</span>
        </span>
      </label>
    </fieldset>
  );
}

export const BUILD_MODE_LABEL: Record<BuildMode, string> = {
  layout: "AI just for layout",
  full: "Use AI to build the page",
};

const SUMMARY: Record<BuildMode, string> = {
  layout: "AI designs every page as a real web page. You review any figures the checks flag.",
  full: "AI design, plus AI help checking figures.",
};

function points(o: BuildOption, checks: BuildOptions["checks"]): string[] {
  if (o.mode === "layout") return ["Every page rebuilt as a web page: headings, cards, stat tiles, galleries", "AI never writes words or numbers; it only arranges them",
    `${checksText(checks)}. Anything they flag waits for you to review`];
  return [`Everything in “${BUILD_MODE_LABEL.layout}”, and:`, "AI double-checks flagged figures first, so fewer are left for you",
    ...(o.labels_available ? ["AI names sections our rules can't"] : [])];
}

const BEST: Record<BuildMode, string> = {
  layout: "Most PDFs: a clean, readable web page",
  full: "Long or scanned PDFs, and reports full of figures: least for you to review",
};

const rows = (checks: BuildOptions["checks"]): { label: string; cells: Record<BuildMode, string> }[] => [
  { label: "Words and numbers", cells: { layout: "Always from the PDF", full: "Always from the PDF" } },
  { label: `Up to ${checks?.max_per_figure ?? 9} checks per figure`, cells: { layout: "Yes, flagged figures come to you", full: "Yes, AI re-reads flagged figures first" } },
  { label: "Every page", cells: { layout: "Rebuilt as a web page by AI", full: "Rebuilt as a web page by AI" } },
  { label: "Figures flagged by checks", cells: { layout: "You review every one", full: "AI double-checks first; you review what's left" } },
  { label: "Section labels", cells: { layout: "Rules", full: "Rules, then AI for the rest" } },
];

/** The most of the workspace's monthly pages an option can use: kept in AI credits, shown as pages
 *  (../allowance.ts). */
const pagesText = (credits: number) => `${pagesFor(credits).toLocaleString()} page${pagesFor(credits) === 1 ? "" : "s"}`;
const creditText = (o: BuildOption) => (o.max_credits === 0 ? "Free" : `Up to ${pagesText(o.max_credits)}`);

/** The ways to build a PDF's page: what each does and the most of the allowance it can use. */
export default function BuildModePicker({ data, value, onChange, current }: {
  data: BuildOptions; value: BuildMode; onChange: (m: BuildMode) => void; current?: BuildMode | null;
}) {
  const a = data.allowance;
  const chosen = data.options.find((o) => o.mode === value);
  // What AI may still spend: the month's allowance left plus any bought top-ups.
  const left = a ? (a.available ?? a.remaining) : null;
  const short = !!chosen && left !== null && chosen.max_credits > left;
  return (
    <fieldset className="build-picker">
      <legend>How should we build the web page?</legend>
      <div className="build-options" role="radiogroup">
        {data.options.map((o) => {
          const on = value === o.mode;
          const rec = o.mode === data.default;
          return (
            <label key={o.mode} className={`build-option${on ? " on" : ""}${rec ? " rec" : ""}${o.available ? "" : " disabled"}`}>
              {rec && <span className="bo-ribbon">Recommended</span>}
              <input type="radio" name="build_mode" value={o.mode} checked={on} disabled={!o.available} onChange={() => onChange(o.mode)} />
              <span className="bo-head">
                <span className="bo-radio" aria-hidden />
                <span className="bo-title">{BUILD_MODE_LABEL[o.mode]}</span>
                <span className="bo-spark" aria-hidden><IconSparkle size={16} /></span>
              </span>
              <span className="bo-price">
                <span className={`bo-credits${o.max_credits ? "" : " free"}`}>{creditText(o)}</span>
                {o.max_credits > 0 && <span className="bo-usd">of your monthly pages, at most</span>}
                {current === o.mode && <span className="badge">Current</span>}
              </span>
              <span className="bo-summary">{SUMMARY[o.mode]}</span>
              <ul className="bo-points">
                {points(o, data.checks).map((p) => <li key={p}><IconCheck size={14} />{p}</li>)}
              </ul>
              <span className="bo-best">Best for: {BEST[o.mode]}</span>
              {o.mode === "full" && o.max_credits > 0 && (
                <span className="bo-split">Layout up to {pagesText(o.parts.layout)} · double-check up to {pagesText(o.parts.check)}{o.labels_available ? ` · labels up to ${pagesText(o.parts.labels)}` : ""}</span>
              )}
              {!o.available && <span className="error small">{o.unavailable_reason}</span>}
            </label>
          );
        })}
      </div>
      <p className="bo-note">
        Pages shown are the most of your monthly pages an option can use. Most PDFs use far less: only design-heavy pages go
        to the AI, a layout already made for this PDF is reused for free, and the double-check only runs if figures are flagged.
        {a && (a.limit === null ? " Your workspace has no monthly limit." :
          ` You have about ${pagesText(a.remaining!)} of ${pagesText(a.limit)} left this month` +
          (a.balance ? `, plus about ${pagesText(a.balance)} you added.` : "."))}
      </p>
      {short && (
        <p className="callout warn small" style={{ marginTop: 8 }}>
          This could need more than the {pagesText(left!)} you have left. AI stops when they run out: the rest of the page
          is built without AI, and nothing fails.
        </p>
      )}
      <details className="bo-compare">
        <summary className="small">Compare the options</summary>
        <div className="table-wrap">
          <table>
            <thead><tr><th />{data.options.map((o) => <th key={o.mode}>{BUILD_MODE_LABEL[o.mode]}</th>)}</tr></thead>
            <tbody>
              {rows(data.checks).map((r) => (
                <tr key={r.label}><th scope="row">{r.label}</th>{data.options.map((o) => <td key={o.mode}>{r.cells[o.mode]}</td>)}</tr>
              ))}
              <tr><th scope="row">Most pages this PDF can use</th>{data.options.map((o) => <td key={o.mode}><strong>{creditText(o)}</strong></td>)}</tr>
            </tbody>
          </table>
        </div>
      </details>
    </fieldset>
  );
}
