import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError, CHECK_LABEL, post, type Report, type VersionDetail } from "../../api";
import PdfCrop from "../../components/PdfCrop";
import { Button, SkeletonRows, Spinner } from "../../components/Spinner";
import { decisionsLocked, groupByFigure, issuesQuery, type IssueGroup } from "./ValidationTab";

/** Shown on the list, but nobody can approve them: a page-build fault is fixed by re-reading the PDF. */
const FAULT = ["rendered_page", "schema"];
const MAX_BATCH = 500;                          // the server takes up to 500 items in one save

type Item = { issue_id: string; action: "confirm" | "edit" | "not_a_figure"; value?: string };

/** The same save on an API that has no one-call review yet: every confirm in one bulk call,
 * each correction through its own item, then one rebuild for the corrections. */
async function saveTheOldWay(base: string, items: Item[]): Promise<{ decided: number; rebuilding: boolean }> {
  const confirms = items.filter((x) => x.action === "confirm").map((x) => x.issue_id);
  const changes = items.filter((x) => x.action !== "confirm");
  let one: Item[] = changes;
  if (confirms.length) {
    try { await post(`${base}/issues/resolve-bulk`, { issue_ids: confirms, action: "confirm" }); }
    catch (e) {
      // (an older API won't confirm a colleague's flag in bulk: then each item on its own)
      if (!(e instanceof ApiError && e.status < 500)) throw e;
      one = [...items.filter((x) => x.action === "confirm"), ...changes];
    }
  }
  const done = new Set<string>();
  for (const x of one) {
    try {
      await post(`${base}/issues/${x.issue_id}/resolve`, { action: x.action, ...(x.value ? { value: x.value } : {}) });
    } catch (e) {
      // (an earlier correction to the same figure already settled this item)
      if (e instanceof ApiError && e.status === 409 && done.size) continue;
      throw e instanceof ApiError ? new ApiError(e.status, e.detail, `issue:${x.issue_id}`) : e;
    }
    done.add(x.issue_id);
  }
  if (changes.some((x) => done.has(x.issue_id))) {
    try { await post(`${base}/apply-changes`); } catch (e) { if (!(e instanceof ApiError && e.status === 409)) throw e; }
  }
  return { decided: items.length, rebuilding: changes.some((x) => done.has(x.issue_id)) };
}

type Choice ={ action: "confirm" } | { action: "edit"; value: string } | { action: "not_a_figure" } | { action: "skip" };
interface AiState { last: { status: string } | null }

/**
 * Step 1's review on one screen: every figure that needs a person, all at once, each as the
 * spot in the PDF next to what we read. Everything starts as "Correct"; the reviewer only
 * touches what's wrong (types the right value, or says it isn't a number), then one click
 * saves every decision together, with at most one rebuild.
 */
/** The check's own words, without the page (shown under it) and the generic last sentence. */
function plain(message: string) {
  return message.replace(/^Page \d+:\s*/, "").replace(/\s*Compare it with the PDF\.\s*$/, "");
}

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

  // Everything open, in one list: what stops publishing first, then the notes. One save decides it all.
  const q = useQuery(issuesQuery(tenantId, report.id, version, { severity: "", status: "open", page: "", section: "", check: "" }));
  const { items, faults } = useMemo(() => {
    const open = (q.data?.issues ?? []).filter((i) => i.status === "open");
    const groups = groupByFigure(open);
    const isFault = (g: IssueGroup) => g.all.some((i) => FAULT.includes(i.check));
    const rank = (g: IssueGroup) => (g.lead.severity === "blocking" ? 0 : 1);
    const list = groups.filter((g) => !isFault(g)).sort((a, b) => rank(a) - rank(b) || (a.lead.page ?? 0) - (b.lead.page ?? 0));
    return { items: list, faults: groups.filter(isFault) };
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
    mutationFn: async () => {
      const items = shown.flatMap((g) => {
        const c = get(g.key);
        if (c.action === "skip") return [];
        const one = c.action === "edit" && c.value.trim() === g.lead.figure?.raw ? { action: "confirm" as const } : c;
        return g.all.filter((i) => i.status === "open" && !FAULT.includes(i.check)).map((i) => ({
          issue_id: i.id, action: one.action as "confirm" | "edit" | "not_a_figure", ...(one.action === "edit" ? { value: one.value.trim() } : {}),
        }));
      });
      try {
        return await post<{ decided: number; rebuilding: boolean }>(`${base}/issues/review`, { items });
      } catch (e) {
        // An API from before the one-call save answers a bare "Not Found": save the same
        // decisions through the older calls (confirms together, each correction on its own).
        if (!(e instanceof ApiError && e.status === 404 && e.detail === "Not Found")) throw e;
        return saveTheOldWay(base, items);
      }
    },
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
  const faultNote = faults.length > 0 && (
    <div className="callout bad small" role="status">
      <strong>{faults.length === 1 ? "One web page didn't build properly." : `${faults.length} web page problems.`}</strong>{" "}
      Nobody can approve {faults.length === 1 ? "this" : "these"}: use <strong>Re-read the PDF</strong> at the bottom of this step.
      <ul className="small">{faults.map((g) => <li key={g.key}>{g.lead.message}</li>)}</ul>
    </div>
  );
  if (items.length === 0) return faultNote || null;

  const allOk = tally.fixed + tally.junk + tally.missing === 0;
  const label = allOk && tally.skip === 0 ? `Approve all ${shown.length}` : `Save ${deciding} decision${deciding === 1 ? "" : "s"}`;
  const blocked = tally.missing > 0 || deciding === 0 || locked;

  return (
    <section className="card qr" aria-label="Figures to check">
      <div className="qr-head">
        <div>
          <h2 className="qr-title">Check {shown.length === 1 ? "this item" : `these ${shown.length} items`} against your PDF</h2>
          <p className="muted small">Everything we'd like you to look at is here, in one list. Each picture is the spot in your PDF (outlined in red).
            {" "}All are marked <strong>Correct</strong>. Only click <strong>Wrong</strong> on any that don't match. Then save once.</p>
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
          const isFigure = !!i.fid && i.check !== "reviewer_flag";
          const note = g.lead.severity !== "blocking";
          return (
            <li key={g.key} id={`qr-${g.key}`} className={`qr-card ${wrong ? "is-wrong" : c.action === "skip" ? "is-skip" : "is-ok"} ${errKey === g.key ? "has-error" : ""}`}>
              {note && <span className="qr-tag">Note · doesn't stop publishing</span>}
              {pg && i.bbox
                ? <PdfCrop src={`${base}/pages/${i.page}.png?zoom=2`} pageWidth={pg.width} pageHeight={pg.height} bbox={i.bbox}
                    label={`Page ${i.page} of the PDF`} {...(isFigure ? {} : { mx: 24, my: 28 })} />
                : pg ? <a className="qr-page" href={`${base}/pages/${i.page}.png?zoom=2`} target="_blank" rel="noreferrer" title="Open this PDF page large">
                    <img src={`${base}/pages/${i.page}.png?zoom=1`} alt={`Page ${i.page} of the PDF`} loading="lazy" style={{ aspectRatio: `${pg.width} / ${pg.height}` }} /></a>
                  : null}
              <div className="qr-read" title={g.all.map((x) => x.message).join("\n")}>
                {isFigure && read != null ? <code className="qr-value">{read}</code> : <span className="qr-say">{plain(i.message)}</span>}
                <span className="muted small">{i.page ? `Page ${i.page}` : ""}{!isFigure ? "" : second ? ` · second reading: ${second}` : ` · ${why}`}
                  {!isFigure && <>{" · "}<a href={`${base}/preview`} target="_blank" rel="noreferrer">Open the web page ↗</a></>}</span>
              </div>
              <div className="qr-choice" role="group" aria-label={`Is ${read ?? "this"} right?`}>
                <button type="button" className={c.action === "confirm" ? "on ok" : ""} aria-pressed={c.action === "confirm"} onClick={() => set(g.key, { action: "confirm" })}>✓ {isFigure ? "Correct" : "Looks right"}</button>
                {isFigure
                  ? <button type="button" className={wrong ? "on bad" : ""} aria-pressed={wrong} onClick={() => set(g.key, { action: "edit", value: c.action === "edit" ? c.value : "" })}>✗ Wrong</button>
                  : <button type="button" className={c.action === "skip" ? "on bad" : ""} aria-pressed={c.action === "skip"} onClick={() => set(g.key, { action: "skip" })}>✗ Not right</button>}
              </div>
              {c.action === "edit" && (
                <div className="qr-fix">
                  <input autoFocus aria-label="The right value, as printed in the PDF" placeholder="Type the value as printed" value={c.value}
                    onChange={(e) => set(g.key, { action: "edit", value: e.target.value })} />
                  <button type="button" className="link small" onClick={() => set(g.key, { action: "not_a_figure" })}>It's not a number</button>
                </div>
              )}
              {c.action === "skip" && (
                <div className="qr-fix small">{note ? "Left as it is. It doesn't stop publishing." : "Left open: it stops publishing until it's fixed. Re-reading the PDF (at the bottom of this step) usually fixes it."}</div>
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
      {faultNote}
      <p className="muted small qr-foot">Every decision is logged with your name and the time. <button type="button" className="link small" onClick={onShowAll}>Prefer the full list with filters?</button></p>
      <div className="qr-bar">
        <span className="qr-tally">
          <span className="ok-text">✓ {tally.ok} correct</span>
          {tally.fixed > 0 && <span>✎ {tally.fixed} corrected</span>}
          {tally.junk > 0 && <span>✗ {tally.junk} not a number</span>}
          {tally.skip > 0 && <span className="muted">{tally.skip} left open</span>}
          {tally.missing > 0 && <span className="error">Type the right value for {tally.missing} item{tally.missing === 1 ? "" : "s"}</span>}
        </span>
        <Button className="primary qr-go" disabled={blocked || save.isPending} busy={save.isPending} busyLabel="Saving" onClick={() => save.mutate()}>{label}</Button>
      </div>
    </section>
  );
}
