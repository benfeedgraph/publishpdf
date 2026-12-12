import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { pagesFor } from "../../allowance";
import { useEffect, useRef, useState } from "react";
import type React from "react";
import { api, CHECK_LABEL, post, toDecide, useTenantRole, type Report, type VersionDetail } from "../../api";
import { useMe } from "../../App";
import { IconAlert, IconCheck, IconSparkle } from "../../components/Icons";
import { Button, Spinner } from "../../components/Spinner";
import QuickReview from "./QuickReview";
import ValidationTab from "./ValidationTab";
import WizardFooter from "./WizardFooter";
import { readBuild } from "./buildNotice";
import { STEP } from "../../steps";

interface Agent { key: string; name: string; description: string; ran: boolean; confirmed: number; blocking: number; warnings: number }

/** What each check does, in plain words (the API's own names and descriptions are technical). */
const AGENT_TEXT: Record<string, [string, string]> = {
  traceability: [CHECK_LABEL.traceability, "Finds each figure at its exact spot in the PDF."],
  second_parser: [CHECK_LABEL.second_parser, "Reads each figure again with a different PDF reader and compares the two."],
  re_extraction: [CHECK_LABEL.re_extraction, "Looks at a picture of the page and reads each number, percentage and date again."],
  arithmetic: [CHECK_LABEL.arithmetic, "Totals add up, the balance sheet balances and stated % changes match."],
  cross_table: [CHECK_LABEL.cross_table, "The same line and period shows the same value in every table."],
  period_unit: [CHECK_LABEL.period_unit, "Each table states its unit, each value sits under the right period, and crore and lakh aren't mixed up."],
  rendered_page: [CHECK_LABEL.rendered_page, "Every number on the web page matches the data exactly."],
  completeness: [CHECK_LABEL.completeness, "Counts the numbers on each PDF page against the figures we captured."],
  low_confidence: ["Unclear values", "Figures that couldn't be read cleanly come to you, unless a second reading agrees exactly."],
};

const STAGE_ORDER = ["queued", "extract", "render", "validate", "done"];

// Roughly how much of the wall-clock time each stage takes, so the bar advances at an even
// pace and the time-left estimate is honest (the three stages each walk the pages/checks).
// extract reads the PDF, render builds + saves every page, validate runs the checks.
const STAGE_WEIGHT = { extract: 0.30, render: 0.45, validate: 0.25 };
const STAGE_START = { extract: 0, render: 0.30, validate: 0.75 };  // cumulative weight before each

// Progress as a single fraction (0–1) of the whole job, used for BOTH the bar width and the
// time-left estimate so the two always agree. `exact` means we have a real X-of-Y count.
function stageProgress(stage: string | null, status: string): { frac: number; label: string; exact: boolean } {
  if (status !== "processing") return { frac: 1, label: "Done", exact: true };
  const s = stage ?? "queued";
  const at = (base: keyof typeof STAGE_WEIGHT, within: number) =>
    Math.min(0.99, Math.max(0.01, STAGE_START[base] + STAGE_WEIGHT[base] * Math.min(1, Math.max(0, within))));
  const m = s.match(/reading page (\d+) of (\d+)/);
  if (m) return { frac: at("extract", Number(m[1]) / Number(m[2])), label: `Reading page ${m[1]} of ${m[2]}`, exact: true };
  const l = s.match(/laying out page (\d+) of (\d+)/);
  if (l) return { frac: at("render", 0.40 * (Number(l[1]) / Number(l[2]))), label: `Designing the pages: page ${l[1]} of ${l[2]}`, exact: true };
  const r = s.match(/building page (\d+) of (\d+)/);
  if (r) return { frac: at("render", 0.40 + 0.40 * (Number(r[1]) / Number(r[2]))), label: `Building the web page: page ${r[1]} of ${r[2]}`, exact: true };
  const u = s.match(/saving file (\d+) of (\d+)/);
  // (files, not PDF pages: a 30-page report saves hundreds of picture and page files, so it says how far, not "file 77 of 109")
  if (u) return { frac: at("render", 0.80 + 0.20 * (Number(u[1]) / Math.max(1, Number(u[2])))), label: `Saving the web page: ${Math.min(100, Math.round((100 * Number(u[1])) / Math.max(1, Number(u[2]))))}%`, exact: true };
  const v = s.match(/validate: (.+) \((\d+) of (\d+)\)/);
  if (v) return { frac: at("validate", Number(v[2]) / Number(v[3])), label: `Checking figures: ${v[1]}`, exact: true };
  const key = s.split(":")[0];
  const i = Math.max(0, STAGE_ORDER.indexOf(key));
  const label = { queued: "Waiting to start", extract: "Reading the PDF", render: "Building the web page", validate: "Checking every figure" }[key] ?? "Working";
  return { frac: [0.03, 0.15, 0.5, 0.85][i] ?? 0.5, label, exact: false };
}

// Coarse buckets for a seconds-remaining value ("about", never an exact countdown).
function formatTimeLeft(remaining: number): string {
  if (remaining <= 45) return "Under a minute left";
  if (remaining <= 90) return "About a minute left";
  const mins = Math.round(remaining / 60);
  return mins >= 15 ? "A few more minutes" : `About ${mins} min left`;
}

type EtaFloor = { vid: string; secs: number; at: number; maxFrac: number; movedAt: number };

// A plain-language "time left" that stays honest when a job runs slower than projected. The raw
// projection (elapsed × remaining-fraction ÷ done-fraction) can jump on a variable job, so we let
// the shown value FALL freely (good news) but RISE no faster than real time passes (so a slow
// stage nudges it up smoothly instead of spiking). Crucially, when the progress bar hasn't
// advanced for a while — a phase that reports nothing, or a genuine stall — we stop the countdown
// and say so, rather than letting an earlier "under a minute" tick toward a zero that never comes.
function timeLeft(frac: number, exact: boolean, elapsed: number | null | undefined, vid: string,
                  floor: React.MutableRefObject<EtaFloor | null>): string | null {
  if (frac >= 0.985) return "Almost done";
  if (elapsed == null || elapsed < 8 || frac < 0.05) return "Estimating time left…";
  // Carry the floor only within one run; a new version or a clock that went backwards resets it.
  const prev = floor.current && floor.current.vid === vid && elapsed >= floor.current.at ? floor.current : null;
  const maxFrac = Math.max(frac, prev?.maxFrac ?? 0);
  const movedAt = prev && frac <= prev.maxFrac + 1e-4 ? prev.movedAt : elapsed;   // when the bar last advanced
  const projection = (elapsed * (1 - frac)) / frac;
  // fall freely; rise no faster than the clock, so the estimate never jumps upward sharply
  const secs = prev ? Math.min(projection, prev.secs + (elapsed - prev.at)) : projection;
  floor.current = { vid, secs, at: elapsed, maxFrac, movedAt };
  // Only a real X-of-Y count that has stopped moving for a good while is "slow"; a stage that
  // doesn't report counts (or a short re-check) just keeps its estimate.
  if (exact && elapsed - movedAt > 90) return "Still working. This is taking longer than expected.";
  return formatTimeLeft(secs);
}

export default function VerifyStep({ tenantId, report, version, onContinue }: { tenantId: string; report: Report; version: VersionDetail; onContinue: () => void }) {
  const me = useMe().data;
  const { isAdmin } = useTenantRole(me, tenantId);
  const qc = useQueryClient();
  const rerun = useMutation({
    mutationFn: () => post(`/api/tenants/${tenantId}/reports/${report.id}/versions/${version.id}/rerun`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["version", version.id] }),
  });
  const s = version.validation as (VersionDetail["validation"] & { agents?: Agent[]; consensus?: Record<string, number> }) | null;
  const processing = version.status === "processing";
  const queue = processing ? version.queue : null;
  // A queued step hasn't started, whatever stage name the version carries.
  const p = queue?.waiting ? { frac: 0.03, label: "Waiting to start", exact: false } : stageProgress(version.stage, version.status);
  const noWorker = !!queue?.waiting && (queue.stalled || (queue.workers_alive === 0 && queue.waiting_seconds > 30));
  // Time remaining: only once a worker is actually processing (not while queued/stalled). The
  // floor keeps the estimate from jumping back up when a stage runs slower than expected.
  const etaFloor = useRef<EtaFloor | null>(null);
  const eta = processing && !queue?.waiting && !noWorker ? timeLeft(p.frac, p.exact, version.elapsed_seconds, version.id, etaFloor) : null;
  // the estimate the upload pop-ups showed, until the live one has enough to go on
  const plan = readBuild(version.id);
  const planned = plan?.seconds ? `Estimated: about ${Math.max(1, Math.round(plan.seconds / 60))} min in all` : null;
  const cons = s?.consensus;
  const consTotal = cons ? Object.values(cons).reduce((a, b) => a + b, 0) : 0;

  // What is left to decide (one per flagged figure) and the headline (one status per figure,
  // adding up to the figures extracted), from the same open items; older API: the old counts.
  const open = toDecide(version);
  const h = version.headline;
  // "Every figure matches the PDF" only when every figure was confirmed by a check or a person
  // (a run that didn't record it: when the bar has no "not confirmed" figures).
  const notConfirmed = h?.not_confirmed ?? null;
  const allConfirmed = notConfirmed === null ? (cons?.["0"] ?? 0) === 0 : notConfirmed === 0;
  // Same rule as the stepper: the step is done once the version is out of processing,
  // failed and validation_issues.
  // An admin decides everything in one place (QuickReview); the full list with filters, and
  // the notes that need no action, stay one click away instead of below it.
  const quick = isAdmin && version.published_at === null;
  const [fullList, setFullList] = useState(false);
  const showAll = () => {
    setFullList(true);
    requestAnimationFrame(() => document.getElementById("review-items")?.scrollIntoView({ behavior: "smooth", block: "start" }));
  };
  // Step 1 is finished once nothing is left to decide and the checks are done. (While a
  // re-check runs, the one progress card at the top says so; nothing else here spins.)
  const finished = !processing && open === 0 && version.status !== "validation_issues";
  // Approved with corrections: the web page is rebuilt with them first, then on to Step 2 by itself.
  const [goOn, setGoOn] = useState(false);
  useEffect(() => {
    if (goOn && finished) { setGoOn(false); onContinue(); }
  }, [goOn, finished, onContinue]);

  if (version.status === "failed") {
    return (
      <>
        <div className="card">
          <div className="callout bad" role="alert"><strong>We couldn't process this PDF.</strong> {version.error ?? "Something went wrong."}</div>
          {isAdmin && <Button className="primary" onClick={() => rerun.mutate()} busy={rerun.isPending} busyLabel="Restarting">Try again</Button>}
        </div>
        <WizardFooter next={{ label: `Next: ${STEP.review.title} →`, disabled: true,
          reason: isAdmin ? "Processing failed. Use Try again above." : "Processing failed. Ask a workspace admin to try again." }} />
      </>
    );
  }

  return (
    <div className="stack">
      {processing && (
        <div className="card">
          <div className="toolbar" style={{ justifyContent: "space-between", marginBottom: 10 }}>
            <h2 style={{ margin: 0, display: "flex", alignItems: "center", gap: 10 }}><Spinner label="Processing" /> {p.label}…</h2>
            <span className="muted small">{version.pages.length ? `${version.pages.length} pages` : version.page_count ? `${version.page_count} pages` : ""}</span>
          </div>
          <div className={`progress ${p.exact ? "" : "indeterminate"}`}><span style={{ width: `${Math.round(p.frac * 100)}%` }} /></div>
          {noWorker ? (
            <div className="callout warn" role="status" style={{ marginTop: 12 }}>
              <strong>Processing hasn't started yet.</strong> Our processing service isn't running right now, so this report is waiting in line.
              It will start on its own as soon as the service is back. You don't need to upload it again.
            </div>
          ) : (
            <div className="toolbar" style={{ justifyContent: "space-between", gap: 12, marginTop: 10 }}>
              <span className="small" aria-live="polite" style={{ fontWeight: 600 }}>{(!eta || eta === "Estimating time left…") && planned ? planned : eta ?? ""}</span>
              <span className="muted small">You don't need to wait here: close this page if you like, and we'll email you when it's ready.</span>
            </div>
          )}
        </div>
      )}

      {s && (
        <>
          {/* While a re-check runs, every number here (the stats, the agent bar and the agent
              cards) is from the previous run. All of them wait for the new run together, so
              none of them disagrees with the others or with the list below. */}
          <div className={`stat-row ${processing ? "is-stale" : ""}`} aria-busy={processing || undefined}>
            <div className="stat"><span className="stat-n">{processing ? "…" : (h?.figures ?? s.figures_checked ?? 0).toLocaleString()}</span><span className="stat-l">figures extracted</span></div>
            <div className="stat"><span className="stat-n ok-text">{processing ? "…" : (h?.passed ?? s.passed ?? 0).toLocaleString()}</span><span className="stat-l">passed every check</span></div>
            <div className="stat"><span className={`stat-n ${!processing && (h?.need_attention ?? open) ? "error" : ""}`}>{processing ? "…" : (h?.need_attention ?? open)}</span><span className="stat-l">{processing ? "need your attention · updating" : "need your attention"}</span></div>
            <div className="stat" title="Things we noticed that don't stop publishing. You don't need to do anything about them.">
              <span className="stat-n muted">{processing ? "…" : (h?.notes ?? s.warnings)}</span><span className="stat-l">{h ? "have notes · no action needed" : "notes · no action needed"}</span>
            </div>
          </div>

          {!processing && quick && (open > 0 || s.blocking > 0 || s.warnings > 0) && <QuickReview tenantId={tenantId} report={report} version={version} onShowAll={showAll}
            onDone={(rebuilding) => (rebuilding ? setGoOn(true) : onContinue())} />}
          {!processing && open > 0 && !quick && (
            <div className="callout bad next-step" role="status">
              <div>
                <strong>{open} item{open === 1 ? "" : "s"} need{open === 1 ? "s" : ""} a decision before this can be published.</strong>{" "}
                A workspace admin approves them. If something looks wrong, flag it below.
              </div>
            </div>
          )}
          {/* (once Step 1 is finished, the one green "All figures are checked." below says it) */}
          {!processing && open === 0 && s.blocking === 0 && !finished && (
            <div className="callout ok next-step" role="status">
              <div><strong>{allConfirmed ? "All checks passed." : "Nothing left to decide."}</strong>{" "}
                {allConfirmed ? "Every figure matches the PDF."
                  : notConfirmed ? `${notConfirmed.toLocaleString()} figure${notConfirmed === 1 ? " wasn't" : "s weren't"} confirmed by any check or by you. Look at ${notConfirmed === 1 ? "it" : "them"} before publishing.` : ""}
                {" "}Next, check the web page against the PDF.</div>
              <Button className="primary" onClick={onContinue}>Next: {STEP.review.title} →</Button>
            </div>
          )}

        </>
      )}

      {s && (s.blocking > 0 || s.warnings > 0 || finished) && (
        <div id="review-items" style={{ scrollMarginTop: 16 }}>
          {finished && (
            <div className="callout ok next-step" role="status">
              <div><strong>All figures are checked.</strong>
                {notConfirmed ? ` ${notConfirmed.toLocaleString()} figure${notConfirmed === 1 ? " wasn't" : "s weren't"} confirmed by any check or by you. Look at ${notConfirmed === 1 ? "it" : "them"} before publishing.` : ""}</div>
              <Button className="primary" onClick={onContinue}>Continue to {STEP.review.title} →</Button>
            </div>
          )}
          {(s.blocking > 0 || s.warnings > 0) && (quick ? (
            <details className="card how-checked" open={fullList} onToggle={(e) => setFullList(e.currentTarget.open)}>
              <summary>Full list with filters (including items already decided)</summary>
              {fullList && <ValidationTab tenantId={tenantId} report={report} version={version} embedded />}
            </details>
          ) : <>
            <h2>{s.blocking > 0 && !finished ? "Items to review" : "Notes"}</h2>
            {(s.blocking === 0 || finished) && <p className="muted small">Nothing here stops publishing. Use the filters to look through them if you like.</p>}
            <ValidationTab tenantId={tenantId} report={report} version={version} embedded />
          </>)}
        </div>
      )}
      {s && ((cons && consTotal > 0) || s.agents) && (
        <details className={`card how-checked ${processing ? "is-stale" : ""}`} aria-busy={processing || undefined}>
          <summary>How we checked the figures</summary>
          {cons && consTotal > 0 && (
            <>
              <h3>How many separate checks confirmed each figure</h3>
              <div className="consensus" role="img" aria-label="Share of figures confirmed by three or more, two, one, or no checks">
                {(["3+", "2", "1", "0"] as const).map((k) => cons[k] ? <span key={k} className={`c${k[0]}`} style={{ width: `${(cons[k] / consTotal) * 100}%` }} title={`${cons[k]} figures`} /> : null)}
              </div>
              <div className="legend">
                <span><i className="c3" />3 or more checks: {processing ? "…" : (cons["3+"] ?? 0).toLocaleString()}</span>
                <span><i className="c2" />2 checks: {processing ? "…" : (cons["2"] ?? 0).toLocaleString()}</span>
                <span><i className="c1" />1 check: {processing ? "…" : (cons["1"] ?? 0).toLocaleString()}</span>
                <span><i className="c0" />not confirmed: {processing ? "…" : (cons["0"] ?? 0).toLocaleString()}</span>
              </div>
            </>
          )}
          {s.agents && (
            <>
              <h3>Each check and what it found</h3>
              <p className="muted small">Each check reads the figures a different way. A figure is published only when nothing blocks it.
                {" "}One figure flagged by two checks shows on both cards, so the cards can add up to more than the numbers above.</p>
              <div className="agents">
                {s.agents.filter((a) => a.key !== "schema").map((a) => {
                  // mid re-check an agent's last result says nothing about the new run
                  const state = !a.ran || processing ? "idle" : a.blocking ? "bad" : a.warnings ? "warn" : "ok";
                  return (
                    <div key={a.key} className={`agent ${state}`}>
                      <span className="agent-dot" aria-hidden>{state === "ok" ? <IconCheck size={14} /> : state === "bad" ? <IconAlert size={16} /> : state === "warn" ? "•" : "–"}</span>
                      <div>
                        <div className="agent-name">{AGENT_TEXT[a.key]?.[0] ?? a.name}</div>
                        <div className="agent-desc">{AGENT_TEXT[a.key]?.[1] ?? a.description}</div>
                        <div className="agent-res">
                          {!a.ran ? <span className="muted">{a.key === "second_parser" ? "Not used: scanned pages have no text to read" : "Not run"}</span> : processing ? <span className="muted">…</span> : (
                            [a.confirmed > 0 && <span key="c" className="ok-text">{a.confirmed.toLocaleString()} confirmed</span>,
                             a.blocking > 0 && <span key="b" className="error">{a.blocking} to decide</span>,
                             a.warnings > 0 && <span key="w" className="muted">{a.warnings} note{a.warnings > 1 ? "s" : ""}</span>]
                              .filter(Boolean).reduce<React.ReactNode[]>((acc, x, i) => (i ? [...acc, " · ", x] : [x]), [])
                              .concat(!a.confirmed && !a.blocking && !a.warnings ? [<span key="n" className="ok-text">No problems</span>] : [])
                          )}
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            </>
          )}
        </details>
      )}
      {s && !processing && isAdmin && version.published_at === null && <AiCheckCard tenantId={tenantId} reportId={report.id} versionId={version.id} flagged={open} />}
      {isAdmin && !processing && version.published_at === null && (
        <p className="muted small">
          Checks improved since this ran?{" "}
          <Button className="link" busy={rerun.isPending} busyLabel="Restarting the checks" onClick={() => rerun.mutate()}>Re-read the PDF and re-run all checks</Button>
        </p>
      )}
    </div>
  );
}

interface AiEstimate { items: number; requests: number; input_tokens: number; output_tokens: number; usd: number; credits: number; model: string; credit_usd: number }
interface AiAllowance { limit: number | null; used: number; remaining: number | null }
interface AiState { available: boolean; auto_cap_credits?: number; estimate: AiEstimate; allowance?: AiAllowance; last: { status: string; result: (AiEstimate & { confirmed: number; disagreed: number }) | null; error: string | null; at: string | null } | null }

/** Opt-in AI double-check of the flagged figures, with the cost shown before it runs. */
function AiCheckCard({ tenantId, reportId, versionId, flagged }: { tenantId: string; reportId: string; versionId: string; flagged: number }) {
  const qc = useQueryClient();
  const url = `/api/tenants/${tenantId}/reports/${reportId}/versions/${versionId}/ai-check`;
  const q = useQuery({
    queryKey: ["ai-check", versionId],
    queryFn: () => api<AiState>(url),
    refetchInterval: (d) => (d.state.data?.last && ["queued", "running"].includes(d.state.data.last.status) ? 2500 : false),
  });
  const [err, setErr] = useState<string | null>(null);
  const [asking, setAsking] = useState(false);
  const start = useMutation({
    mutationFn: (credits: number) => post(url, { credits_shown: credits }),
    onSuccess: () => { setErr(null); setAsking(false); qc.invalidateQueries({ queryKey: ["ai-check", versionId] }); },
    onError: (e: Error) => { setErr(e.message); setAsking(false); qc.invalidateQueries({ queryKey: ["ai-check", versionId] }); },
  });
  if (!q.data) return null;
  const { available, estimate: e, last, allowance: a } = q.data;
  const running = last && ["queued", "running"].includes(last.status);
  const overLimit = !!a && a.remaining !== null && e.credits > a.remaining;
  if (!e.items && !last) return null;
  const done = last?.status === "succeeded" && last.result;
  return (
    <div className="card">
      <h2 style={{ marginTop: 0, display: "flex", alignItems: "center", gap: 8 }}><span className="icon-chip"><IconSparkle /></span>AI double-check</h2>
      <p className="muted small">The AI reads a small crop of the PDF for each flagged figure. It can only confirm the value we extracted; it never types a number. A match turns the item into a warning; a mismatch stays for you to decide.</p>
      {e.items > 0 && (
        <div className="ai-estimate">
          <div className="stat"><span className="stat-n">{e.items}</span><span className="stat-l">{flagged > e.items ? `of the ${flagged} flagged items can be AI-checked` : "flagged figures to check"}</span></div>
          <div className="stat"><span className="stat-n">{pagesFor(e.credits)}</span><span className="stat-l">of your monthly pages, estimated</span></div>
          <div className="stat"><span className="stat-n muted">${e.usd.toFixed(4)}</span><span className="stat-l">{(e.input_tokens + e.output_tokens).toLocaleString()} tokens · {e.model}</span></div>
        </div>
      )}
      {!available && <p className="callout info small">AI double-check isn't set up yet: add a Gemini key to the platform settings.</p>}
      {available && !!q.data.auto_cap_credits && (
        <p className="muted small">Runs automatically on figures read from images, up to about {pagesFor(q.data.auto_cap_credits)} of your monthly pages per PDF. Anything beyond that is your call, with the estimate above.</p>
      )}
      {a && a.limit !== null && (
        <p className="muted small">This month: about {pagesFor(a.used)} of {pagesFor(a.limit)} pages used · about {pagesFor(a.remaining ?? 0)} left.</p>
      )}
      {available && e.items > 0 && !running && overLimit && (
        <p className="callout warn small">This check needs about {pagesFor(e.credits)} pages of your allowance, but your workspace has about {pagesFor(a?.remaining ?? 0)} of its monthly pages left. Add pages or choose a bigger plan.</p>
      )}
      {e.items > 0 && flagged > e.items && (
        <p className="muted small">The rest aren't a single value read from the PDF (a total that doesn't add up, a table's unit, a colleague's flag) or were already AI-checked at this value, so they stay with you.</p>
      )}
      {available && e.items > 0 && !running && !overLimit && !asking && (
        <Button className="primary" busy={start.isPending} busyLabel="Starting the AI double-check" onClick={() => setAsking(true)}>
          Run AI double-check · about {pagesFor(e.credits)} pages
        </Button>
      )}
      {available && asking && !running && (
        <div className="callout info row" role="alertdialog" aria-label="Confirm AI double-check" style={{ gap: 12, justifyContent: "space-between", flexWrap: "wrap" }}>
          <span>Run the AI double-check on <strong>{e.items}</strong> figure{e.items === 1 ? "" : "s"} for about <strong>{pagesFor(e.credits)}</strong> of your monthly pages?</span>
          <span className="btn-row">
            <button type="button" className="secondary" onClick={() => setAsking(false)}>Cancel</button>
            <Button className="primary" busy={start.isPending} busyLabel="Starting the AI double-check" onClick={() => start.mutate(e.credits)}>Yes, run it</Button>
          </span>
        </div>
      )}
      {running && <p className="callout info small row" style={{ gap: 8 }}><Spinner label="AI double-check running" /> AI double-check running. This updates automatically.</p>}
      {err && <p className="error" role="alert">{err}</p>}
      {done && last?.result && (
        <p className="small" style={{ marginBottom: 0 }}>Last run: <strong>{last.result.confirmed}</strong> confirmed · <strong>{last.result.disagreed}</strong> need you · used about <strong>{pagesFor(last.result.credits)}</strong> of your monthly pages ({(last.result.input_tokens + last.result.output_tokens).toLocaleString()} tokens).</p>
      )}
      {last?.status === "failed" && <p className="error small">The last AI run didn't finish: {(last.error ?? "unknown error").replace(/\.+$/, "")}. Nothing in the report was changed; any requests that did run are counted under Settings → AI usage.</p>}
    </div>
  );
}
