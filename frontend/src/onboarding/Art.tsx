/* Small animated pictures for the welcome popup and the tour. Pure HTML + CSS (onboarding.css), so
 * they cost nothing to load; with reduced motion they hold still. Colours come from the theme. */
import { Tick } from "../components/ui";

/** A PDF page whose rows lift off and settle into a web page, each figure ticked. */
export function TransformArt() {
  return (
    <div className="ob-art-transform">
      <div className="at-pdf">
        <span className="at-tag">PDF</span>
        <i className="l w80" /><i className="l w60" />
        <div className="at-table">{[0, 1, 2, 3].map((r) => <span key={r}><b /><b /><b /></span>)}</div>
        <i className="l w70" /><i className="l w40" />
      </div>
      <div className="at-beam"><span /><span /><span /></div>
      <div className="at-web">
        <div className="at-bar"><span /><span /><span /><em>yourco.com/results</em></div>
        <div className="at-hero"><i className="l w60 dark" /><i className="l w40" /></div>
        <div className="at-rows">
          {["1,234.6", "12.4%", "₹ 98.3"].map((f, r) => (
            <div key={f} className={`at-row r${r}`}><i className="l w50" /><span className="at-fig">{f}</span><span className="at-tick"><Tick size={9} /></span></div>
          ))}
        </div>
        <div className="at-crawler"><span className="at-lens" /></div>
      </div>
    </div>
  );
}

export function DropArt() {
  return (
    <div className="ob-art-drop">
      <div className="ad-zone"><span className="ad-arrow">↑</span></div>
      <div className="ad-file"><span>PDF</span><i /><i /><i /></div>
    </div>
  );
}

export function ConfirmArt() {
  const rows: [string, string][] = [["Company", "Sunrise Foods Ltd"], ["Year", "FY2026"], ["Period", "Q2"], ["Type", "Quarterly results"]];
  return (
    <div className="ob-art-confirm">
      {rows.map(([k, v], n) => (
        <div key={k} className={`ac-row d${n}`}><span className="ac-k">{k}</span><span className="ac-v">{v}</span><span className="ac-det">detected</span></div>
      ))}
    </div>
  );
}

export function VerifyArt() {
  const figs = ["1,234.56", "1,180.40", "1,098.30", "12.4%", "538", "9.8%"];
  return (
    <div className="ob-art-verify">
      <div className="av-grid">
        {figs.map((f, n) => <span key={f} className={`av-f d${n} ${n === 3 ? "flag" : ""}`}>{f}<span className="av-t">{n === 3 ? "!" : <Tick size={8} />}</span></span>)}
      </div>
      <div className="av-scan" />
      <div className="av-meter"><span /></div>
    </div>
  );
}

export function DesignArt() {
  return (
    <div className="ob-art-design">
      <div className="ads-swatches">{[0, 1, 2, 3].map((n) => <span key={n} className={`d${n}`} />)}</div>
      <div className="ads-page"><div className="ads-hero" /><i className="l w70" /><i className="l w50" /><div className="ads-cards"><span /><span /></div></div>
    </div>
  );
}

export function PublishArt() {
  return (
    <div className="ob-art-publish">
      <div className="ap-browser"><div className="ap-bar"><span /><span /><span /><em>ir.yourco.com</em></div><div className="ap-body"><i className="l w60 dark" /><i className="l w80" /><i className="l w50" /></div></div>
      <div className="ap-live"><span className="ap-dot" />Live</div>
      <div className="ap-search"><span className="ap-g">Search</span><i className="l w70" /><i className="l w40" /></div>
    </div>
  );
}

export function StepperArt() {
  return <div className="ob-art-stepper">{["verify", "design", "review", "publish"].map((t, n) => <span key={t} className={`as-s tone-${t} d${n}`}>{n + 1}</span>)}</div>;
}

/** Bits of paper that burst out once when everything is done. */
export function Confetti() {
  return (
    <div className="confetti" aria-hidden>
      {Array.from({ length: 28 }, (_, n) => (
        <span key={n} style={{ ["--x" as string]: `${(n * 37) % 100 - 50}`, ["--r" as string]: `${(n * 53) % 360}deg`, ["--d" as string]: `${(n % 7) * 40}ms` }} />
      ))}
    </div>
  );
}
