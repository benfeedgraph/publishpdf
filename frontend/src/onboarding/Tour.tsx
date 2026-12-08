/* A guided tour: a soft spotlight glides from one part of the real screen to the next, with a coach
 * card beside it. Keyboard: Left / Right to move, Esc to leave, Tab stays inside the card. Focus
 * goes back where it was when the tour ends. With reduced motion nothing glides or pulses. */
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { reducedMotion } from "./store";
import type { Tone } from "../components/ui";

export interface TourStep {
  /** data-tour="..." on the real screen; with several, the first one on screen is used. */
  target: string | string[];
  title: string;
  body: ReactNode;
  tone: Tone;
  art?: ReactNode;           // a small animated picture for the step
  kicker?: string;
}

interface Box { top: number; left: number; width: number; height: number }
const PAD = 10;

function findTarget(target: TourStep["target"]): HTMLElement | null {
  for (const t of Array.isArray(target) ? target : [target]) {
    const el = document.querySelector<HTMLElement>(`[data-tour="${t}"]`);
    if (el && el.getClientRects().length) return el;
  }
  return null;
}

export default function Tour({ steps, onClose, label }: { steps: TourStep[]; onClose: (finished: boolean) => void; label: string }) {
  const [i, setI] = useState(0);
  const [box, setBox] = useState<Box | null>(null);
  const card = useRef<HTMLDivElement>(null);
  const [cardPos, setCardPos] = useState<{ top: number; left: number; side: string }>({ top: 0, left: 0, side: "below" });
  const step = steps[i];
  const last = i === steps.length - 1;

  // Give focus back to whatever had it before the tour.
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    return () => { before?.focus?.({ preventScroll: true }); };
  }, []);

  const measure = useCallback(() => {
    const el = findTarget(step.target);
    if (!el) { setBox(null); return; }
    const r = el.getBoundingClientRect();
    setBox({ top: r.top - PAD, left: r.left - PAD, width: r.width + PAD * 2, height: r.height + PAD * 2 });
  }, [step.target]);

  // Bring the target into view, then measure it (again after the scroll settles).
  useLayoutEffect(() => {
    const el = findTarget(step.target);
    if (el) {
      const r = el.getBoundingClientRect();
      if (r.top < 80 || r.bottom > window.innerHeight - 220) el.scrollIntoView({ block: "center", behavior: reducedMotion() ? "auto" : "smooth" });
    }
    measure();
    const t = window.setTimeout(measure, 380);
    return () => window.clearTimeout(t);
  }, [measure, step.target]);
  useEffect(() => {
    const on = () => measure();
    window.addEventListener("resize", on); window.addEventListener("scroll", on, true);
    return () => { window.removeEventListener("resize", on); window.removeEventListener("scroll", on, true); };
  }, [measure]);

  // Put the card where there is room: below, above, right or left of the spotlight.
  useLayoutEffect(() => {
    const c = card.current; if (!c) return;
    const cw = c.offsetWidth, ch = c.offsetHeight, vw = window.innerWidth, vh = window.innerHeight, gap = 16;
    const clampX = (x: number) => Math.max(12, Math.min(vw - cw - 12, x));
    const clampY = (y: number) => Math.max(12, Math.min(vh - ch - 12, y));
    if (!box) { setCardPos({ top: clampY((vh - ch) / 2), left: clampX((vw - cw) / 2), side: "center" }); return; }
    if (box.top + box.height + gap + ch < vh) setCardPos({ top: box.top + box.height + gap, left: clampX(box.left), side: "below" });
    else if (box.top - gap - ch > 0) setCardPos({ top: box.top - gap - ch, left: clampX(box.left), side: "above" });
    else if (box.left + box.width + gap + cw < vw) setCardPos({ top: clampY(box.top), left: box.left + box.width + gap, side: "right" });
    else if (box.left - gap - cw > 0) setCardPos({ top: clampY(box.top), left: box.left - gap - cw, side: "left" });
    else setCardPos({ top: clampY(vh - ch - 12), left: clampX((vw - cw) / 2), side: "above" });
  }, [box, i]);

  const next = useCallback(() => (last ? onClose(true) : setI((n) => n + 1)), [last, onClose]);
  const back = useCallback(() => setI((n) => Math.max(0, n - 1)), []);
  useEffect(() => {
    const k = (e: KeyboardEvent) => {
      if (e.key === "Escape") { e.preventDefault(); onClose(false); }
      else if (e.key === "ArrowRight") { e.preventDefault(); next(); }
      else if (e.key === "ArrowLeft") { e.preventDefault(); back(); }
      else if (e.key === "Tab" && card.current) {
        // Keep Tab inside the coach card.
        const f = [...card.current.querySelectorAll<HTMLElement>("button, a[href]")];
        if (!f.length) return;
        const first = f[0], end = f[f.length - 1];
        if (e.shiftKey && (document.activeElement === first || !card.current.contains(document.activeElement))) { e.preventDefault(); end.focus(); }
        else if (!e.shiftKey && (document.activeElement === end || !card.current.contains(document.activeElement))) { e.preventDefault(); first.focus(); }
      }
    };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [next, back, onClose]);
  useEffect(() => { card.current?.querySelector<HTMLButtonElement>(".tour-next")?.focus({ preventScroll: true }); }, [i]);

  return createPortal(
    <div className="tour" role="dialog" aria-modal="true" aria-label={label} aria-describedby="tour-body">
      <div className="tour-catch" />
      {box ? (
        <div className={`tour-spot tone-${step.tone}`} style={{ top: box.top, left: box.left, width: box.width, height: box.height }} aria-hidden>
          <span className="tour-ring" />
        </div>
      ) : <div className="tour-dim" aria-hidden />}
      <div ref={card} key={i} className={`tour-card side-${cardPos.side} tone-${step.tone}`} style={{ top: cardPos.top, left: cardPos.left }}>
        {step.art && <div className="tour-art" aria-hidden>{step.art}</div>}
        <div className="tour-text">
          <p className="tour-kicker"><span className="tour-count" aria-label={`Step ${i + 1} of ${steps.length}`}>{i + 1}/{steps.length}</span>{step.kicker}</p>
          <h2 aria-live="polite">{step.title}</h2>
          <div id="tour-body" className="tour-body">{step.body}</div>
        </div>
        <div className="tour-foot">
          <div className="tour-dots" aria-hidden>{steps.map((_, n) => <span key={n} className={n === i ? "on" : n < i ? "past" : ""} />)}</div>
          <button type="button" className="link tour-skip" onClick={() => onClose(false)}>{last ? "Close" : "Skip tour"}</button>
          {i > 0 && <button type="button" className="secondary" onClick={back}>Back</button>}
          <button type="button" className="primary tour-next" onClick={next}>{last ? "Got it, let's go" : "Next"}</button>
        </div>
      </div>
    </div>,
    document.body,
  );
}
