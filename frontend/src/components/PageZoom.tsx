import { useEffect, useRef, type ReactNode } from "react";

/** A PDF page, large, in a pop-up over the review: the spot outlined in red and scrolled into
 * view. Closes with Esc, the ✕, or a click outside the page. */
export default function PageZoom({ src, pageWidth, pageHeight, bbox, title, children, onClose }: {
  src: string;
  pageWidth: number;
  pageHeight: number;
  bbox?: number[] | null;
  title: string;
  children?: ReactNode;
  onClose: () => void;
}) {
  const mark = useRef<HTMLSpanElement>(null);
  const closeBtn = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const was = document.activeElement as HTMLElement | null;
    closeBtn.current?.focus();
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", key);
    return () => { window.removeEventListener("keydown", key); was?.focus?.(); };
  }, [onClose]);
  const pct = (v: number, of: number) => `${(v / of) * 100}%`;
  const box = bbox && bbox.length === 4 ? bbox : null;
  return (
    <div className="modal-backdrop zoom-backdrop" onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="modal zoom" role="dialog" aria-modal="true" aria-label={title}>
        <div className="modal-head">
          <div><strong>{title}</strong>{children && <div className="zoom-say">{children}</div>}</div>
          <button type="button" ref={closeBtn} className="link zoom-x" onClick={onClose} aria-label="Close">✕</button>
        </div>
        <div className="modal-body">
          <div className="zoom-page" style={{ aspectRatio: `${pageWidth} / ${pageHeight}` }}>
            <img src={src} alt={title} onLoad={() => mark.current?.scrollIntoView({ block: "center" })} />
            {box && <span ref={mark} className="zoom-hl" style={{
              left: pct(box[0] - 3, pageWidth), top: pct(box[1] - 3, pageHeight),
              width: pct(box[2] - box[0] + 6, pageWidth), height: pct(box[3] - box[1] + 6, pageHeight) }} />}
          </div>
        </div>
      </div>
    </div>
  );
}
