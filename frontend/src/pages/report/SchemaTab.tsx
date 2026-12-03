import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { api, type Figure, type PageMapEntry, type Report, type Run, type SchemaDoc, type VersionDetail } from "../../api";
import PdfRegion from "../../components/PdfRegion";
import { Loading } from "../../components/Spinner";

const SECTION_LABEL: Record<string, string> = {
  highlights: "Highlights", profit_and_loss: "Profit and loss", balance_sheet: "Balance sheet", cash_flow: "Cash flow",
  segment_results: "Segment results", management_commentary: "Management commentary", outlook: "Outlook", notes: "Notes", other: "Other",
};

export function Runs({ runs, figures, onFigure, selected }: { runs: Run[]; figures: Record<string, Figure>; onFigure?: (f: Figure) => void; selected?: string | null }) {
  return (
    <>
      {runs.map((r, i) =>
        "f" in r ? (
          <button key={i} type="button" className={`fig fig-${figures[r.f]?.kind} ${selected === r.f ? "sel" : ""} ${figures[r.f]?.status !== "active" ? "nf" : ""}`}
            onClick={() => onFigure?.(figures[r.f])} title={`${figures[r.f]?.kind} · page ${figures[r.f]?.source.page}`}>
            {figures[r.f]?.raw}
          </button>
        ) : <span key={i}>{r.t}</span>,
      )}
    </>
  );
}

/** How a page sits on the web page, in words. */
function pageStatus(e: PageMapEntry): string {
  if (e.shown === "left_out") return "Left out (the PDF's contents page)";
  if (e.shown === "none") return "Not on the web page";
  if (e.shown === "cover") return "The cover";
  const under = e.heading ? `“${e.heading}”${e.heading_page && e.heading_page !== e.page ? ` (page ${e.heading_page})` : ""}` : "the page before";
  if (e.own_section) return "Own section";
  return e.title ? `Under ${under}` : `Continues ${under}`;
}

/** "on the web page: 27 under their own heading, 2 continue the page before, 1 left out (contents page)" */
function pagesSummary(entries: PageMapEntry[]): string {
  const shown = entries.filter((e) => !["left_out", "none", "cover"].includes(e.shown));
  const parts: [number, string][] = [
    [shown.filter((e) => e.own_section).length, "under their own heading"],
    [entries.filter((e) => e.shown === "cover").length, "the cover"],
    [shown.filter((e) => !e.own_section && e.title).length, "under another page's heading"],
    [shown.filter((e) => !e.own_section && !e.title).length, "continue the page before"],
    [entries.filter((e) => e.shown === "left_out").length, "left out (contents page)"],
    [entries.filter((e) => e.shown === "none").length, "not on the web page"],
  ];
  return parts.filter(([n]) => n > 0).map(([n, what]) => `${n} ${what}`).join(", ");
}

export default function SchemaTab({ tenantId, report, version }: { tenantId: string; report: Report; version: VersionDetail }) {
  // The raw file is drawn only once the developer section is opened (it can be large).
  const [techOpen, setTechOpen] = useState(false);
  const [sel, setSel] = useState<Figure | null>(null);
  const base = `/api/tenants/${tenantId}/reports/${report.id}/versions/${version.id}`;
  const schema = useQuery({ queryKey: ["schema", version.id, version.schema_sha256], queryFn: () => api<SchemaDoc>(`${base}/schema`), enabled: !!version.schema_sha256 });
  const raw = useMemo(() => (schema.data ? JSON.stringify(schema.data, null, 2) : ""), [schema.data]);
  const pageMap = useQuery({
    queryKey: ["page-map", version.id, version.bundle_sha256],
    queryFn: () => api<{ pages: PageMapEntry[] }>(`${base}/page-map`),
    enabled: !!version.schema_sha256,
  });
  const pm = pageMap.data?.pages ?? [];
  if (!version.schema_sha256) return <p className="muted">The schema will appear when the PDF has been read.</p>;
  if (schema.isPending) return <Loading label="Loading the extracted data" />;
  if (schema.isError) return <p className="error">{schema.error.message}</p>;
  const s = schema.data;
  const figs = Object.values(s.figures);
  const page = sel ? s.pages.find((p) => p.page === sel.source.page) : null;

  return (
    <div className="stack">
      <div className="toolbar">
        <span className="muted small">{figs.length} figures · {s.sections.length} sections · {s.pages.length} pages{pm.length > 0 && <> · on the web page: {pagesSummary(pm)}</>}</span>
      </div>
      {pm.length > 0 && (
        <details className="card page-map">
          <summary>Pages ({pm.length})</summary>
          <div className="table-scroll">
          <table className="schema-table page-map-table">
            <thead><tr><th scope="col">Page</th><th scope="col">Title in the PDF</th><th scope="col">On the web page</th><th scope="col">Web page section</th></tr></thead>
            <tbody>
              {pm.map((e) => (
                <tr key={e.page}>
                  <td>{e.page}</td>
                  <td>{e.title ?? <span className="muted">—</span>}</td>
                  <td>{pageStatus(e)}</td>
                  <td>{e.chapter ?? e.heading ?? <span className="muted">—</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
        </details>
      )}
      <div className={sel ? "split" : ""}>
          <div className="schema-tree">
            {s.sections.map((sec) => (
              <section key={sec.id} className="card">
                <p className="eyebrow small">{SECTION_LABEL[sec.type] ?? "Section"}{sec.blocks[0] ? ` · page ${sec.blocks[0].source.page}` : ""}</p>
                <h2><Runs runs={sec.heading} figures={s.figures} onFigure={setSel} selected={sel?.id} /> {!sec.heading.length && <span className="muted">(no heading in the PDF)</span>}</h2>
                {sec.blocks.map((b) => (
                  <div key={b.id} className="schema-block">
                    {b.type === "paragraph" && <p><Runs runs={b.runs ?? []} figures={s.figures} onFigure={setSel} selected={sel?.id} /></p>}
                    {b.type === "chart" && (
                      b.extracted ? (
                        <table><caption>Chart data (from data labels)</caption><tbody>
                          {b.points?.map((p, i) => <tr key={i}><th scope="row"><Runs runs={p.label} figures={s.figures} onFigure={setSel} /></th><td><Runs runs={p.value} figures={s.figures} onFigure={setSel} selected={sel?.id} /></td></tr>)}
                        </tbody></table>
                      ) : <p className="callout warn small">Chart on page {b.source.page}: image only, not extracted.</p>
                    )}
                    {b.type === "table" && (
                      <div className="table-scroll">
                        <table className="schema-table">
                          <caption>
                            {b.caption && b.caption.length > 0 && <><Runs runs={b.caption} figures={s.figures} onFigure={setSel} /> · </>}
                            unit: {b.unit} · currency: {b.currency} · page {b.source.page}
                          </caption>
                          <thead>
                            {b.header_rows?.map((hr, i) => (
                              <tr key={i}><th scope="col"></th>{hr.map((c, j) => <th scope="col" key={j} colSpan={c.colspan}><Runs runs={c.runs} figures={s.figures} onFigure={setSel} /></th>)}</tr>
                            ))}
                          </thead>
                          <tbody>
                            {b.rows?.map((row, i) => (
                              <tr key={i}><th scope="row">{row.label_text}</th>{row.cells.map((c, j) => <td key={j}><Runs runs={c.runs} figures={s.figures} onFigure={setSel} selected={sel?.id} /></td>)}</tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </div>
                ))}
              </section>
            ))}
          </div>
          {sel && page && (
            <aside className="card sticky" aria-label="Figure details">
              <div className="toolbar"><h2>About this figure</h2><button className="link" onClick={() => setSel(null)}>Close</button></div>
              <dl className="kv">
                <dt>As printed</dt><dd><code>{sel.raw}</code></dd>
                <dt>Read as</dt><dd>{sel.value ?? sel.iso ?? "—"}</dd>
                <dt>Type</dt><dd>{sel.kind}{sel.status !== "active" && " (marked not a figure)"}</dd>
                <dt>Unit / currency</dt><dd>{sel.unit ?? "—"} / {sel.currency ?? "—"}</dd>
                <dt>Period</dt><dd>{sel.period?.raw ?? "not stated"}</dd>
                <dt>Row / column</dt><dd>{sel.row_label ?? "—"} / {sel.col_label ?? "—"}</dd>
                <dt>Where in the PDF</dt><dd>Page {sel.source.page}</dd>
                <dt>How it was read</dt><dd>{sel.method === "ocr" ? "From an image of the page" : "From the PDF's text"} · {(sel.confidence * 100).toFixed(0)}% sure</dd>
                {sel.edited && <><dt>Edited</dt><dd>was <code>{sel.edited.original_raw}</code></dd></>}
              </dl>
              <PdfRegion src={`${base}/pages/${page.page}.png?zoom=2`} pageWidth={page.width} pageHeight={page.height} bbox={sel.source.bbox} label={`Page ${page.page}`} />
            </aside>
          )}
        </div>
      <details className="card tech-details" onToggle={(e) => setTechOpen(e.currentTarget.open)}>
        <summary>Technical details (for developers)</summary>
        <div className="btn-row">
          <a className="button secondary" href={`${base}/schema?download=true`}>Download JSON</a>
          <a className="button secondary" href="/api/schema/report.schema.json" target="_blank" rel="noreferrer">JSON Schema definition</a>
        </div>
        {sel && <p className="muted small">Selected figure: <code>{sel.id}</code> · page {sel.source.page}, box [{sel.source.bbox.map((n) => n.toFixed(1)).join(", ")}]</p>}
        {techOpen && <pre className="json" tabIndex={0}>{raw.length > 400000 ? raw.slice(0, 400000) + "\n… (truncated in the viewer — download for the full file)" : raw}</pre>}
      </details>
    </div>
  );
}
