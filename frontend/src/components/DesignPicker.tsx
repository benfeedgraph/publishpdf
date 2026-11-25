import { useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import { post, upload } from "../api";
import { IconCheckCircle, IconClose, IconDesign, IconDocument, IconGlobe } from "./Icons";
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
export interface DesignDraft { theme: ThemeT; makeDefault: boolean; mode: string; dirty: boolean }
interface Proposal { theme: ThemeT; logo_url?: string | null; fonts_seen?: string[]; source: string; same?: boolean }
export type Source = "pdf" | "website" | "palette" | "file" | "current";

// In a report, "Match this report's PDF" comes first: its colours and fonts are read from the
// PDF that was uploaded. "Keep the current design" reuses the saved look; the others change it.
const SOURCES: [Source, string, string, ReactNode][] = [
  ["pdf", "Match this report's PDF", "Colours and fonts from the PDF you uploaded.", <IconDocument size={20} />],
  ["current", "Keep the current design", "Your workspace's saved colours, fonts and logo.", <IconCheckCircle size={20} />],
  ["website", "Match a website", "Paste a link — we take its colours, fonts and logo.", <IconGlobe size={20} />],
  ["palette", "Use a colour palette", "Enter brand colours; we build a theme around them.", <IconDesign size={20} />],
  ["file", "From a PDF or images", "Upload a brand PDF or screenshots you like.", <IconDocument size={20} />],
];
const FONTS = ["system", "serif", "Inter", "Roboto", "Open Sans", "Lato", "Montserrat", "Source Sans 3", "Noto Sans", "Nunito Sans", "Libre Franklin",
  "Mulish", "Raleway", "Merriweather", "Playfair Display", "Poppins", "IBM Plex Sans", "Work Sans", "DM Sans", "Manrope", "Lora", "PT Serif"];

export default function DesignPicker({ tenantId, reportId, versionId, initialSource, current, onApply, applyLabel = "Use this design", busy, hideApply = false, onDraftChange }: {
  tenantId: string;
  reportId?: string;
  /** The report version whose own PDF "Match this report's PDF" reads (that source is offered only with it). */
  versionId?: string;
  /** The source picked when the picker opens (no unsaved draft to resume). */
  initialSource?: Source;
  current: ThemeT;
  onApply: (theme: ThemeT, opts: { makeDefault: boolean; mode: string }) => void;
  applyLabel?: string;
  busy?: boolean;
  /** Leave the apply button out: the caller applies `onDraftChange`'s draft itself (the report wizard's footer). */
  hideApply?: boolean;
  onDraftChange?: (draft: DesignDraft) => void;
}) {
  // An unsaved design survives leaving the step (or the page) and coming back: it's kept for
  // this browser tab until it's applied — or until the saved design it started from changes.
  const draftKey = `ppdf-design-draft:${tenantId}:${reportId ?? "workspace"}`;
  const baseline = JSON.stringify(current);
  const restored = useMemo(() => readDraft(draftKey, baseline), []); // eslint-disable-line react-hooks/exhaustive-deps
  // The choice the page starts on gets the "Default" badge: this report's PDF when it is offered first.
  const startSource: Source = initialSource === "pdf" && reportId && versionId ? "pdf" : "current";
  const [source, setSource] = useState<Source>(restored?.source ?? (initialSource === "pdf" && !(reportId && versionId) ? "current" : initialSource ?? "current"));
  const [url, setUrl] = useState(restored?.url ?? "");
  const [palette, setPalette] = useState<string[]>(restored?.palette ?? ["#1F4FD1", "#0F766E", "#FFFFFF", "#111827"]);
  const [files, setFiles] = useState<FileList | null>(null);
  const [proposal, setProposal] = useState<Proposal | null>(restored?.proposal ?? null);
  const [theme, setTheme] = useState<ThemeT>(restored?.theme ?? current);
  const [makeDefault, setMakeDefault] = useState(restored?.makeDefault ?? !reportId);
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
    const untouched = JSON.stringify(theme) === prevBaseline.current;
    prevBaseline.current = baseline;
    if (untouched) setTheme(current);
  }, [baseline]); // eslint-disable-line react-hooks/exhaustive-deps
  const pick = (k: Source) => {
    if (k === source) return;
    // Leaving a source drops what it was still reading (its button no longer spins elsewhere).
    asked.current += 1;
    setLoadingFor(null);
    if (source === "pdf" && loading === "pdf") pdfAsked.current = null;
    setSource(k);
    setErr(null);
    if (k !== "file") setFiles(null);
    if (k === "current") { setTheme(current); setProposal(null); }
  };
  // The PDF needs no input: its design is read as soon as the source is chosen (once per version).
  const pdfAsked = useRef<string | null>(restored?.source === "pdf" && restored.proposal ? versionId ?? null : null);
  useEffect(() => {
    if (source !== "pdf" || !versionId || pdfAsked.current === versionId) return;
    pdfAsked.current = versionId;
    propose();
  }, [source, versionId]); // eslint-disable-line react-hooks/exhaustive-deps
  const mode = source === "website" ? "match_website" : source === "current" ? "custom" : source === "palette" ? "custom" : "reference";
  const themeChanged = JSON.stringify(theme) !== baseline;
  // Ticking "save for future reports" is itself a change to save, even with the same look.
  const dirty = themeChanged || (!!reportId && makeDefault);
  useEffect(() => {
    onDraftChange?.({ theme, makeDefault, mode, dirty });
  }, [theme, makeDefault, mode, dirty]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    writeDraft(draftKey, dirty ? { baseline, source, url, palette, proposal, theme, makeDefault } : null);
  }, [draftKey, baseline, dirty, source, url, palette, proposal, theme, makeDefault]);

  async function propose() {
    const n = ++asked.current;
    const from = source;
    const still = () => n === asked.current && sourceNow.current === from;
    setErr(null);
    setLoadingFor(from);
    try {
      let p: Proposal;
      if (source === "pdf") p = await post<Proposal>(`/api/tenants/${tenantId}/reports/${reportId}/versions/${versionId}/design/from-pdf`, {});
      else if (source === "website") p = await post<Proposal>(`/api/tenants/${tenantId}/theme/analyze-website`, { url });
      else if (source === "palette") p = await post<Proposal>(`/api/tenants/${tenantId}/theme/from-palette`, { colors: palette });
      else {
        const f = new FormData();
        Array.from(files ?? []).forEach((x) => f.append("images", x));
        p = await upload<Proposal>(`/api/tenants/${tenantId}/theme/analyze-references`, f);
      }
      if (!still()) return;
      // A proposal brings colours and fonts; the logo, header and footer choices (e.g.
      // "Powered by PublishPDF") stay as they were set here.
      const next = (t: ThemeT): ThemeT => ({ ...p.theme, logo: current.logo, header: t.header ?? p.theme.header, footer: t.footer ?? p.theme.footer });
      const names = from === "file" ? Array.from(files ?? []).map((x) => x.name).join(", ") : "";
      setProposal({ ...p, source: names || p.source, same: JSON.stringify(next(theme)) === JSON.stringify(theme) });
      setTheme(next);
    } catch (e) {
      if (still()) setErr((e as Error).message);
    } finally {
      if (n === asked.current) setLoadingFor(null);
    }
  }
  const set = (fn: (t: ThemeT) => void) => setTheme((t) => { const c = structuredClone(t); fn(c); return c; });

  return (
    <div className="theme-layout">
      <div className="stack">
        <div className="design-sources" role="radiogroup" aria-label="Where should the design come from?">
          {SOURCES.filter(([k]) => k !== "pdf" || (reportId && versionId)).map(([k, title, desc, icon]) => (
            <button key={k} type="button" role="radio" aria-checked={source === k}
              className={`source-card ${source === k ? "active" : ""} ${k === startSource ? "is-default" : ""}`} onClick={() => pick(k)}>
              <span className="source-top">
                <span className="source-icon" aria-hidden>{icon}</span>
                {k === startSource && <span className="badge info">Default</span>}
                <span className="source-radio" aria-hidden />
              </span>
              <strong>{title}</strong>
              <span className="muted small">{desc}</span>
              {k === "current" && (
                <span className="source-swatches" aria-hidden>
                  {(["primary", "secondary", "text", "background"] as const).map((c) => <i key={c} style={{ background: current.colors[c] }} />)}
                  <em>{current.typography.heading_font}</em>
                </span>
              )}
            </button>
          ))}
        </div>

        <div className="card flat">
          {source === "pdf" && (
            <div className="inline-form">
              <Button className="secondary" type="button" busy={loading === "pdf"} busyLabel="Reading your PDF" onClick={() => propose()}>Read the PDF again</Button>
            </div>
          )}
          {source === "website" && (
            <form className="inline-form" onSubmit={(e) => { e.preventDefault(); propose(); }}>
              <input required placeholder="https://www.yourcompany.com" value={url} onChange={(e) => setUrl(e.target.value)} aria-label="Website address" />
              <Button className="primary" type="submit" busy={loading === "website"} busyLabel="Reading the website">Get design</Button>
            </form>
          )}
          {source === "palette" && (
            <form onSubmit={(e) => { e.preventDefault(); propose(); }}>
              <p className="small muted">Put your main brand colour first. Add a light background and a dark text colour if you have them.</p>
              <div className="palette-row">
                {palette.map((c, i) => (
                  <span key={i} className="palette-swatch">
                    <input type="color" value={/^#[0-9a-f]{6}$/i.test(c) ? c : "#000000"} onChange={(e) => setPalette((p) => p.map((x, j) => (j === i ? e.target.value.toUpperCase() : x)))} aria-label={`Colour ${i + 1}`} />
                    <input className="hex" value={c} onChange={(e) => setPalette((p) => p.map((x, j) => (j === i ? e.target.value : x)))} aria-label={`Colour ${i + 1} hex`} />
                    {palette.length > 1 && <button type="button" className="link small" onClick={() => setPalette((p) => p.filter((_, j) => j !== i))} aria-label="Remove colour"><IconClose size={14} /></button>}
                  </span>
                ))}
                {palette.length < 8 && <button type="button" className="secondary" onClick={() => setPalette((p) => [...p, "#888888"])}>+ Add</button>}
              </div>
              <div style={{ marginTop: 12 }}><Button className="primary" busy={loading === "palette"} busyLabel="Building the theme">Build theme</Button></div>
            </form>
          )}
          {source === "file" && (
            <form onSubmit={(e) => { e.preventDefault(); propose(); }}>
              <label className="field"><span className="label">Brand PDF, or up to 5 images (PNG/JPEG)</span>
                <input type="file" multiple accept="application/pdf,image/png,image/jpeg" onChange={(e) => setFiles(e.target.files)} /></label>
              <Button className="primary" disabled={!files?.length} busy={loading === "file"} busyLabel="Analysing your files">Get design</Button>
            </form>
          )}
          {source === "current" && (
            <div className="current-summary">
              <div className="current-swatches">
                {(["primary", "secondary", "text", "background"] as const).map((c) => (
                  <span key={c}><i style={{ background: current.colors[c] }} /><span className="small">{{ primary: "Primary", secondary: "Accent", text: "Text", background: "Background" }[c]}</span><code>{current.colors[c]}</code></span>
                ))}
              </div>
              <p className="small muted" style={{ margin: "10px 0 0" }}>
                Headings in <strong>{current.typography.heading_font}</strong>, body in <strong>{current.typography.body_font}</strong> · {current.header.style} header{current.logo ? " · logo included" : ""}. It's shown in the live preview — adjust anything below, or pick another source above to change it.
              </p>
            </div>
          )}
          {err && <p className="error" role="alert" style={{ marginTop: 10 }}>{err}</p>}
          {proposal && <p className="small ok-text" role="status" style={{ marginTop: 10, marginBottom: 0 }}>Design taken from {proposal.source}{proposal.fonts_seen?.length ? ` · fonts seen: ${proposal.fonts_seen.slice(0, 3).join(", ")}` : ""}.{proposal.same ? " It has the same colours and fonts as the design shown now." : " It's in the preview."}</p>}
        </div>

        <div className="card flat">
          <h3 style={{ marginTop: 0 }}>Fine-tune</h3>
          <div className="swatches">
            {(["primary", "secondary", "text", "background"] as const).map((k) => (
              <label key={k} className="palette-swatch">
                <input type="color" value={theme.colors[k]} onChange={(e) => set((t) => { t.colors[k] = e.target.value.toUpperCase(); })} aria-label={k} />
                <span className="small">{{ primary: "Primary", secondary: "Accent", text: "Text", background: "Background" }[k]}</span>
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
          <p className="hint">Text contrast is always kept readable: where your colours are too light or dark for text on the page, the text uses a readable shade of them automatically. Your colours stay as the accents.</p>
          {reportId && <label className="check"><input type="checkbox" checked={makeDefault} onChange={(e) => setMakeDefault(e.target.checked)} /> Also save as the design for future reports</label>}
          {reportId && makeDefault && <p className="hint" style={{ marginTop: 0 }}>Saved to Brand &amp; design when you apply it — new reports start with this look.</p>}
          {hideApply && dirty && (
            <p className="callout info small" role="status" style={{ marginBottom: 0 }}>
              Not applied yet. Use <strong>Apply design &amp; review</strong> at the bottom to use it. It's kept here if you step away.
            </p>
          )}
          {!hideApply && (
            <Button className="primary lg" busy={busy} busyLabel="Applying the design" onClick={() => onApply(theme, { makeDefault, mode })}>
              {applyLabel}
            </Button>
          )}
        </div>
      </div>
      <LivePreview tenantId={tenantId} reportId={reportId} theme={theme} />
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
  const footerKey = JSON.stringify(theme.footer ?? {});
  const lastFooter = useRef(footerKey);
  const showFooter = useRef(false);
  if (footerKey !== lastFooter.current) { lastFooter.current = footerKey; showFooter.current = true; }
  const onFrameLoad = () => {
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
          body: JSON.stringify({ theme, report_id: reportId }),
        });
        if (n !== seq.current) return;
        if (res.ok) {
          // The preview's base is about:srcdoc (so its links can't load the dashboard inside
          // the frame); its images and fonts need this site's address spelled out.
          setHtml((await res.text()).split("__PPDF_APP_ORIGIN__").join(window.location.origin));
          setFailed(null);
        } else {
          const body = await res.json().catch(() => ({} as { detail?: unknown }));
          setFailed(typeof body.detail === "string" ? body.detail : "The preview couldn't be drawn. Your design is unaffected — try again.");
        }
      } catch {
        if (n === seq.current) setFailed("The preview couldn't be loaded. Check your connection and try again.");
      } finally {
        if (n === seq.current) setPending(false);
      }
    }, 300);
    return () => window.clearTimeout(timer.current);
  }, [tenantId, reportId, theme]);
  return (
    <div className="card live-preview" style={{ padding: 12 }}>
      <div className="toolbar" style={{ marginBottom: 8 }}><strong>Live preview</strong><span className="muted small">Your report in this design</span>{pending && <Spinner label="Updating the preview" />}</div>
      {failed && <p className="error small" role="alert">{failed}</p>}
      <iframe ref={frame} title="Design preview" srcDoc={html} sandbox="allow-same-origin allow-popups allow-popups-to-escape-sandbox" onLoad={onFrameLoad} />
    </div>
  );
}

interface StoredDraft { baseline: string; source: Source; url: string; palette: string[]; proposal: Proposal | null; theme: ThemeT; makeDefault: boolean }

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
