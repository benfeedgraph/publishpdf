import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import type { Report } from "../api";
import { reportPath, workspacePath } from "../links";
import type { StepKey } from "../steps";
import { Tick } from "../components/ui";
import { Confetti } from "./Art";
import { useOnboarding } from "./store";

interface Item { key: string; title: string; hint: string; done: boolean; tone: string; cta?: { label: string; to: string } }

/** The five things between signing up and a live page, worked out from the reports themselves
 *  (the reports API), never from what was clicked in this browser. */
export function checklistItems(tenantId: string, reports: Report[]): Item[] {
  const open = (r: Report, step: StepKey) => reportPath(tenantId, r, step);
  const uploaded = reports.length > 0;
  const verifiedR = reports.find((r) => ["needs_review", "published"].includes(r.latest_version?.status ?? "") || !!r.live_version_id);
  // A design of its own, or a page already live (the workspace design was kept and published).
  const designedR = reports.find((r) => !!r.theme_override || !!r.live_version_id);
  const liveR = reports.find((r) => !!r.live_version_id);
  const waiting = reports.find((r) => r.status === "Processing");
  const deciding = reports.find((r) => r.status === "Validation issues" || r.status === "Failed");
  return [
    { key: "ws", title: "Create your workspace", hint: "Done. Welcome aboard.", done: true, tone: "neutral" },
    { key: "upload", title: "Upload a PDF and confirm its details", hint: "Company, year, period and type are filled in for you.", done: uploaded, tone: "processing",
      cta: { label: "Upload", to: workspacePath(tenantId, "upload") } },
    { key: "verify", title: "Verify the numbers", hint: waiting && !verifiedR ? "We're checking it now. It usually takes a few minutes." : "Decide on anything we flagged.",
      done: !!verifiedR, tone: "verify", cta: uploaded ? { label: "Open", to: open(deciding ?? waiting ?? reports[0], "verify") } : undefined },
    { key: "design", title: "Pick a design and review the page", hint: "Compare it side by side with the PDF.", done: !!designedR, tone: "design",
      cta: verifiedR ? { label: "Open", to: open(verifiedR, "design") } : undefined },
    { key: "publish", title: "Approve and publish", hint: "Your page goes live as crawlable HTML.", done: !!liveR, tone: "publish",
      cta: verifiedR ? { label: "Open", to: open(verifiedR, "publish") } : undefined },
  ];
}

export default function Checklist({ tenantId, reports }: { tenantId: string; reports: Report[] }) {
  const ob = useOnboarding()!;
  const items = checklistItems(tenantId, reports);
  const done = items.filter((x) => x.done).length;
  const all = done === items.length;
  const open = ob.checklistOpen;
  const [burst, setBurst] = useState(false);
  useEffect(() => {
    if (all && open && !ob.state.celebrated) { setBurst(true); ob.update({ celebrated: true }); }
  }, [all, open, ob]);
  const nextItem = items.find((x) => !x.done);
  const pct = Math.round((done / items.length) * 100);
  const R = 15, C = 2 * Math.PI * R;
  return (
    <div className={`checklist ${open ? "open" : ""}`} data-tour="checklist">
      {open && (
        <section className="cl-panel" aria-labelledby="cl-h">
          {burst && <Confetti />}
          <header className="cl-head">
            <div>
              <p className="folio-eyebrow">{all ? "All done" : "Getting started"}</p>
              <h2 id="cl-h">{all ? "Your first report is live" : "Get your first report live"}</h2>
            </div>
            <button type="button" className="link cl-x" aria-label="Minimise the checklist" onClick={() => ob.setChecklistOpen(false)}>
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" aria-hidden><path d="M5 12h14" /></svg>
            </button>
          </header>
          <div className="cl-bar" role="progressbar" aria-valuemin={0} aria-valuemax={items.length} aria-valuenow={done} aria-label={`${done} of ${items.length} done`}><span style={{ width: `${pct}%` }} /></div>
          <p className="cl-count">{done} of {items.length} done{nextItem ? `. Next: ${nextItem.title}` : ""}</p>
          <ol className="cl-items">
            {items.map((x) => (
              <li key={x.key} className={`${x.done ? "done" : ""} ${x === nextItem ? "next" : ""} tone-${x.tone}`}>
                <span className="cl-box" aria-hidden>{x.done ? <Tick size={13} /> : null}</span>
                <div className="cl-t"><b>{x.title}</b><span>{x.hint}</span></div>
                {!x.done && x.cta && <Link className="cl-cta" to={x.cta.to} onClick={() => ob.setChecklistOpen(false)}>{x.cta.label} →</Link>}
                <span className="sr-only">{x.done ? "(done)" : "(to do)"}</span>
              </li>
            ))}
          </ol>
          <footer className="cl-foot">
            <button type="button" className="link" onClick={() => ob.startTour("dashboard")}>↻ Replay the tour</button>
            <button type="button" className="link muted" onClick={() => { ob.update({ checklistHidden: true }); ob.setChecklistOpen(false); }}>Hide checklist</button>
          </footer>
        </section>
      )}
      <button type="button" className="cl-launch" aria-expanded={open} onClick={() => ob.setChecklistOpen(!open)}
        aria-label={`${all ? "You're live" : "Get your first report live"}: ${done} of ${items.length} done`}>
        <svg width="36" height="36" viewBox="0 0 36 36" aria-hidden>
          <circle cx="18" cy="18" r={R} className="ring-bg" />
          <circle cx="18" cy="18" r={R} className="ring-fg" strokeDasharray={C} strokeDashoffset={C * (1 - done / items.length)} />
        </svg>
        <span className="cl-launch-n" aria-hidden>{done}/{items.length}</span>
        <span className="cl-launch-t" aria-hidden>{all ? "You're live!" : "Get your first report live"}</span>
      </button>
    </div>
  );
}
