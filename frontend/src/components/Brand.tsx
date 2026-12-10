/* The PublishPDF logo, drawn in the Intelidex family style it shares with FeedGraph.
 *
 * Mark: the family's ten-bar cipher (FeedGraph's "feed" uses the same bars and the same
 * thickness rhythm: ink, ink, azure, ink, ink, thick pink, ink, ink, azure, ink). PublishPDF's
 * bars are lines of a page: the top three are cut short at the right, the page's folded corner.
 * Wordmark: "publish·pdf", lowercase with the pink square dot, like "feed·graph".
 * Styles live in theme-intelidex.css (.pp-mark, .pp-logo). */

const BARS: { w?: number; tone?: "az" | "pk" }[] = [
  { w: 60 }, { w: 76 }, { w: 90, tone: "az" }, {}, {}, { tone: "pk" }, {}, {}, { tone: "az" }, {},
];

export function Mark({ size = 26, className = "" }: { size?: number; className?: string }) {
  return (
    <span className={`pp-mark ${className}`} style={{ fontSize: size }} aria-hidden>
      {BARS.map((b, i) => <i key={i} className={b.tone} style={b.w ? { width: `${b.w}%` } : undefined} />)}
    </span>
  );
}

/** Mark and wordmark side by side. `size` is the wordmark's font size in pixels. */
export function Logo({ size = 18, className = "" }: { size?: number; className?: string }) {
  return (
    <span className={`pp-logo ${className}`} style={{ fontSize: size }}>
      <Mark size={Math.round(size * 1.3)} />
      <span className="pp-wm">publish<i className="pp-wm-dot" aria-hidden />pdf</span>
    </span>
  );
}

/** "A product of Intelidex", the line both products carry. */
export function IntelidexByline({ className = "" }: { className?: string }) {
  return (
    <span className={`pp-byline ${className}`}><span className="pp-byline-k">A product of</span> <b>Intelidex</b></span>
  );
}
