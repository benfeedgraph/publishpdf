import { useQuery } from "@tanstack/react-query";
import { DESIGN_SOURCE_LABEL, designSourceOf, type Issue, type Report, type VersionDetail } from "../../api";
import { groupByFigure, issuesQuery } from "./ValidationTab";

/** Checks that read a figure a second way: an open warning from one of them, with two
 *  different readings, is a disagreement someone should look at before approving. */
const SECOND_READING_CHECKS = new Set(["re_extraction", "second_parser", "low_confidence"]);
const SHOW_AT_MOST = 5;

/** The two readings of a flagged figure (what we read, what the other reading found), or null
 *  when the item doesn't carry two different values. */
function readings(i: Issue): { read: string; other: string } | null {
  const read = i.figure?.raw ?? i.expected;
  const other = [i.actual, i.expected].find((x) => x && x !== read);
  return read && other ? { read, other } : null;
}

/** Step 4: what is being approved, said next to the Approve and publish button. Information
 *  only: it never changes whether publishing is allowed. */
export default function ApprovalSummary({ tenantId, report, version, onGo, previewUrl }: {
  tenantId: string; report: Report; version: VersionDetail;
  onGo?: (step: "review", tab?: string) => void; previewUrl: string;
}) {
  const h = version.headline;
  const s = version.validation;
  // The open warnings, in the same list (and query) the review tabs use.
  const warnings = useQuery({
    ...issuesQuery(tenantId, report.id, version, { severity: "warning", status: "open", page: "", section: "", check: "" }),
    enabled: !!s,
  });
  const disagree = groupByFigure((warnings.data?.issues ?? []).filter((i) =>
    i.status === "open" && i.severity === "warning" && !!i.fid && !!i.figure && SECOND_READING_CHECKS.has(i.check)))
    .map((g) => ({ g, r: g.all.map(readings).find(Boolean) ?? null }))
    .filter((x): x is { g: typeof x.g; r: { read: string; other: string } } => !!x.r);

  const total = h?.figures ?? s?.figures_checked ?? null;
  // the same numbers Step 1's headline shows: passed every check, and still to decide
  const verified = h ? h.passed : s?.passed ?? null;
  const toDecide = h ? (h.to_decide ?? h.need_attention) : 0;
  const openWarnings = h ? h.notes + h.other_notes : warnings.data ? groupByFigure(warnings.data.issues).length : s?.warnings ?? 0;
  const seeIssues = onGo && <button type="button" className="link" onClick={() => onGo("review", "issues")}>See them</button>;
  const said = (x: string) => (x.startsWith("(") && x.endsWith(")") ? `: ${x.slice(1, -1)}` : ` “${x}”`);

  return (
    <section className={`approve-summary ${disagree.length ? "has-disagreement" : ""}`} aria-label="What you're approving">
      <h3>What you're approving</h3>
      {disagree.length > 0 && (
        <div className="approve-disagree" role="note">
          <strong>Check before publishing:</strong>
          <ul>
            {disagree.slice(0, SHOW_AT_MOST).map(({ g, r }) => (
              <li key={g.key}>{g.lead.page ? `page ${g.lead.page}` : "a figure"} — read “{r.read}”, second reading{said(r.other)}</li>
            ))}
          </ul>
          {disagree.length > SHOW_AT_MOST && <p className="small">And {disagree.length - SHOW_AT_MOST} more. {seeIssues}</p>}
          <p className="small muted">Two readings of these figures don't match. They don't stop publishing, but look at them first.</p>
        </div>
      )}
      <dl className="approve-facts">
        <dt>Version</dt><dd>Version {version.version_no}</dd>
        {total !== null && verified !== null && <><dt>Figures</dt><dd>{verified.toLocaleString()} of {total.toLocaleString()} figures passed every check{toDecide ? ` · ${toDecide.toLocaleString()} still need your decision` : ""}</dd></>}
        <dt>Warnings</dt>
        <dd>{openWarnings ? <>{openWarnings} open warning{openWarnings === 1 ? "" : "s"}{seeIssues && <> · {seeIssues}</>}</> : "No open warnings"}</dd>
        <dt>Design</dt><dd>{DESIGN_SOURCE_LABEL[designSourceOf(version, report)]}</dd>
      </dl>
      <p className="small" style={{ margin: 0 }}>
        {onGo ? <button type="button" className="link" onClick={() => onGo("review", "page")}>Preview the page</button>
          : <a href={previewUrl} target="_blank" rel="noreferrer">Preview the page</a>}
      </p>
    </section>
  );
}
