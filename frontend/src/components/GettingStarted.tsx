import { useQuery } from "@tanstack/react-query";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useLocation, useSearchParams } from "react-router-dom";
import { api, type Me, type Report } from "../api";
import { TOUR_SIGNED_IN } from "../enter";
import { reportPath, workspacePath } from "../paths";
import { STEP } from "../steps";
import { useReports } from "../workspace";
import { Mark } from "./Brand";
import { IconCheck } from "./Icons";

/* The guided tour. Each time an admin signs in, a welcome pop-up offers it (Start, or Not now)
 * until they finish it or skip it. Once started, a pointer sits next to the one thing to do for
 * the step they're on; when that's done it moves to the next one, and a last pop-up says the page
 * is live. It carries on with a PDF that's in progress, or starts at the upload. Kept in this
 * browser only; ?guide=1 in the address brings the welcome back. */

type Phase = "welcome" | "later" | "tour" | "done";
type Saved = { phase: Phase; report?: string; known?: string[]; reviewed?: boolean; laterAt?: number };
const storageKey = (user: string, tenant: string) => `ppdf:tour:${user}:${tenant}`;

function load(key: string): Saved | null {
  try {
    const saved = JSON.parse(localStorage.getItem(key) ?? "null") as Saved | null;
    return saved?.phase ? saved : null;
  } catch { return null; }
}

function useSaved(key: string) {
  const [state, setState] = useState(() => ({ key, saved: load(key) }));
  // Another workspace or person: that one's tour.
  if (state.key !== key) setState({ key, saved: load(key) });
  const save = (next: Saved) => {
    setState({ key, saved: next });
    try { localStorage.setItem(key, JSON.stringify(next)); } catch { /* kept for this visit */ }
  };
  return [state.key === key ? state.saved : null, save] as const;
}

/** When this browser last signed in (enterApp notes it): "Not now" waits for the next sign-in. */
function lastSignIn(): number {
  try { return Number(localStorage.getItem(TOUR_SIGNED_IN)) || 0; } catch { return 0; }
}

const TITLES = ["Upload your PDF", STEP.verify.title, STEP.review.title, STEP.publish.title];

/** Which of the four steps are done for the report the tour follows, and the one to do now
 *  (-1 once the page is live). Review counts as done once they move on to Approve & publish. */
export function guideProgress(report: Report | undefined, reviewed: boolean) {
  const v = report?.latest_version;
  const live = !!report?.live_version_id;
  const checked = live || (!!v && !["processing", "failed", "validation_issues"].includes(v.status));
  const done = [!!report, checked, live || (checked && reviewed), live];
  return { done, at: done.indexOf(false), checked, live };
}

/** The PDF a new tour picks up: the most recently changed one that isn't live yet, if any. */
export function inProgress(reports: Report[]): Report | undefined {
  return reports.filter((r) => !r.live_version_id).sort((a, b) => b.updated_at.localeCompare(a.updated_at))[0];
}

/** One place the pointer can sit: the first of a step's stops found on screen is used. */
type Stop = { sel: string; title: string; body: string; dim?: boolean; side?: "bottom" | "top" | "right" | "left" };

export default function GettingStarted({ me, tenantId, ws }: { me: Me; tenantId: string; ws: string }) {
  const key = storageKey(me.user.id, tenantId);
  const [saved, save] = useSaved(key);
  const [params, setParams] = useSearchParams();
  const { pathname } = useLocation();
  const reports = useReports(tenantId);
  const phase: Phase = saved?.phase ?? "welcome";
  const touring = phase === "tour";
  const domain = useQuery({
    queryKey: ["domain", tenantId],
    queryFn: () => api<{ site_origin: string }>(`/api/tenants/${tenantId}/domain`),
    enabled: touring,
  });

  // ?guide=1 brings the welcome back (for a demo, or to take the tour again).
  useEffect(() => {
    if (params.get("guide") !== "1") return;
    save({ phase: "welcome" });
    const next = new URLSearchParams(params);
    next.delete("guide");
    setParams(next, { replace: true });
  });

  const list = reports.data?.reports ?? [];
  const pending = inProgress(list);
  // The PDF the tour follows: the one it picked up when it started, else the first one
  // uploaded since then.
  const report: Report | undefined = touring
    ? list.find((r) => r.id === saved?.report) ?? list.find((r) => !(saved?.known ?? []).includes(r.id))
    : pending;
  const v = report?.latest_version;
  const { done, at, checked } = guideProgress(report, touring && !!saved?.reviewed);

  // Where the person is: the PDFs page, or one of this report's steps.
  const base = report ? reportPath(ws, report) : null;
  const onHome = pathname === workspacePath(ws);
  const onReport = !!base && (pathname === base || pathname.startsWith(`${base}/`));
  const page = onReport ? pathname.slice(base!.length + 1) || "verify" : null;

  // Remember the report, and that its page was reviewed (they went on to Approve & publish).
  useEffect(() => {
    if (!touring || !report) return;
    const reviewed = !!saved!.reviewed || (checked && page === "publish");
    if (saved!.report !== report.id || reviewed !== !!saved!.reviewed) save({ ...saved!, report: report.id, reviewed });
  });

  if (phase === "done" || reports.isPending || !reports.data) return null;

  const first = me.user.name?.trim().split(/\s+/)[0];
  const finish = () => save({ ...(saved ?? {}), phase: "done" });

  if (phase === "welcome" || (phase === "later" && lastSignIn() > (saved?.laterAt ?? 0))) {
    const start = () => save(pending ? { phase: "tour", report: pending.id } : { phase: "tour", known: list.map((r) => r.id) });
    return <Welcome name={first} report={pending} onStart={start} onLater={() => save({ ...(saved ?? {}), phase: "later", laterAt: Date.now() })} />;
  }
  if (!touring) return null;

  if (at === -1) {
    const liveUrl = domain.data && report ? `${domain.data.site_origin}${report.public_path ?? report.path}` : null;
    return <Finished liveUrl={liveUrl} onDone={finish} />;
  }

  // Where the pointer sits for the step to do now, wherever the person is.
  const nav = `.sidebar .nav a[href="${workspacePath(ws)}"]`;
  const card = base ? `a.report-card[href="${base}"]` : nav;
  const away = (body: string): Stop[] => [
    { sel: card, title: "Open your PDF", body, dim: true },
    { sel: nav, title: "Open your PDFs", body, dim: true, side: "right" },
  ];
  const tab = (n: number, title: string, body: string): Stop => ({ sel: `.stepper .step:nth-child(${n})`, title, body, dim: true });
  let stops: Stop[] = [];
  if (at === 0) {
    stops = onHome
      ? [{ sel: ".dropzone", title: "Upload your PDF", body: "Drop a PDF here, or click to choose one. We fill in its details for you.", dim: true }]
      : [{ sel: nav, title: "Upload your PDF", body: "Open PDFs to upload your file.", dim: true, side: "right" }];
  } else if (at === 1) {
    stops = !onReport ? away("It's being checked now. Open it to follow along.")
      : page !== "verify" ? [tab(1, "Back to the checks", `Open ${STEP.verify.title} to see where your PDF is.`)]
      : v?.status === "failed" ? [{ sel: ".card > .callout.bad ~ button.primary", title: "The build stopped", body: "Click Try again. If it stops again, try another PDF.", dim: true }]
      : v?.status === "validation_issues" ? [
          { sel: ".qr-bar button.primary", title: "A few figures need you", body: "Check each one against the PDF, mark any that are wrong, then click here.", side: "top" },
          tab(1, "A few figures need you", "Look through the flagged figures below and confirm or correct each one."),
        ]
      : [
          { sel: ".card:has(> .progress)", title: "We're checking your PDF", body: "We read every page and check each figure. It takes a minute or two. We'll point to the next step when it's ready." },
          tab(1, "We're checking your PDF", "We'll point to the next step when it's ready."),
        ];
  } else if (at === 2) {
    stops = !onReport ? away("Your web page is ready to review.")
      : page === "review" || page === "design"
        ? [{ sel: ".wizard-footer .wf-actions button.primary", title: "Review your page", body: "Compare the web page with your PDF. Change the design if you like. When it looks right, click here.", side: "top" }]
        : [tab(2, "Your page is ready", `Every figure is checked. Open ${STEP.review.title} to see your web page.`)];
  } else {
    stops = !onReport ? away("It's ready to publish.")
      : page === "publish"
        ? [
            { sel: ".card.publish label.check:has(input:not(:checked):not(:disabled))", title: "Approve your page", body: "Tick this box to confirm you've checked the figures.", dim: true },
            { sel: ".card.publish .btn-row button.primary:not(:disabled)", title: "Publish it", body: "Click Approve and publish. Your page goes live with its own link.", dim: true },
          ]
        : [tab(3, "Last step", `Open ${STEP.publish.title} to put your page live.`)];
  }
  return <Pointer n={at} done={done} stops={stops} onSkip={finish} />;
}

/** The pop-up offered at sign-in. With a PDF in progress, the steps already done are ticked. */
function Welcome({ name, report, onStart, onLater }: { name?: string; report?: Report; onStart: () => void; onLater: () => void }) {
  const start = useRef<HTMLButtonElement>(null);
  useEffect(() => { start.current?.focus(); }, []);
  const { done, at } = guideProgress(report, false);
  return createPortal(
    <div className="modal-backdrop guide-backdrop" role="dialog" aria-modal="true" aria-labelledby="guide-welcome-h">
      <div className="modal guide-pop">
        <div className="guide-pop-mark" aria-hidden><Mark size={26} /></div>
        <h2 id="guide-welcome-h">{name ? `Welcome, ${name}` : "Welcome to PublishPDF"}</h2>
        <p className="guide-pop-lead">{report
          ? `Let's put your ${report.period_label} PDF live. We'll show you where to click for each step that's left.`
          : "Let's turn a PDF into a web page you can share. It takes four steps, and we'll show you where to click."}</p>
        <ol className="guide-pop-steps">
          {TITLES.map((t, i) => (
            <li key={t} className={done[i] ? "done" : i === at ? "now" : ""}>
              <span className="guide-n" aria-hidden>{done[i] ? <IconCheck size={12} /> : i + 1}</span>{t}
            </li>
          ))}
        </ol>
        <div className="guide-pop-actions">
          <button type="button" className="secondary" onClick={onLater}>Not now</button>
          <button type="button" className="primary" ref={start} onClick={onStart}>{at > 0 ? "Continue →" : "Start →"}</button>
        </div>
      </div>
    </div>,
    document.body,
  );
}

/** The pop-up once the page is live. */
function Finished({ liveUrl, onDone }: { liveUrl: string | null; onDone: () => void }) {
  return createPortal(
    <div className="modal-backdrop guide-backdrop" role="dialog" aria-modal="true" aria-labelledby="guide-done-h">
      <div className="modal guide-pop">
        <div className="guide-pop-mark ok" aria-hidden><IconCheck size={24} /></div>
        <h2 id="guide-done-h">Your page is live</h2>
        <p className="guide-pop-lead">Anyone with the link can read it, on any phone. Next time, just drop in a PDF and follow the same four steps.</p>
        <div className="guide-pop-actions">
          <button type="button" className="secondary" onClick={onDone}>Done</button>
          {liveUrl && <a className="button primary" href={liveUrl} target="_blank" rel="noreferrer" onClick={onDone}>Open your page ↗</a>}
        </div>
      </div>
    </div>,
    document.body,
  );
}

/** The pointer: a small card with an arrow, next to the thing to do now, with a ring around it
 *  (and the rest of the page dimmed when the step is one click). It follows the thing as the
 *  page scrolls or changes, and hides while another pop-up is open. */
function Pointer({ n, done, stops, onSkip }: { n: number; done: boolean[]; stops: Stop[]; onSkip: () => void }) {
  const [hit, setHit] = useState<{ i: number; r: DOMRect } | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ w: 300, h: 150 });
  const stopsKey = stops.map((s) => s.sel).join("|");
  const list = useRef(stops);
  list.current = stops;
  const scrolled = useRef("");

  useEffect(() => {
    let frame = 0;
    let last = "";
    let marked: Element | null = null;
    const loop = () => {
      const stops = list.current;
      let found: { i: number; el: Element; r: DOMRect } | null = null;
      if (!document.querySelector(".modal-backdrop:not(.guide-backdrop), .bp-overlay")) {
        for (let i = 0; i < stops.length && !found; i++) {
          const el = document.querySelector(stops[i].sel);
          const r = el?.getBoundingClientRect();
          if (el && r && r.width > 0 && r.height > 0) found = { i, el, r };
        }
      }
      if ((found?.el ?? null) !== marked) {
        marked?.removeAttribute("data-guide-spot");
        found?.el.setAttribute("data-guide-spot", "");
        marked = found?.el ?? null;
      }
      // Bring it into view once, when the pointer first lands on it.
      if (found && scrolled.current !== `${n}:${stops[found.i].sel}`) {
        scrolled.current = `${n}:${stops[found.i].sel}`;
        if (found.r.top < 0 || found.r.bottom > window.innerHeight) found.el.scrollIntoView({ block: "center", behavior: "smooth" });
      }
      const k = found ? [found.i, found.r.top, found.r.left, found.r.width, found.r.height, window.innerWidth, window.innerHeight].map(Math.round).join("|") : "";
      if (k !== last) { last = k; setHit(found ? { i: found.i, r: found.r } : null); }
      frame = requestAnimationFrame(loop);
    };
    loop();
    return () => { cancelAnimationFrame(frame); marked?.removeAttribute("data-guide-spot"); };
  }, [stopsKey, n]);

  useLayoutEffect(() => {
    const el = box.current;
    if (el && (el.offsetWidth !== size.w || el.offsetHeight !== size.h)) setSize({ w: el.offsetWidth, h: el.offsetHeight });
  });

  if (!hit || !stops[hit.i]) return null;
  const stop = stops[hit.i];
  const { r } = hit;
  const vw = window.innerWidth, vh = window.innerHeight, gap = 14, edge = 12;
  const { w, h } = size;
  const fits = {
    bottom: r.bottom + gap + h <= vh - edge,
    top: r.top - gap - h >= edge,
    right: r.right + gap + w <= vw - edge,
    left: r.left - gap - w >= edge,
  };
  const order = [stop.side ?? "bottom", "bottom", "top", "right", "left"] as const;
  const side = order.find((s) => fits[s]) ?? "inside";
  const clamp = (x: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, x));
  let top: number, left: number, arrow = 0;
  if (side === "bottom" || side === "top") {
    left = clamp(r.left + r.width / 2 - w / 2, edge, vw - w - edge);
    top = side === "bottom" ? r.bottom + gap : r.top - gap - h;
    arrow = clamp(r.left + r.width / 2 - left, 20, w - 20);
  } else if (side === "right" || side === "left") {
    top = clamp(r.top + r.height / 2 - h / 2, edge, vh - h - edge);
    left = side === "right" ? r.right + gap : r.left - gap - w;
    arrow = clamp(r.top + r.height / 2 - top, 20, h - 20);
  } else {
    // Bigger than the window: sit over its lower part, inside the window.
    left = clamp(r.left + r.width / 2 - w / 2, edge, vw - w - edge);
    top = clamp(Math.min(r.bottom, vh) - h - gap, edge, vh - h - edge);
  }
  const pad = 6;

  return createPortal(
    <>
      {stop.dim && <div className="guide-hole" aria-hidden style={{ top: r.top - pad, left: r.left - pad, width: r.width + pad * 2, height: r.height + pad * 2 }} />}
      <div ref={box} className={`guide-tip at-${side}`} style={{ top, left }} role="dialog" aria-label={`Step ${n + 1} of 4: ${stop.title}`} key={`${n}-${hit.i}`}>
        {side !== "inside" && <span className="guide-arrow" aria-hidden style={side === "bottom" || side === "top" ? { left: arrow } : { top: arrow }} />}
        <div className="guide-eyebrow">
          <span>Step {n + 1} of 4</span>
          {n > 0 && <span className="guide-prev"><IconCheck size={12} /> Step {n} done</span>}
        </div>
        <strong className="guide-title">{stop.title}</strong>
        <p>{stop.body}</p>
        <div className="guide-foot">
          <span className="guide-dots" aria-hidden>{done.map((d, i) => <i key={i} className={d ? "done" : i === n ? "now" : ""} />)}</span>
          <button type="button" className="link guide-skip" onClick={onSkip}>Skip tour</button>
        </div>
      </div>
    </>,
    document.body,
  );
}
