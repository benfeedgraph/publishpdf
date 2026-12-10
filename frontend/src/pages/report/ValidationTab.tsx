import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api, ApiError, CHECK_LABEL, post, toDecide, useTenantRole, type Issue, type Report, type VersionDetail } from "../../api";
import { useMe } from "../../App";
import PdfCrop from "../../components/PdfCrop";
import PdfRegion from "../../components/PdfRegion";
import { Button, SkeletonRows } from "../../components/Spinner";

interface FilterOption { value: string; label: string; count: number }
interface IssuesResp {
  run: number;
  summary: VersionDetail["validation"];
  validated_current: boolean;
  status: string;
  issues: Issue[];             // the items under the filters asked for
  // Each filter's values that have items under the other filters, with how many (the API
  // works the list and these out together, so a choice never leads to an empty list).
  options: Record<"severity" | "status" | "check" | "page" | "section", FilterOption[]>;
  totals: { rows: number; figures: number; notes: number; all_rows: number };
}

/** The review filters, per version. ReportPage fetches the list for a version's next state
 *  before showing it, and needs the same filters to fetch the same list. `severity` null means
 *  not picked yet (it then follows the version, see effectiveSeverity). */
export interface IssueFilters { severity: string | null; status: string; page: string; section: string; check: string }
const NO_FILTERS: IssueFilters = { severity: null, status: "open", page: "", section: "", check: "" };
const filtersByVersion = new Map<string, IssueFilters>();

/** Open on what blocks publishing; warnings are one filter away. Until the reviewer picks a
 *  severity, that default follows the last finished run (not a re-check that's under way),
 *  so once nothing blocks any more the notes show instead of an empty "Blocking" filter. */
export const effectiveSeverity = (f: IssueFilters, v: Pick<VersionDetail, "status" | "validation" | "open_blocking">) =>
  f.severity ?? ((v.status === "processing" ? v.validation?.blocking ?? 0 : v.open_blocking) > 0 ? "blocking" : "");

/** Decisions are refused only while the PDF itself is being re-read (that would overwrite
 *  them). During a page rebuild or re-check they're saved and the newest one wins. */
export const decisionsLocked = (v: VersionDetail) =>
  v.status === "processing" && !/^(render|validate)/.test(v.stage ?? "");

/** The review list for one state of a version. The version query fetches it before it
 *  shows a new state (see ReportPage), so the numbers and the list always change together. */
export const issuesQuery = (tenantId: string, reportId: string,
  v: Pick<VersionDetail, "id" | "status" | "schema_sha256" | "validation" | "open_blocking">,
  f: IssueFilters = filtersByVersion.get(v.id) ?? NO_FILTERS) => {
  const severity = effectiveSeverity(f, v);
  const qs = new URLSearchParams(Object.entries({ severity, status: f.status, page: f.page, section_id: f.section, check: f.check })
    .filter(([, x]) => x) as [string, string][]);
  return {
    queryKey: ["issues", v.id, v.status, v.schema_sha256, severity, f.status, f.page, f.section, f.check],
    queryFn: () => api<IssuesResp>(`/api/tenants/${tenantId}/reports/${reportId}/versions/${v.id}/issues?${qs}`),
  };
};

/** One figure can be flagged by several checks ("Needs a person" and "Independent re-reading"
 *  for the same misread value). It's one decision, so it's shown once. */
export interface IssueGroup { key: string; lead: Issue; all: Issue[] }
export function groupByFigure(items: Issue[]): IssueGroup[] {
  const out: IssueGroup[] = [];
  const byFid = new Map<string, IssueGroup>();
  const seen = new Map<string, number>();
  for (const i of items) {
    // Every re-check stores its findings under new ids. An item with no figure (a table's
    // unit, say) is keyed by what and where it is, so a tick on it survives the re-check.
    let k = i.fid && i.status === "open" ? `fig:${i.fid}` : i.fid ? `issue:${i.id}`
      : `at:${i.status}:${i.check}:${i.page ?? ""}:${i.bbox?.join(",") ?? ""}:${i.message}`;
    if (k.startsWith("at:")) {
      const n = (seen.get(k) ?? 0) + 1;
      seen.set(k, n);
      if (n > 1) k += `#${n}`;
    }
    const g = byFid.get(k);
    if (g) {
      g.all.push(i);
      if (g.lead.severity !== "blocking" && i.severity === "blocking") g.lead = i;
    } else {
      const ng = { key: k, lead: i, all: [i] };
      byFid.set(k, ng);
      out.push(ng);
    }
  }
  return out;
}

const checkNames = (g: IssueGroup) => [...new Set(g.all.map((d) => CHECK_LABEL[d.check] ?? d.check))].join(" + ");

/** Rows that read the same — same check, page and message, no value of their own (say 8 images
 *  on page 4 that aren't reproduced) — show as one row that opens to list each. Only the rows
 *  change: every count still counts the items. */
interface Alike { key: string; groups: IssueGroup[] }
function groupAlike(groups: IssueGroup[]): Alike[] {
  const out: Alike[] = [];
  const byKey = new Map<string, Alike>();
  for (const g of groups) {
    const i = g.lead;
    const k = i.figure?.raw ? `one:${g.key}`
      : `same:${checkNames(g)}|${i.page ?? ""}|${i.severity}|${i.status}|${i.resolution ?? ""}|${i.message}`;
    const a = byKey.get(k);
    if (a) a.groups.push(g);
    else { const na = { key: k, groups: [g] }; byKey.set(k, na); out.push(na); }
  }
  return out;
}

const PLURAL_VERB: Record<string, string> = { "isn't": "aren't", is: "are", "doesn't": "don't", does: "do", "hasn't": "haven't", has: "have", "wasn't": "weren't", was: "were" };
const plural = (w: string) => /(s|x|z|ch|sh)$/i.test(w) ? `${w}es` : /[^aeiou]y$/i.test(w) ? `${w.slice(0, -1)}ies` : `${w}s`;
/** One line for N rows with the same message: "An image on this page (…) isn't reproduced on the
 *  web page; …" on page 4, 8 times, reads "8 images on page 4 aren't reproduced on the web page …".
 *  A message that doesn't start that way is kept whole, after "N items on page P:". */
function alikeSummary(message: string, n: number, page: number | null | undefined): string {
  const at = page ? ` on page ${page}` : "";
  const m = message.replace(/\u2019/g, "'").match(/^(?:an?|one|this) ([a-z]+)(?: on this page)?(?: \([^)]*\))? ([a-z']+) ([^;.]+)([\s\S]*)$/i);
  const verb = m && PLURAL_VERB[m[2].toLowerCase()];
  if (m && verb) return `${n} ${plural(m[1].toLowerCase())}${at} ${verb} ${m[3].trim()}${m[4].trim().replace(/^\.$/, "") ? " …" : "."}`;
  return `${n} items${at}: ${message}`;
}

/** The review list's rows (and the notes under the tiles), with alike rows as one. */
function IssueRows({ groups, label, selectedKey, showResolution, onPick, picked, canPick, onPickBox }: {
  groups: IssueGroup[]; label: string; selectedKey?: string; showResolution?: boolean; onPick: (issueId: string) => void;
  /** Checkboxes for confirming several items at once: the keys ticked, which items may be ticked, and a toggle. */
  picked?: Set<string>; canPick?: (g: IssueGroup) => boolean; onPickBox?: (keys: string[], on: boolean) => void;
}) {
  const rows = useMemo(() => groupAlike(groups), [groups]);
  const [open, setOpen] = useState<Set<string>>(new Set());
  // The item on the right is in a combined row: open that row, so the item is seen in the list.
  const holder = rows.find((r) => r.groups.length > 1 && r.groups.some((g) => g.key === selectedKey))?.key;
  useEffect(() => { if (holder) setOpen((o) => (o.has(holder) ? o : new Set([...o, holder]))); }, [holder, selectedKey]);
  // Rows keep room for a box only when the list has one: then a row without its own box (an
  // item that can't be decided in bulk) still starts its text where the others do.
  const boxes = !!(picked && onPickBox && rows.some((r) => r.groups.some((g) => canPick?.(g))));
  const box = (gs: IssueGroup[], name: string) => {
    const ok = gs.filter((g) => canPick?.(g));
    if (!picked || !onPickBox || ok.length === 0) return null;
    const on = ok.every((g) => picked.has(g.key));
    return <input type="checkbox" className="pick-box" aria-label={`Select ${name}`} checked={on}
      onChange={() => onPickBox(ok.map((g) => g.key), !on)} />;
  };
  const row = ({ key, lead: i, all: dup }: IssueGroup) => (
    <li key={key} className={boxes ? "pickable" : undefined}>
      {box([{ key, lead: i, all: dup }], i.message)}
      <button className={`issue ${selectedKey === key ? "sel" : ""} ${i.status}`} onClick={() => onPick(i.id)}>
        <span className={`badge ${i.severity === "blocking" ? "bad" : "warn"}`}>{i.severity}</span>{" "}
        <span className="small muted">{checkNames({ key, lead: i, all: dup })}{i.page ? ` · p${i.page}` : ""}</span>
        <div className="issue-msg">{i.figure?.raw ? <code>{i.figure.raw}</code> : null} {i.message}</div>
        {showResolution && i.status === "resolved" && <div className="small ok-text">Resolved: {i.resolution}</div>}
      </button>
    </li>
  );
  return (
    <ul className="issue-list" aria-label={label}>
      {rows.map((r) => {
        if (r.groups.length === 1) return row(r.groups[0]);
        const g = r.groups[0], i = g.lead;
        const shown = open.has(r.key);
        const toggle = () => setOpen((o) => { const n = new Set(o); if (n.has(r.key)) n.delete(r.key); else n.add(r.key); return n; });
        return (
          <li key={r.key} className={`issue-alike${boxes ? " pickable" : ""}`}>
            {box(r.groups, `all ${r.groups.length} like this`)}
            <button className={`issue ${!shown && holder === r.key ? "sel" : ""} ${i.status}`} aria-expanded={shown} onClick={toggle}>
              <span className={`badge ${i.severity === "blocking" ? "bad" : "warn"}`}>{i.severity}</span>{" "}
              <span className="small muted">{checkNames(g)}{i.page ? ` · p${i.page}` : ""}</span>
              <span className="small link alike-toggle">{shown ? "Hide" : `Show each (${r.groups.length})`}</span>
              <div className="issue-msg">{alikeSummary(i.message, r.groups.length, i.page)}</div>
            </button>
            {shown && <ul className="issue-sublist">{r.groups.map(row)}</ul>}
          </li>
        );
      })}
    </ul>
  );
}

export default function ValidationTab({ tenantId, report, version, embedded = false }: { tenantId: string; report: Report; version: VersionDetail; embedded?: boolean }) {
  const me = useMe().data;
  const { isAdmin } = useTenantRole(me, tenantId);
  const qc = useQueryClient();
  const [params, setParams] = useSearchParams();
  const base = `/api/tenants/${tenantId}/reports/${report.id}/versions/${version.id}`;
  const processing = version.status === "processing";
  const [severityPick, setSeverity] = useState<string | null>(null);
  const [status, setStatus] = useState("open");
  const [page, setPage] = useState("");
  const [section, setSection] = useState("");
  const [check, setCheck] = useState("");
  const filters: IssueFilters = { severity: severityPick, status, page, section, check };
  filtersByVersion.set(version.id, filters);
  const severity = effectiveSeverity(filters, version);
  // What the last decision did, kept here so it stays on screen after the item leaves the list.
  // `last`: it was the last item to decide; that one says a re-check is running, so it goes
  // when the re-check finishes.
  const [notice, setNotice] = useState<{ text: string; last: boolean } | null>(null);
  const wasProcessing = useRef(processing);
  useEffect(() => {
    if (wasProcessing.current && !processing) setNotice((n) => (n?.last ? null : n));
    wasProcessing.current = processing;
  }, [processing]);
  // Items just decided: hidden at once, before the list comes back without them.
  const [decided, setDecided] = useState<Set<string>>(new Set());
  // The API filters the list and works out each filter's options from the same rows.
  const q = useQuery({
    ...issuesQuery(tenantId, report.id, version, filters),
    refetchInterval: processing ? 2500 : false,
    placeholderData: keepPreviousData,
  });
  const issues = useMemo(() => (q.data?.issues ?? []).filter((i) => !(i.status === "open" && decided.has(i.id))), [q.data, decided]);
  const groups = useMemo(() => groupByFigure(issues), [issues]);
  // A choice whose last item was just decided has nothing left: go back to "All" rather than
  // show an empty list (only on a fresh answer, not the previous one kept on screen meanwhile).
  useEffect(() => {
    if (!q.data || q.isPlaceholderData) return;
    const gone = (facet: "page" | "section" | "check", value: string) =>
      !!value && !(q.data.options?.[facet] ?? []).some((o) => o.value === value && o.count > 0);
    if (gone("page", page)) setPage("");
    if (gone("section", section)) setSection("");
    if (gone("check", check)) setCheck("");
  }, [q.data, q.isPlaceholderData, page, section, check]);
  // The item picked is in the address by its number in the version (?item=12), which it keeps
  // through re-checks. (An older API sends no numbers: the pick is then kept on this screen only.)
  const item = params.get("item");
  const [pickedId, setPickedId] = useState<string | null>(null);
  const selected = groups.find((g) => g.all.some((i) => (item !== null && i.no != null ? String(i.no) === item : i.id === pickedId)))
    ?? groups[0] ?? null;
  const select = (id: string) => {
    setPickedId(id);
    const no = q.data?.issues.find((i) => i.id === id)?.no;
    const n = new URLSearchParams(params);
    if (no != null) n.set("item", String(no)); else n.delete("item");
    setParams(n, { replace: true });
  };

  // Items a person can decide in bulk: a value tied to a spot in the PDF. Not a page-build
  // fault or a colleague's flag (those need their own answer), and not a completeness note
  // ("1 of 17 numbers here weren't captured") — there is no value in it to confirm. The API
  // marks these, so the list, its count and the notes follow one rule.
  const bulkable = useMemo(() => groupByFigure(issues.filter((i) => i.decidable)), [issues]);
  const [view, setView] = useState<"grid" | "list" | null>(null);
  const mode = view ?? "grid";                    // Side by side is the default

  // Notes: items that aren't a value to confirm side by side (a page's "3 of 17 numbers weren't
  // captured", a page-build fault, a colleague's flag). They're listed under the tiles.
  const notes = useMemo(() => {
    const decidable = new Set(bulkable.flatMap((g) => g.all.map((i) => i.id)));
    return groups.filter((g) => !g.all.some((i) => decidable.has(i.id)));
  }, [groups, bulkable]);
  // Each option says how many items it has; an option with none isn't offered.
  const options = (facet: "check" | "page" | "section") => (q.data?.options?.[facet] ?? [])
    .filter((o) => o.count > 0 || o.value === { check, page, section }[facet]);
  const optionLabel = (facet: "check" | "page" | "section", o: FilterOption) =>
    `${facet === "check" ? CHECK_LABEL[o.value] ?? o.label : o.label} (${o.count})`;
  // After a decision, wait for the version's new state (the version query fetches the list
  // that goes with it first): the page then goes into its re-check state all at once, instead
  // of the list dropping the item while the numbers above still look final.
  // `done` says what was decided ("Confirmed."); the notice adds how many are left.
  const refresh = async (done?: string, ids: string[] = []) => {
    const before = toDecide(version);
    if (ids.length) {
      // One at a time: open the next item (the one after this, or before it at the end).
      const at = selected ? groups.indexOf(selected) : -1;
      const nextUp = at >= 0 && selected!.all.some((i) => ids.includes(i.id)) ? groups[at + 1] ?? groups[at - 1] : undefined;
      if (nextUp) select(nextUp.lead.id);
      setDecided((d) => new Set([...d, ...ids]));
    }
    await qc.invalidateQueries({ queryKey: ["version", version.id] });
    if (done) {
      const now = qc.getQueryData<VersionDetail>(["version", version.id]);
      const left = now && now !== version ? toDecide(now) : Math.max(0, before - 1);
      const last = before > 0 && left === 0;
      setNotice({ last, text: last
        ? `That was the last one. We're re-checking the page, which takes about a minute.${embedded ? " Then choose the design." : ""}`
        : left > 0 ? `${done} ${left} left.` : done });
    }
    qc.invalidateQueries({ queryKey: ["issues", version.id] });
    qc.invalidateQueries({ queryKey: ["report", report.id] });
  };
  const starting = () => setNotice(null);

  // Confirming several at once: tick the notes (or "Select all"), then confirm them together.
  // Only what a person may decide: open, not a page-build fault, not a colleague's flag (those
  // need their own answer, and the server refuses them in bulk too).
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [bulkNote, setBulkNote] = useState("");
  const [bulkErr, setBulkErr] = useState<string | null>(null);
  useEffect(() => { setPicked(new Set()); setBulkErr(null); }, [severity, status, check, page, section, version.id]);
  const canPick = (g: IssueGroup) => isAdmin && version.published_at === null && !decisionsLocked(version)
    && g.all.some((i) => i.status === "open" && !["rendered_page", "schema", "reviewer_flag"].includes(i.check));
  const pickBox = (keys: string[], on: boolean) => setPicked((p) => {
    const n = new Set(p); keys.forEach((k) => (on ? n.add(k) : n.delete(k))); return n; });
  const bulk = useMutation({
    mutationFn: (ids: string[]) => post(`${base}/issues/resolve-bulk`, { issue_ids: ids, action: "confirm", note: bulkNote || undefined }),
    onMutate: () => { setBulkErr(null); starting(); },
    onSuccess: (_r, ids) => { const n = picked.size; setPicked(new Set()); setBulkNote("");
      return refresh(`Confirmed ${n} item${n === 1 ? "" : "s"}.`, ids); },
    onError: (e: Error) => setBulkErr(e.message),
  });
  const bulkBar = (list: IssueGroup[]) => {
    const able = list.filter(canPick);
    if (able.length === 0) return null;
    const chosen = able.filter((g) => picked.has(g.key));
    const all = chosen.length === able.length;
    const ids = chosen.flatMap((g) => g.all.filter((i) => i.status === "open" && !["rendered_page", "schema", "reviewer_flag"].includes(i.check)).map((i) => i.id));
    return (
      <div className="card bulk-bar" role="group" aria-label="Confirm several items">
        <label className="row"><input type="checkbox" className="pick-box" checked={all}
          onChange={() => pickBox(able.map((g) => g.key), !all)} /> <span>Select all ({able.length})</span></label>
        <span className="muted small">{chosen.length} selected</span>
        <input type="text" aria-label="Note for the selected items (optional, saved in the audit trail)" placeholder="Note (optional)"
          value={bulkNote} onChange={(e) => setBulkNote(e.target.value)} disabled={chosen.length === 0} />
        <Button className="primary" busy={bulk.isPending} busyLabel="Confirming" disabled={chosen.length === 0 || bulk.isPending || ids.length > 500}
          onClick={() => bulk.mutate(ids)}>Confirm selected ({chosen.length})</Button>
        {ids.length > 500 && <span className="small error">Up to 500 at a time.</span>}
        {bulkErr && <span className="small error" role="alert">{bulkErr}</span>}
      </div>
    );
  };

  // While checks run with nothing listed yet, the step's own progress card says so.
  if (processing && !q.data?.totals?.all_rows) return null;
  if (q.isPending) return <SkeletonRows label="Loading issues" />;
  if (!q.data) return <p className="error">{q.error?.message ?? "The issues couldn't be loaded."}</p>;
  const s = q.data.summary;
  const grid = mode === "grid" && bulkable.length > 0;
  const shownCount = groups.length;
  const countLabel = grid && notes.length > 0
    ? `${bulkable.length} item${bulkable.length === 1 ? "" : "s"} · ${notes.length} note${notes.length === 1 ? "" : "s"}`
    : `${shownCount} item${shownCount === 1 ? "" : "s"}`;

  return (
    <div className="stack review-stack">
      {s && !embedded && (
        <div className={`stat-row ${processing ? "is-stale" : ""}`} aria-busy={processing || undefined}>
          <div className="stat"><span className="stat-n">{processing ? "…" : s.figures_checked}</span><span className="stat-l">figures checked</span></div>
          <div className="stat"><span className="stat-n ok-text">{processing ? "…" : s.passed}</span><span className="stat-l">passed</span></div>
          <div className="stat"><span className="stat-n muted">{processing ? "…" : s.warnings}</span><span className="stat-l">warnings</span></div>
          <div className="stat"><span className={`stat-n ${s.blocking ? "error" : ""}`}>{processing ? "…" : s.blocking}</span><span className="stat-l">blocking{processing ? " · updating" : ""}</span></div>
        </div>
      )}
      {processing && !(embedded && toDecide(version) === 0) && <p className="callout info small">Rebuilding with your changes. You can keep deciding; the newest decisions are always included.</p>}
      {!embedded && s && s.blocking === 0 && version.status === "needs_review" && (
        <p className="callout ok">No blocking issues.{s.warnings > 0 ? ` The ${s.warnings} note${s.warnings === 1 ? " doesn't" : "s don't"} stop publishing. Look through ${s.warnings === 1 ? "it" : "them"} if you like.` : ""}</p>
      )}
      {q.isError && <p className="muted small" role="status">Couldn't refresh the list just now. Showing the last version while we retry.</p>}
      <div className="filters">
        <select aria-label="Severity" value={severity} onChange={(e) => setSeverity(e.target.value)}><option value="">All severities</option><option value="blocking">Blocking</option><option value="warning">Warnings</option></select>
        <select aria-label="Status" value={status} onChange={(e) => setStatus(e.target.value)}><option value="open">Open</option><option value="resolved">Resolved</option><option value="">All</option></select>
        <select aria-label="Check" value={check} onChange={(e) => setCheck(e.target.value)}><option value="">All checks</option>{options("check").map((o) => <option key={o.value} value={o.value}>{optionLabel("check", o)}</option>)}</select>
        <select aria-label="Page" value={page} onChange={(e) => setPage(e.target.value)}><option value="">All pages</option>{options("page").map((o) => <option key={o.value} value={o.value}>{optionLabel("page", o)}</option>)}</select>
        {options("section").length > 0 && (
          <select aria-label="Section" value={section} onChange={(e) => setSection(e.target.value)}><option value="">All sections</option>{options("section").map((o) => <option key={o.value} value={o.value}>{optionLabel("section", o)}</option>)}</select>
        )}
        {!(processing && shownCount === 0) && <span className="muted small">{countLabel}</span>}
        {bulkable.length > 0 && (
          <span className="seg" role="group" aria-label="Review mode">
            <button className={mode === "grid" ? "on" : ""} onClick={() => setView("grid")}>Side by side</button>
            <button className={mode === "list" ? "on" : ""} onClick={() => setView("list")}>One at a time</button>
          </span>
        )}
      </div>
      {notice && <p className={`callout ${notice.last ? "info" : "ok"}`} role="status"><strong>{notice.text}</strong></p>}
      {grid ? (
        <>
          <ReviewGrid key={`${page}|${check}|${section}|${severity}`} groups={bulkable} base={base} version={version}
            canDecide={isAdmin && version.published_at === null} onDone={refresh} onStart={starting}
            onOpen={(id) => { select(id); setView("list"); }} />
          {notes.length > 0 && (
            <>
              {bulkBar(notes)}
              <IssueRows groups={notes} label="Notes" onPick={(id) => { select(id); setView("list"); }}
                picked={picked} canPick={canPick} onPickBox={pickBox} />
            </>
          )}
        </>
      ) : groups.length === 0 ? (
        // Mid re-check an empty list only means every item here has been decided: the
        // re-check may still find something, so don't say there's nothing.
        processing ? null : <p className="muted">No issues match these filters.</p>
      ) : (
        <>
        {bulkBar(groups)}
        <div className="split issues-split">
          <IssueRows groups={groups} label="Issues" selectedKey={selected?.key} showResolution onPick={select}
            picked={picked} canPick={canPick} onPickBox={pickBox} />
          {selected && <IssueDetail key={selected.key} issue={selected.lead} also={selected.all.filter((x) => x.id !== selected.lead.id)} base={base} version={version} isAdmin={isAdmin} onDone={refresh} onStart={starting} />}
        </div>
        </>
      )}
    </div>
  );
}

/** After a decision: what was done ("Confirmed.") and the items decided. */
type OnDone = (done?: string, ids?: string[]) => Promise<void>;

function IssueDetail({ issue, also, base, version, isAdmin, onDone, onStart }: { issue: Issue; also: Issue[]; base: string; version: VersionDetail; isAdmin: boolean; onDone: OnDone; onStart: () => void }) {
  const [value, setValue] = useState(issue.figure?.raw ?? "");
  const [note, setNote] = useState("");
  const [editing, setEditing] = useState(false);
  const [flagNote, setFlagNote] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const locked = decisionsLocked(version);
  useEffect(() => { setErr(null); }, [issue.id, locked]);
  // A new attempt clears the last one's error; a decision that saves leaves no error behind.
  const act = useMutation({
    mutationFn: (body: { action: string; value?: string; note?: string }) => post(`${base}/issues/${issue.id}/resolve`, body),
    onMutate: () => { setErr(null); onStart(); },
    onSuccess: (_r, body) => {
      setEditing(false);
      return onDone(body.action === "edit" ? "Correction saved. It goes on the page when you apply your changes." : body.action === "confirm" ? "Confirmed." : "Marked as not a figure. Apply your changes to update the page.",
        // the server decides the figure's other checks' items with it (not a colleague's flag)
        issue.fid && issue.check !== "reviewer_flag" ? [issue.id, ...also.map((x) => x.id)] : [issue.id]);
    },
    onError: (e: Error) => { setErr(e.message); if (isBusy(e)) onDone(); },
  });
  const flag = useMutation({
    mutationFn: () => post(`${base}/flags`, { fid: issue.fid, section_id: issue.section_id, note: flagNote }),
    onMutate: () => { setErr(null); onStart(); },
    onSuccess: () => { setFlagNote(""); return onDone(); },
    onError: (e: Error) => setErr(e.message),
  });
  const page = version.pages.find((p) => p.page === issue.page);
  const platform = issue.check === "rendered_page" || issue.check === "schema";
  const readonly = version.published_at !== null || issue.status !== "open";

  return (
    <aside className="card sticky issue-detail" aria-label="Issue detail">
      <p className="small muted">{[issue, ...also].map((x) => CHECK_LABEL[x.check] ?? x.check).filter((v, i, a) => a.indexOf(v) === i).join(" + ")} · {issue.severity}{issue.page ? ` · page ${issue.page}` : ""}</p>
      <h2 className="issue-title">{issue.message}</h2>
      {also.length > 0 && <p className="small muted">Also flagged: {also.map((x) => x.message).filter((m) => m !== issue.message).join(" ")}</p>}
      <div className="side-by-side">
        <div>
          <div className="label">In the PDF</div>
          {page && issue.page ? (
            <PdfRegion src={`${base}/pages/${issue.page}.png?zoom=2`} pageWidth={page.width} pageHeight={page.height} bbox={issue.bbox} label={`Page ${issue.page} of the PDF`} />
          ) : <p className="muted small">Not tied to one place in the PDF.</p>}
        </div>
        <div>
          <div className="label">Extracted</div>
          <dl className="kv">
            {issue.figure && <><dt>Value</dt><dd><code className="big">{issue.figure.raw}</code></dd></>}
            {issue.expected != null && <><dt>Expected</dt><dd><code>{issue.expected}</code></dd></>}
            {issue.actual != null && <><dt>Found</dt><dd><code>{issue.actual}</code></dd></>}
            {issue.figure?.row_label && <><dt>Row</dt><dd>{issue.figure.row_label}</dd></>}
            {issue.figure?.col_label && <><dt>Column</dt><dd>{issue.figure.col_label}</dd></>}
            {issue.figure?.method && <><dt>Read by</dt><dd>{issue.figure.method === "ocr" ? "OCR" : "text layer"} · {Math.round((issue.figure.confidence ?? 1) * 100)}%</dd></>}
            {issue.figure?.edited && <><dt>Edited</dt><dd>originally <code>{issue.figure.edited.original_raw}</code></dd></>}
          </dl>
        </div>
      </div>
      {err && <p className="error" role="alert">{err}</p>}
      {platform && <p className="callout bad small">This is a problem with the generated page, not with a figure, so it can't be waived. Re-run the page build; if it persists, contact support.</p>}
      {!readonly && !platform && isAdmin && (
        <div className="actions">
          <label className="field"><span className="label">Note (optional, saved in the audit trail)</span><input value={note} onChange={(e) => setNote(e.target.value)} /></label>
          {editing && issue.fid ? (
            <form className="inline-form" onSubmit={(e) => { e.preventDefault(); act.mutate({ action: "edit", value, note }); }}>
              <input aria-label="Corrected value exactly as printed" value={value} onChange={(e) => setValue(e.target.value)} autoFocus />
              <Button className="primary" busy={act.isPending} disabled={locked} busyLabel="Saving the value">Save value</Button>
              <button type="button" className="link" onClick={() => setEditing(false)}>Cancel</button>
            </form>
          ) : (
            <div className="btn-row">
              <Button className="primary" busy={act.isPending && act.variables?.action === "confirm"} disabled={act.isPending || locked} busyLabel="Confirming" onClick={() => act.mutate({ action: "confirm", note })}>Confirm correct</Button>
              {issue.fid && <button className="secondary" disabled={act.isPending || locked} onClick={() => setEditing(true)}>Edit value</button>}
              {issue.fid && <Button className="secondary" busy={act.isPending && act.variables?.action === "not_a_figure"} disabled={act.isPending || locked} busyLabel="Saving" onClick={() => act.mutate({ action: "not_a_figure", note })}>Mark as not a figure</Button>}
            </div>
          )}
          {locked && <p className="muted small">Re-reading the PDF. These unlock automatically when it finishes.</p>}
          <p className="muted small">Every action is logged with your name, the time and the old and new value, and the checks run again.</p>
        </div>
      )}
      {!readonly && !isAdmin && (
        <form className="actions" onSubmit={(e) => { e.preventDefault(); flag.mutate(); }}>
          <label className="field"><span className="label">Flag this for an admin</span><input required minLength={3} value={flagNote} onChange={(e) => setFlagNote(e.target.value)} placeholder="What looks wrong?" /></label>
          <Button className="secondary" busy={flag.isPending} busyLabel="Sending the flag">Flag issue</Button>
        </form>
      )}
    </aside>
  );
}

const GRID_BATCH = 60;

// The server refuses decisions while the PDF is being re-read (409). The page's copy of the
// version can be a moment behind, so fetch it again: the page then shows the progress and
// polls until the decision can be made.
const isBusy = (e: Error) => e instanceof ApiError && e.status === 409 && /processing/i.test(e.message);

type BulkAction = "confirm" | "not_a_figure";

/** Every flagged value on screen at once, each as a crop of the PDF next to what was read.
 * Nothing starts ticked: the reviewer ticks the values they've checked (or the junk that
 * isn't a figure) and decides those in one step — logged per figure, re-checked once. */
function ReviewGrid({ groups, base, version, canDecide, onDone, onStart, onOpen }: {
  groups: IssueGroup[]; base: string; version: VersionDetail; canDecide: boolean; onDone: OnDone; onStart: () => void; onOpen: (issueId: string) => void;
}) {
  const shown = groups.slice(0, GRID_BATCH);
  const [on, setOn] = useState<Set<string>>(new Set());
  const [asking, setAsking] = useState<BulkAction | null>(null);
  // `one`: a single tile's own Confirm (no extra question); otherwise the ticked tiles.
  const [err, setErr] = useState<string | null>(null);
  const locked = decisionsLocked(version);
  useEffect(() => { setErr(null); }, [locked]);
  const picked = shown.filter((g) => on.has(g.key));
  const toggle = (k: string) => { setAsking(null); setOn((o) => { const n = new Set(o); if (n.has(k)) n.delete(k); else n.add(k); return n; }); };
  const openIds = (gs: IssueGroup[]) => gs.flatMap((g) => g.all.filter((i) => i.status === "open").map((i) => i.id));
  const bulk = useMutation({
    mutationFn: ({ action, items }: { action: BulkAction; items: IssueGroup[]; one?: boolean }) =>
      post(`${base}/issues/resolve-bulk`, { issue_ids: openIds(items), action }),
    onMutate: () => { setErr(null); onStart(); },
    onSuccess: (_r, { action, items, one }) => {
      const n = items.length;
      const keys = new Set(items.map((g) => g.key));
      setOn((o) => new Set([...o].filter((k) => !keys.has(k)))); setAsking(null);
      // shown above the list, so it stays when these were the last tiles here
      return onDone(one ? "Confirmed." : `${n} value${n === 1 ? "" : "s"} ${action === "confirm" ? "confirmed" : "marked as not figures"}.`, openIds(items));
    },
    onError: (e: Error) => { setErr(e.message); setAsking(null); if (isBusy(e)) onDone(); },
  });
  const pageOf = (n: number) => version.pages.find((p) => p.page === n);
  const ask = (action: BulkAction) => { setErr(null); onStart(); setAsking(action); };
  const disabled = !picked.length || bulk.isPending || locked;
  const bulkBusy = (action: BulkAction) => bulk.isPending && !bulk.variables?.one && bulk.variables?.action === action;

  return (
    <div className="stack">
      <div className="review-bar">
        <span><strong>{picked.length}</strong> of {shown.length} selected{groups.length > shown.length ? ` · showing the first ${shown.length} of ${groups.length}. Pick a page above to work through the rest.` : ""}</span>
        <span className="btn-row">
          <button className="link" onClick={() => { setAsking(null); setOn(new Set(shown.map((g) => g.key))); }}>Select all</button>
          <button className="link" onClick={() => { setAsking(null); setOn(new Set()); }}>Select none</button>
          {canDecide && <Button className="secondary" disabled={disabled} busy={bulkBusy("not_a_figure")} busyLabel="Saving" onClick={() => ask("not_a_figure")}>
            {picked.length ? `Not figures (${picked.length})` : "Not figures"}</Button>}
          {canDecide && <Button className="primary" disabled={disabled} busy={bulkBusy("confirm")} busyLabel="Saving" onClick={() => ask("confirm")}>
            Confirm selected ({picked.length})</Button>}
        </span>
      </div>
      {asking && picked.length > 0 && (
        <div className={`callout ${asking === "confirm" ? "info" : "warn"} row`} role="alertdialog" aria-label="Confirm bulk decision" style={{ gap: 12, justifyContent: "space-between", flexWrap: "wrap" }}>
          <span>{asking === "confirm"
            ? <>Confirm that these <strong>{picked.length}</strong> value{picked.length === 1 ? "" : "s"} match the PDF exactly? Each one is logged under your name.</>
            : <>Mark these <strong>{picked.length}</strong> item{picked.length === 1 ? "" : "s"} as not figures (logos, icons, page numbers, chart ticks)? They'll be left out of the checks. Each one is logged under your name.</>}</span>
          <span className="btn-row">
            <button type="button" className="secondary" onClick={() => setAsking(null)}>Cancel</button>
            <Button className="primary" busy={bulk.isPending} busyLabel="Saving" disabled={bulk.isPending || locked} onClick={() => bulk.mutate({ action: asking, items: picked })}>
              {asking === "confirm" ? `Yes, confirm ${picked.length}` : `Yes, mark ${picked.length} as not figures`}
            </Button>
          </span>
        </div>
      )}
      {err && <p className="error" role="alert">{err}</p>}
      {canDecide && locked && <p className="muted small">Re-reading the PDF. The buttons unlock automatically when it finishes.</p>}
      <p className="muted small">If a value matches the highlighted spot in the PDF, click Confirm. To do several at once, tick them and choose Confirm selected. Tick logos, icons, page numbers or chart ticks and choose “Not figures”. Anything that's misread: open it to correct it.</p>
      <ul className="review-grid" aria-label="Values to review">
        {shown.map((g) => {
          const i = g.lead;
          const pg = i.page ? pageOf(i.page) : undefined;
          const sel = on.has(g.key);
          const labels = [...new Set(g.all.map((x) => CHECK_LABEL[x.check] ?? x.check))].join(" + ");
          return (
            <li key={g.key} className={`review-tile ${sel ? "on" : ""} ${i.severity}`}>
              <label>
                <input type="checkbox" checked={sel} onChange={() => toggle(g.key)} disabled={!canDecide} />
                <span className="small muted">p{i.page} · {labels}</span>
              </label>
              {pg && i.bbox && <PdfCrop src={`${base}/pages/${i.page}.png?zoom=2`} pageWidth={pg.width} pageHeight={pg.height} bbox={i.bbox} label={`Page ${i.page}`} />}
              <div className="review-read">
                <span className="muted small">Read</span> <code className="big">{i.figure?.raw ?? i.expected ?? "–"}</code>
                {i.actual && i.actual !== i.figure?.raw && <span className="small muted"> · re-read: <code>{i.actual}</code></span>}
                {i.figure?.method === "ocr" && <span className="small muted"> · OCR {Math.round((i.figure.confidence ?? 1) * 100)}%</span>}
              </div>
              {canDecide && (
                <span className="btn-row" style={{ justifyContent: "space-between" }}>
                  <Button className="primary" disabled={bulk.isPending || locked} busy={bulk.isPending && !!bulk.variables?.one && bulk.variables.items[0]?.key === g.key}
                    busyLabel="Confirming" onClick={() => { setAsking(null); bulk.mutate({ action: "confirm", items: [g], one: true }); }}>Confirm</Button>
                  <button type="button" className="link small" onClick={() => onOpen(i.id)}>Open to correct</button>
                </span>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
