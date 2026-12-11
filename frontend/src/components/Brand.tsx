/* The PublishPDF logo, drawn in the Intelidex family style it shares with FeedGraph.
 *
 * Mark: the "highlighted page", a page outline with a folded corner holding three lines of
 * text, the middle one highlighted in pink and the last in azure. The outline and first line
 * take the text colour (currentColor), so the mark follows light and dark themes. Same drawing
 * as brand/publishpdf-mark-*.svg.
 * Wordmark: "publish·pdf", lowercase with the pink square dot, like "feed·graph".
 * Styles live in theme-intelidex.css (.pp-mark, .pp-logo). */

export function Mark({ size = 26, className = "" }: { size?: number; className?: string }) {
  return (
    <svg className={`pp-mark ${className}`} style={{ fontSize: size }} viewBox="3 3.75 42 42" aria-hidden focusable="false">
      <path d="M12 5.5H29L38.5 15V41A2.5 2.5 0 0 1 36 43.5H12A2.5 2.5 0 0 1 9.5 41V8A2.5 2.5 0 0 1 12 5.5Z" fill="none" stroke="currentColor" strokeWidth="3" strokeLinejoin="round" />
      <path d="M29 5.5V13A2 2 0 0 0 31 15H38.5" fill="none" stroke="currentColor" strokeWidth="3" strokeLinejoin="round" />
      <rect x="15" y="19" width="10" height="3" rx="1.5" fill="currentColor" />
      <rect className="pk" x="15" y="25.5" width="18.5" height="5.5" rx="2" />
      <rect className="az" x="15" y="34.5" width="14" height="3" rx="1.5" />
    </svg>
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
