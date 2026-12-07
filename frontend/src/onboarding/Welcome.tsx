import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Tick } from "../components/ui";
import { TransformArt } from "./Art";
import { useOnboarding } from "./store";

const KINDS = [["annual_report", "Annual report"], ["quarterly_results", "Quarterly results"], ["investor_presentation", "Investor deck"], ["other", "Something else"]];

/** First visit: what PublishPDF does, in one picture, and a choice of tour or explore. */
export default function Welcome() {
  const ob = useOnboarding()!;
  const [kind, setKind] = useState(ob.state.firstKind ?? "");
  const box = useRef<HTMLDivElement>(null);
  const first = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    first.current?.focus({ preventScroll: true });
    return () => { before?.focus?.({ preventScroll: true }); };
  }, []);
  useEffect(() => {
    const k = (e: KeyboardEvent) => {
      if (e.key === "Escape") ob.closeWelcome();
      else if (e.key === "Tab" && box.current) {
        const f = [...box.current.querySelectorAll<HTMLElement>("button")];
        const a = f[0], z = f[f.length - 1];
        if (e.shiftKey && document.activeElement === a) { e.preventDefault(); z.focus(); }
        else if (!e.shiftKey && document.activeElement === z) { e.preventDefault(); a.focus(); }
      }
    };
    window.addEventListener("keydown", k); return () => window.removeEventListener("keydown", k);
  }, [ob]);
  const pick = (k: string) => { setKind(k); ob.update({ firstKind: k }); };
  return createPortal(
    <div className="welcome-backdrop" role="dialog" aria-modal="true" aria-labelledby="welcome-h">
      <div className="welcome" ref={box}>
        <div className="welcome-art" aria-hidden><TransformArt /></div>
        <div className="welcome-text">
          <p className="folio-eyebrow">Welcome</p>
          <h2 id="welcome-h">Your report, as a real web page</h2>
          <p className="welcome-sub">PDFs are hard to read on a phone and hard for Google to index. We turn yours into fast, crawlable HTML, and we check every number against the PDF first.</p>
          <ul className="welcome-promises">
            <li className="tone-verify"><span className="wp-tick" aria-hidden><Tick size={11} /></span><b>Every figure verified</b><span className="wp-s">Traced back to the page it came from</span></li>
            <li className="tone-design"><span className="wp-tick" aria-hidden><Tick size={11} /></span><b>Your brand</b><span className="wp-s">Colours and fonts taken from your PDF</span></li>
            <li className="tone-publish"><span className="wp-tick" aria-hidden><Tick size={11} /></span><b>Found by search</b><span className="wp-s">Real text, headings and structured data</span></li>
          </ul>
          <fieldset className="welcome-kind">
            <legend>What are you publishing first?</legend>
            <div>{KINDS.map(([k, l]) => <button type="button" key={k} className={`kind ${kind === k ? "on" : ""}`} aria-pressed={kind === k} onClick={() => pick(k)}>{l}</button>)}</div>
          </fieldset>
          <div className="welcome-actions">
            <button ref={first} type="button" className="primary lg" onClick={() => ob.startTour("dashboard")}>Show me around · 1 min</button>
            <button type="button" className="link" onClick={ob.closeWelcome}>I'll explore on my own</button>
          </div>
        </div>
      </div>
    </div>,
    document.body,
  );
}
