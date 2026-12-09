import { useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import { post } from "../api";
import { themeKey } from "../themeKey";
import { IconBuilding, IconClose, IconDesign, IconDocument, IconGlobe } from "./Icons";
import { Button, Spinner } from "./Spinner";

export interface ThemeT {
  colors: Record<string, string>;
  typography: { heading_font: string; body_font: string; base_size: number };
  spacing: string;
  header: { style: string; show_company_name: boolean };
  logo: { key: string; alt: string } | null;
  footer: Record<string, unknown>;
}
/** What the picker would apply right now; `dirty` when it differs from `current`. */
export interface DesignDraft { theme: ThemeT; mode: string; dirty: boolean }
/** `from`: the choice it was made for (its result line shows only under that choice). */
interface Proposal { theme: ThemeT; logo_url?: string | null; fonts_seen?: string[]; source: string; same?: boolean; from?: Source }
export type Source = "pdf" | "website" | "palette" | "workspace";
/** A workspace report whose PDF "Match a report's PDF" can read (Brand & design), newest first. */
export interface PdfReport { id: string; versionId: string; label: string }

// In a report, "Match this report's PDF" comes first: its colours and fonts are read from the
// PDF that was uploaded, and a new report starts in them. Until another look is taken, the saved
// design is what's shown. The workspace's own design (Brand & design) is one of the choices.
// [key, full name, what it does, icon, short name for the row of choices]
const SOURCES: [Source, string, string, ReactNode, string][] = [
  ["pdf", "Match this report's PDF", "Colours and fonts from the PDF you uploaded.", <IconDocument size={18} />, "This report's PDF"],
  ["website", "Match a website", "Paste a link and we take its colours, fonts and logo.", <IconGlobe size={18} />, "A website"],
  ["palette", "Use a colour palette", "Enter brand colours; we build a theme around them.", <IconDesign size={18} />, "Colour palette"],
  ["workspace", "Use your Brand & design", "The colours and fonts saved on the Brand & design page.", <IconBuilding size={18} />, "Brand & design"],
];
// On Brand & design the PDF is one of the workspace's reports (the newest unless another is picked).
const WORKSPACE_PDF: [Source, string, string, ReactNode, string] =
  ["pdf", "Match a report's PDF", "Colours and fonts from the PDF of one of your reports.", <IconDocument size={18} />, "A report's PDF"];
const COLOUR_NAME = { primary: "Primary", secondary: "Accent", text: "Text", background: "Background" } as const;
const FONTS = ["system", "serif", "Inter", "Roboto", "Open Sans", "Lato", "Montserrat", "Source Sans 3", "Noto Sans", "Nunito Sans", "Libre Franklin",
  "Mulish", "Raleway", "Merriweather", "Playfair Display", "Poppins", "IBM Plex Sans", "Work Sans", "DM Sans", "Manrope", "Lora", "PT Serif"];

export default function DesignPicker({ tenantId, reportId, versionId, pdfReports = [], keepOwnDesign = false, current, workspaceTheme, onApply, applyLabel = "Use this design", busy, hideApply = false, onDraftChange }: {
  tenantId: string;
  reportId?: string;
  /** The report version whose own PDF "Match this report's PDF" reads (that source is offered only with it). */
  versionId?: string;
  /** Outside a report (Brand & design): the workspace's reports whose PDF can be read, newest first. */
  pdfReports?: PdfReport[];
  /** The report has a design of its own that wasn't read from its PDF: the picker opens showing
   *  it, and reads the PDF only when asked (so nothing changes unless something is picked). */
  keepOwnDesign?: boolean;
  current: ThemeT;
  /** In a report: the workspace's saved design, offered as "Use your Brand & design". */
  workspaceTheme?: ThemeT;
  onApply: (theme: ThemeT, opts: { mode: string }) => void;
  applyLabel?: string;
  busy?: boolean;
  /** Leave the apply button out: the caller applies `onDraftChange`'s draft itself (the report wizard's footer). */
  hideApply?: boolean;
  onDraftChange?: (draft: DesignDraft) => void;
}) {
  // An unsaved design survives leaving the step (or the page) and coming back: it's kept for
  // this browser tab until it's applied — or until the saved design it started from changes.
  const draftKey = `ppdf-design-draft:${tenantId}:${reportId ?? "workspace"}`;
  const baseline = themeKey(current);
  // The choices on offer: this report's PDF in a report (with its version); on Brand & design,
  // the PDF of one of the workspace's reports, when it has any.
  // (Brand & design itself has no "Use your Brand & design": it is that design.)
  const sources = reportId ? SOURCES : SOURCES.filter(([k]) => k !== "workspace").map((x) => (x[0] === "pdf" ? WORKSPACE_PDF : x));
  const offered = sources.filter(([k]) => (k !== "pdf" || (reportId ? !!versionId : pdfReports.length > 0)) && (k !== "workspace" || !!workspaceTheme));
  // A draft is resumed only under a choice still offered (one kept before a choice was removed starts afresh).
  const restored = useMemo(() => {
    const d = readDraft(draftKey, baseline);
    return d && offered.some(([k]) => k === d.source) ? d : null;
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  // The page starts on the first choice; this report's PDF, when offered, gets the "Default" badge.
  const startSource: Source = offered[0][0];
  const [source, setSource] = useState<Source>(restored?.source ?? startSource);
  const [url, setUrl] = useState(restored?.url ?? "");
  const [palette, setPalette] = useState<string[]>(restored?.palette ?? ["#1F4FD1", "#0F766E", "#FFFFFF", "#111827"]);
  // Palette colours edited since the last "Build theme" (they change nothing until it's clicked).
  const [paletteChanged, setPaletteChanged] = useState(false);
  const editPalette = (fn: (p: string[]) => string[]) => { setPalette(fn); setPaletteChanged(true); };
  const [proposal, setProposal] = useState<Proposal | null>(restored?.proposal ?? null);
  const [theme, setTheme] = useState<ThemeT>(restored?.theme ?? current);
  // Brand & design: which report's PDF is read (the newest by default).
  const [pdfPick, setPdfPick] = useState(() => pdfReports.find((r) => r.id === restored?.pdfReport)?.id ?? pdfReports[0]?.id ?? "");
  const pdfFrom = reportId ? (versionId ? { reportId, versionId } : null)
    : (() => { const r = pdfReports.find((x) => x.id === pdfPick) ?? pdfReports[0]; return r ? { reportId: r.id, versionId: r.versionId } : null; })();
  const [err, setErr] = useState<string | null>(null);
  // Which source is being read right now (only that source's button shows as busy).
  const [loading, setLoadingFor] = useState<Source | null>(null);
  // Only the latest request may change the design: a slower earlier one (this report's PDF read
  // when the page opened, a website still loading) must not overwrite a newer choice.
  const asked = useRef(0);
  const sourceNow = useRef(source);
  sourceNow.current = source;

  // The saved design changed underneath (just applied, or saved in another tab): follow it,
  // unless there are unsaved edits here — those are never thrown away by a refresh.
  const prevBaseline = useRef(baseline);
  useEffect(() => {
    if (prevBaseline.current === baseline) return;
    const untouched = themeKey(theme) === prevBaseline.current;
    prevBaseline.current = baseline;
    if (untouched) setTheme(current);
  }, [baseline]); // eslint-disable-line react-hooks/exhaustive-deps
  const pick = (k: Source) => {
    // The PDF a report opened on without reading is read when its choice is clicked.
    if (k === source) { if (holdPdf.current) { holdPdf.current = false; propose(); } return; }
    // Leaving a source drops what it was still reading (its button no longer spins elsewhere).
    asked.current += 1;
    setLoadingFor(null);
    if (source === "pdf" && loading === "pdf") pdfAsked.current = null;
    holdPdf.current = false;
    setSource(k);
    setErr(null);
  };
  // The PDF needs no input: its design is read as soon as the source is chosen (once per version).
  const pdfAsked = useRef<string | null>(restored?.source === "pdf" && restored.proposal ? pdfFrom?.versionId ?? null : null);
  // A report with a design of its own opens on its PDF without reading it ("Read the PDF again" does).
  // So does Brand & design: the saved workspace design shows until a report's PDF is asked for.
  const holdPdf = useRef((keepOwnDesign || !reportId) && !restored);
  const pdfVersion = pdfFrom?.versionId;
  useEffect(() => {
    if (source !== "pdf" || !pdfVersion || pdfAsked.current === pdfVersion || holdPdf.current) return;
    pdfAsked.current = pdfVersion;
    propose();
  }, [source, pdfVersion]); // eslint-disable-line react-hooks/exhaustive-deps
  const mode = source === "website" ? "match_website" : source === "palette" ? "custom" : "reference";
  const dirty = themeKey(theme) !== baseline;
  useEffect(() => {
    onDraftChange?.({ theme, mode, dirty });
  }, [theme, mode, dirty]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    writeDraft(draftKey, dirty ? { baseline, source, url, palette, proposal, theme, pdfReport: pdfPick } : null);
  }, [draftKey, baseline, dirty, source, url, palette, proposal, theme, pdfPick]);

  async function propose() {
    const n = ++asked.current;
    const from = source;
    const still = () => n === asked.current && sourceNow.current === from;
    setErr(null);
    setLoadingFor(from);
    try {
      let p: Proposal;
      if (source === "pdf") {
        if (!pdfFrom) return;
        p = await post<Proposal>(`/api/tenants/${tenantId}/reports/${pdfFrom.reportId}/versions/${pdfFrom.versionId}/design/from-pdf`, {});
      }
      else if (source === "workspace") {
        if (!workspaceTheme) return;
        p = { theme: workspaceTheme, source: "Brand & design" };
      }
      else if (source === "website") p = await post<Proposal>(`/api/tenants/${tenantId}/theme/analyze-website`, { url });
      else p = await post<Proposal>(`/api/tenants/${tenantId}/theme/from-palette`, { colors: palette });
      if (!still()) return;
      // A proposal brings colours and fonts; the logo, header, spacing and footer choices (e.g.
      // "Powered by PublishPDF") stay as they were set here, as a new report's PDF design keeps
      // them too. Brand & design brings all of its design.
      const next = (t: ThemeT): ThemeT => from === "workspace" ? { ...p.theme, logo: current.logo }
        : ({ ...p.theme, logo: current.logo, header: t.header ?? p.theme.header, footer: t.footer ?? p.theme.footer, spacing: t.spacing ?? p.theme.spacing });
      setProposal({ ...p, same: themeKey(next(theme)) === themeKey(theme), from });
      if (from === "palette") setPaletteChanged(false);
      setTheme(next);
    } catch (e) {
      if (still()) setErr((e as Error).message);
    } finally {
      if (n === asked.current) setLoadingFor(null);
    }
  }
  const set = (fn: (t: ThemeT) => void) => setTheme((t) => { const c = structuredClone(t); fn(c); return c; });

  const chosen = sources.find(([k]) => k === source);
  const result = proposal && (!proposal.from || proposal.from === source) ? proposal : null;
  const paletteBuilt = result?.from === "palette" && !paletteChanged;
  return (
    <div className="design-flow">
      <div className="design-steps">
        <section className="design-part" aria-labelledby="design-part-1">
          <h3 className="design-part-head" id="design-part-1"><span className="design-part-n" aria-hidden>1</span>Choose where the look comes from</h3>
          <div className="source-options" role="radiogroup" aria-labelledby="design-part-1">
            {offered.map(([k, title, , icon, short]) => (
              <button key={k} type="button" role="radio" aria-checked={source === k} aria-label={title}
                className={`source-card source-option ${source === k ? "active" : ""}`} onClick={() => pick(k)}>
                <span className="source-icon" aria-hidden>{icon}</span>
                <span className="source-name">{short}</span>
                {k === "pdf" && reportId && <span className="badge info">Default</span>}
              </button>
            ))}
          </div>

          <div className="card source-panel">
            {chosen && <p className="source-panel-title"><strong>{chosen[1]}</strong><span className="muted small">{chosen[2]}</span></p>}
            {source === "pdf" && (
              <div className="inline-form">
                {!reportId && pdfReports.length > 1 && (
                  <select aria-label="Report" value={pdfPick} onChange={(e) => { holdPdf.current = false; setPdfPick(e.target.value); }}>
                    {pdfReports.map((r) => <option key={r.id} value={r.id}>{r.label}</option>)}
                  </select>
                )}
                <Button className="secondary" type="button" busy={loading === "pdf"} busyLabel="Reading your PDF" onClick={() => { holdPdf.current = false; propose(); }}>
                  {!reportId && !result ? "Read the PDF" : "Read the PDF again"}</Button>
              </div>
            )}
            {source === "website" && (
              <form className="inline-form" onSubmit={(e) => { e.preventDefault(); propose(); }}>
                <input required placeholder="https://www.yourcompany.com" value={url} onChange={(e) => setUrl(e.target.value)} aria-label="Website address" />
                <Button className="secondary" type="submit" busy={loading === "website"} busyLabel="Reading the website">Get design</Button>
              </form>
            )}
            {source === "workspace" && (
              <div className="inline-form">
                <Button className="secondary" type="button" onClick={() => propose()}>Use Brand &amp; design</Button>
              </div>
            )}
            {source === "palette" && (
              <form onSubmit={(e) => { e.preventDefault(); propose(); }}>
                <p className="small muted" style={{ marginTop: 0 }}>Put your main brand colour first. Add a light background and a dark text colour if you have them.</p>
                <div className="palette-row">
                  {palette.map((c, i) => (
                    <span key={i} className="palette-swatch">
                      <input type="color" value={/^#[0-9a-f]{6}$/i.test(c) ? c : "#000000"} onChange={(e) => editPalette((p) => p.map((x, j) => (j === i ? e.target.value.toUpperCase() : x)))} aria-label={`Colour ${i + 1}`} />
                      <input className="hex" value={c} onChange={(e) => editPalette((p) => p.map((x, j) => (j === i ? e.target.value : x)))} aria-label={`Colour ${i + 1} hex`} />
                      {palette.length > 1 && <button type="button" className="link small" onClick={() => editPalette((p) => p.filter((_, j) => j !== i))} aria-label="Remove colour"><IconClose size={14} /></button>}
                    </span>
                  ))}
                  {palette.length < 8 && <button type="button" className="secondary" onClick={() => editPalette((p) => [...p, "#888888"])}>+ Add</button>}
                </div>
                <div className="source-action">
                  <Button className="secondary" busy={loading === "palette"} busyLabel="Building the theme">Build theme</Button>
                  {!paletteBuilt && loading !== "palette" && <span className="hint">Click Build theme to use these colours.</span>}
                </div>
              </form>
            )}
            {err && <p className="error" role="alert" style={{ margin: "8px 0 0" }}>{err}</p>}
            {result && <p className="small ok-text" role="status" style={{ margin: "8px 0 0" }}>Design taken from {result.source}{result.fonts_seen?.length ? ` · fonts seen: ${result.fonts_seen.slice(0, 3).join(", ")}` : ""}.{result.same ? " It has the same colours and fonts as the design shown now." : " It's in the preview."}</p>}
          </div>
        </section>

        <details className="card design-part fine-tune">
          <summary className="design-part-head"><span className="design-part-n" aria-hidden>2</span>Adjust colours and fonts <span className="muted small">(optional)</span></summary>
          <div className="swatches">
            {(["primary", "secondary", "text", "background"] as const).map((k) => (
              <label key={k} className="palette-swatch">
                <input type="color" value={theme.colors[k]} onChange={(e) => set((t) => { t.colors[k] = e.target.value.toUpperCase(); })} aria-label={k} />
                <span className="small">{COLOUR_NAME[k]}</span>
              </label>
            ))}
          </div>
          <div className="form-grid">
            <label className="field"><span className="label">Heading font</span>
              <select value={theme.typography.heading_font} onChange={(e) => set((t) => { t.typography.heading_font = e.target.value; })}>{FONTS.map((f) => <option key={f}>{f}</option>)}</select></label>
            <label className="field"><span className="label">Body font</span>
              <select value={theme.typography.body_font} onChange={(e) => set((t) => { t.typography.body_font = e.target.value; })}>{FONTS.map((f) => <option key={f}>{f}</option>)}</select></label>
            <label className="field"><span className="label">Header</span>
              <select value={theme.header.style} onChange={(e) => set((t) => { t.header.style = e.target.value; })}><option value="light">Light</option><option value="solid">Brand colour</option><option value="minimal">Minimal</option></select></label>
            <label className="field"><span className="label">Spacing</span>
              <select value={theme.spacing} onChange={(e) => set((t) => { t.spacing = e.target.value; })}><option value="compact">Compact</option><option value="normal">Normal</option><option value="relaxed">Relaxed</option></select></label>
          </div>
          <label className="check"><input type="checkbox" checked={!!theme.footer?.show_powered_by} onChange={(e) => set((t) => { t.footer = { ...t.footer, show_powered_by: e.target.checked }; })} /> Show “Powered by PublishPDF” in the page footer</label>
          <p className="hint" style={{ marginBottom: 0 }}>Text contrast is always kept readable: where your colours are too light or dark for text on the page, the text uses a readable shade of them automatically. Your colours stay as the accents.</p>
        </details>

        {(reportId || !hideApply) && (
          <div className="design-save">
            {hideApply && dirty && (
              <p className="callout info small" role="status" style={{ margin: 0 }}>
                Not applied yet. Use <strong>Apply design &amp; review</strong> at the bottom to use it. It's kept here if you step away.
              </p>
            )}
            {!hideApply && (
              <Button className="primary lg" busy={busy} busyLabel="Applying the design" onClick={() => onApply(theme, { mode })}>
                {applyLabel}
              </Button>
            )}
          </div>
        )}
      </div>
      <section className="design-part design-preview" aria-labelledby="design-part-3">
        <h3 className="design-part-head" id="design-part-3"><span className="design-part-n" aria-hidden>3</span>Check the preview</h3>
        <LivePreview tenantId={tenantId} reportId={reportId} theme={theme} />
      </section>
    </div>
  );
}

function LivePreview({ tenantId, reportId, theme }: { tenantId: string; reportId?: string; theme: ThemeT }) {
  const [html, setHtml] = useState("");
  const [pending, setPending] = useState(true);
  const [failed, setFailed] = useState<string | null>(null);
  const timer = useRef<number>();
  const seq = useRef(0);   // only the latest request may update the preview
  // The footer (the "Powered by" credit) is at the very bottom of the preview: when a footer
  // setting changes, the updated preview opens at the footer, so the change is in view.
  const frame = useRef<HTMLIFrameElement>(null);
  const footerKey = themeKey(theme.footer ?? {});
  const lastFooter = useRef(footerKey);
  const showFooter = useRef(false);
  if (footerKey !== lastFooter.current) { lastFooter.current = footerKey; showFooter.current = true; }
  // Which of the report's web pages the preview shows ("" = the first). The frame runs no scripts:
  // a click on one of the report's own links (data-preview-page, e.g. a Contents entry) is read
  // here, and that page is drawn in this design.
  const [page, setPage] = useState("");
  const pageNow = useRef(page);
  pageNow.current = page;
  const onFrameLoad = () => {
    frame.current?.contentDocument?.addEventListener("click", (e) => {
      const a = (e.target as Element | null)?.closest?.("a[data-preview-page]");
      if (!a) return;
      e.preventDefault();
      const next = a.getAttribute("data-preview-page") ?? "";
      if (next !== pageNow.current) setPage(next);
    });
    if (!showFooter.current) return;
    showFooter.current = false;
    // The footer ends the page: jump the preview (not the page around it) to its bottom. Instant,
    // since the page scrolls smoothly and would otherwise run through the whole report first.
    const win = frame.current?.contentWindow, doc = frame.current?.contentDocument;
    if (win && doc) win.scrollTo({ top: doc.documentElement.scrollHeight, behavior: "instant" });
  };
  useEffect(() => {
    window.clearTimeout(timer.current);
    setPending(true);
    timer.current = window.setTimeout(async () => {
      const n = ++seq.current;
      try {
        const res = await fetch(`/api/tenants/${tenantId}/theme/preview`, {
          method: "POST", headers: { "Content-Type": "application/json", "X-PPDF-CSRF": "1" },
          body: JSON.stringify({ theme, report_id: reportId, page }),
        });
        if (n !== seq.current) return;
        if (res.ok) {
          // The preview's base is about:srcdoc (so its links can't load the dashboard inside
          // the frame); its images and fonts need this site's address spelled out.
          setHtml((await res.text()).split("__PPDF_APP_ORIGIN__").join(window.location.origin));
          setFailed(null);
        } else {
          const body = await res.json().catch(() => ({} as { detail?: unknown }));
          setFailed(typeof body.detail === "string" ? body.detail : "The preview couldn't be drawn. Your design is unaffected, so try again.");
        }
      } catch {
        if (n === seq.current) setFailed("The preview couldn't be loaded. Check your connection and try again.");
      } finally {
        if (n === seq.current) setPending(false);
      }
    }, 300);
    return () => window.clearTimeout(timer.current);
  }, [tenantId, reportId, theme, page]);
  return (
    <div className="card live-preview">
      <div className="toolbar live-preview-bar"><span className="muted small">Your report in this design. Nothing is saved until you apply it.</span>{pending && <Spinner label="Updating the preview" />}</div>
      {failed && <p className="error small" role="alert">{failed}</p>}
      <iframe ref={frame} title="Design preview" srcDoc={html} sandbox="allow-same-origin allow-popups allow-popups-to-escape-sandbox" onLoad={onFrameLoad} />
    </div>
  );
}

interface StoredDraft { baseline: string; source: Source; url: string; palette: string[]; proposal: Proposal | null; theme: ThemeT; pdfReport?: string }

function readDraft(key: string, baseline: string): StoredDraft | null {
  try {
    const raw = window.sessionStorage.getItem(key);
    if (!raw) return null;
    const d = JSON.parse(raw) as StoredDraft;
    // Only resume a draft made from the design that's saved now.
    return d && d.baseline === baseline && d.theme?.colors && d.theme?.typography && d.theme?.header ? d : null;
  } catch {
    return null;
  }
}

function writeDraft(key: string, d: StoredDraft | null) {
  try {
    if (d) window.sessionStorage.setItem(key, JSON.stringify(d));
    else window.sessionStorage.removeItem(key);
  } catch { /* storage full or blocked: the draft just isn't kept */ }
}
