import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError, CHECK_LABEL, post, type Report, type VersionDetail } from "../../api";
import PdfCrop from "../../components/PdfCrop";
import { Button, SkeletonRows, Spinner } from "../../components/Spinner";
import { decisionsLocked, groupByFigure, issuesQuery, type IssueGroup } from "./ValidationTab";

/** Never on this list: a page-build fault can't be waived, and a colleague's flag needs its own answer. */
const OWN_ANSWER = ["rendered_page", "schema", "reviewer_flag"];
const MAX_BATCH = 500;                          // the server takes up to 500 items in one save

type Choice = { action: "confirm" } | { action: "edit"; value: string } | { action: "not_a_figure" } | { action: "skip" };
interface AiState { last: { status: string } | null }

/**
 * Step 1's review on one screen: every figure that needs a person, all at once, each as the
 * spot in the PDF next to what we read. Everything starts as "Correct"; the reviewer only
 * touches what's wrong (types the right value, or says it isn't a number), then one click
 * saves every decision together, with at most one rebuild.
 */
export default function QuickReview({ tenantId, report, version, onShowAll }: {
  tenantId: string; report: Report; version: VersionDetail; onShowAll: () => void;
}) {
  const qc = useQueryClient();
  const base = `/api/tenants/${tenantId}/reports/${report.id}/versions/${version.id}`;
  const locked = decisionsLocked(version);

  // The automatic AI double-check settles some of these items by itself. Wait for it, so the
  // list shown is the final one, instead of items vanishing (or coming back) mid-review.
  const ai = useQuery({
    queryKey: ["ai-check", version.id],
    queryFn: () => api<AiState>(`${base}/ai-check`),
    refetchInterval: (d) => (d.state.data?.last && ["queued", "running"].includes(d.state.data.last.status) ? 2500 : false),
  });
  const aiRunning = !!ai.data?.last && ["queued", "running"].includes(ai.data.last.status);
  const [skipWait, setSkipWait] = useState(false);
  const wasRunning = useRef(aiRunning);
  useEffect(() => {
    if (wasRunning.current && !aiRunning) {
      qc.invalidateQueries({ queryKey: ["version", version.id] });
      qc.invalidateQueries({ queryKey: ["issues", version.id] });
    }
    wasRunning.current = aiRunning;
  }, [aiRunning, qc, version.id]);

  const q = useQuery(issuesQuery(tenantId, report.id, version, { severity: "blocking", status: "open", page: "", section: "", check: "" }));
  const { items, others } = useMemo(() => {
    const open = (q.data?.issues ?? []).filter((i) => i.status === "open" && i.severity === "blocking");
    const groups = groupByFigure(open);
    // a figure on the page (decidable), or an item that isn't about one figure (a table's unit)
    const ok = (g: IssueGroup) => !g.all.some((i) => OWN_ANSWER.includes(i.check)) && (!g.lead.fid || g.all.some((i) => i.decidable));
    return { items: groups.filter(ok), others: groups.filter((g) => !ok(g)).length };
  }, [q.data]);
  const shown = items.slice(0, MAX_BATCH);

  const [choice, setChoice] = useState<Record<string, Choice>>({});
  const [errKey, setErrKey] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const get = (k: string): Choice => choice[k] ?? { action: "confirm" };
  const set = (k: string, c: Choice) => { setChoice((m) => ({ ...m, [k]: c })); if (errKey === k) { setErrKey(null); setErr(null); } };

  const tally = { ok: 0, fixed: 0, junk: 0, skip: 0, missing: 0 };
  for (const g of shown) {
    const c = get(g.key);
    if (c.action === "confirm") tally.ok++;
    else if (c.action === "not_a_figure") tally.junk++;
    else if (c.action === "skip") tally.skip++;
    else if (!c.value.trim()) tally.missing++;
    else if (c.value.trim() === g.lead.figure?.raw) tally.ok++;
    else tally.fixed++;
  }
  const deciding = shown.length - tally.skip;

  const save = useMutation({
    mutationFn: () => post<{ decided: number; rebuilding: boolean }>(`${base}/issues/review`, {
      items: shown.flatMap((g) => {
        const c = get(g.key);
        if (c.action === "skip") return [];
        const one = c.action === "edit" && c.value.trim() === g.lead.figure?.raw ? { action: "confirm" as const } : c;
        return g.all.filter((i) => i.status === "open" && !OWN_ANSWER.includes(i.check)).map((i) => ({
          issue_id: i.id, action: one.action, ...(one.action === "edit" ? { value: one.value.trim() } : {}),
        }));
      }),
    }),
    onMutate: () => { setErr(null); setErrKey(null); setSaved(null); },
    onSuccess: async (r) => {
      setChoice({});
      const parts = [tally.ok && `${tally.ok} approved`, tally.fixed && `${tally.fixed} corrected`, tally.junk && `${tally.junk} marked as not a number`].filter(Boolean);
      setSaved(`Saved: ${parts.join(", ")}.${r.rebuilding ? " Updating the web page with your corrections now." : ""}`);
      await Promise.all([qc.invalidateQueries({ queryKey: ["version", version.id] }), qc.invalidateQueries({ queryKey: ["report", report.id] })]);
      qc.invalidateQueries({ queryKey: ["issues", version.id] });
    },
    onError: (e: Error) => {
      setErr(e.message);
      const id = e instanceof ApiError && e.field?.startsWith("issue:") ? e.field.slice(6) : null;
      const g = id ? shown.find((x) => x.all.some((i) => i.id === id)) : undefined;
      if (g) { setErrKey(g.key); document.getElementById(`qr-${g.key}`)?.scrollIntoView({ behavior: "smooth", block: "center" }); }
      else qc.invalidateQueries({ queryKey: ["issues", version.id] });
    },
  });

  if (aiRunning && !skipWait) {
    return (
      <div className="card qr">
        <h2 className="qr-title"><Spinner label="AI double-check running" /> Getting your list ready…</h2>
        <p className="muted">The AI is double-checking the unclear figures first, so you only see the ones that truly need you. This usually takes under a minute.</p>
        <button type="button" className="link small" onClick={() => setSkipWait(true)}>Don't wait, review now</button>
      </div>
    );
  }
  if (q.isPending) return <div className="card qr"><SkeletonRows label="Loading the figures to check" /></div>;
  if (saved && items.length === 0) return <p className="callout ok" role="status"><strong>{saved}</strong></p>;
  if (items.length === 0) return null;

  const allOk = tally.fixed + tally.junk + tally.missing === 0;
  const label = allOk && tally.skip === 0 ? `Approve all ${shown.length}` : `Save ${deciding} decision${deciding === 1 ? "" : "s"}`;
  const blocked = tally.missing > 0 || deciding === 0 || locked;

  return (
    <section className="card qr" aria-label="Figures to check">
      <div className="qr-head">
        <div>
          <h2 className="qr-title">Check {shown.length === 1 ? "this figure" : `these ${shown.length} figures`} against your PDF</h2>
          <p className="muted small">Each picture is the exact spot in your PDF (outlined in red), with what we read below it.
            {" "}All are marked <strong>Correct</strong>. Only click <strong>Wrong</strong> on any that don't match, and type the right value. Then save once.</p>
        </div>
        <span className="btn-row">
          <button type="button" className="link small" onClick={() => setChoice({})} disabled={!Object.keys(choice).length}>Reset</button>
        </span>
      </div>
      {saved && <p className="callout ok" role="status"><strong>{saved}</strong></p>}

      <ul className="qr-grid">
        {shown.map((g) => {
          const i = g.lead;
          const c = get(g.key);
          const pg = i.page ? version.pages.find((p) => p.page === i.page) : undefined;
          const read = i.figure?.raw ?? i.expected ?? null;
          const second = i.actual && i.actual !== read ? i.actual : null;
          const why = [...new Set(g.all.map((x) => CHECK_LABEL[x.check] ?? x.check))].join(" + ");
          const wrong = c.action === "edit" || c.action === "not_a_figure";
          const isFigure = !!i.fid;
          return (
            <li key={g.key} id={`qr-${g.key}`} className={`qr-card ${wrong ? "is-wrong" : c.action === "skip" ? "is-skip" : "is-ok"} ${errKey === g.key ? "has-error" : ""}`}>
              {pg && i.bbox ? <PdfCrop src={`${base}/pages/${i.page}.png?zoom=2`} pageWidth={pg.width} pageHeight={pg.height} bbox={i.bbox} label={`Page ${i.page} of the PDF`} />
                : <p className="qr-msg small">{i.message}</p>}
              <div className="qr-read" title={g.all.map((x) => x.message).join("\n")}>
                {isFigure && read != null ? <code className="qr-value">{read}</code> : <span className="small">{pg && i.bbox ? i.message : ""}</span>}
                <span className="muted small">{i.page ? `Page ${i.page}` : ""}{second ? ` · second reading: ${second}` : ` · ${why}`}</span>
              </div>
              <div className="qr-choice" role="group" aria-label={`Is ${read ?? "this"} right?`}>
                <button type="button" className={c.action === "confirm" ? "on ok" : ""} aria-pressed={c.action === "confirm"} onClick={() => set(g.key, { action: "confirm" })}>✓ {isFigure ? "Correct" : "Looks right"}</button>
                {isFigure
                  ? <button type="button" className={wrong ? "on bad" : ""} aria-pressed={wrong} onClick={() => set(g.key, { action: "edit", value: c.action === "edit" ? c.value : "" })}>✗ Wrong</button>
                  : <button type="button" className={c.action === "skip" ? "on" : ""} aria-pressed={c.action === "skip"} onClick={() => set(g.key, { action: "skip" })}>Later</button>}
              </div>
              {c.action === "edit" && (
                <div className="qr-fix">
                  <input autoFocus aria-label="The right value, as printed in the PDF" placeholder="Type the value as printed" value={c.value}
                    onChange={(e) => set(g.key, { action: "edit", value: e.target.value })} />
                  <button type="button" className="link small" onClick={() => set(g.key, { action: "not_a_figure" })}>It's not a number</button>
                </div>
              )}
              {c.action === "not_a_figure" && (
                <div className="qr-fix small">Not a number (a logo, page number or chart tick): it will be left out.{" "}
                  <button type="button" className="link small" onClick={() => set(g.key, { action: "edit", value: "" })}>Type a value instead</button>
                </div>
              )}
              {errKey === g.key && err && <p className="error small" role="alert">{err}</p>}
            </li>
          );
        })}
      </ul>

      {err && !errKey && <p className="error small" role="alert">{err}</p>}
      {locked && <p className="muted small">Re-reading the PDF. Saving unlocks automatically when it finishes.</p>}
      {items.length > shown.length && <p className="muted small">Showing {shown.length} of {items.length}. The rest appear here as soon as you save these.</p>}
      {others > 0 && (
        <p className="muted small">{others} more item{others === 1 ? " needs" : "s need"} its own answer (a colleague's flag or a web page problem).{" "}
          <button type="button" className="link small" onClick={onShowAll}>Show {others === 1 ? "it" : "them"}</button></p>
      )}
      <p className="muted small qr-foot">Every decision is logged with your name and the time. <button type="button" className="link small" onClick={onShowAll}>Prefer the full list with filters?</button></p>
      <div className="qr-bar">
        <span className="qr-tally">
          <span className="ok-text">✓ {tally.ok} correct</span>
          {tally.fixed > 0 && <span>✎ {tally.fixed} corrected</span>}
          {tally.junk > 0 && <span>✗ {tally.junk} not a number</span>}
          {tally.skip > 0 && <span className="muted">{tally.skip} for later</span>}
          {tally.missing > 0 && <span className="error">Type the right value for {tally.missing} item{tally.missing === 1 ? "" : "s"}</span>}
        </span>
        <Button className="primary qr-go" disabled={blocked || save.isPending} busy={save.isPending} busyLabel="Saving" onClick={() => save.mutate()}>{label}</Button>
      </div>
    </section>
  );
}
