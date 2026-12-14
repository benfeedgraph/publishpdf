import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, formatDateTime } from "../api";
import {
  actionCategory, actionLabel, actionTone, changes, summary, toCsv, type AuditEntry,
} from "../auditFormat";
import { SkeletonRows } from "../components/Spinner";
import { useTenantId } from "../workspace";

function Payload({ value }: { value: Record<string, unknown> | null }) {
  const [open, setOpen] = useState(false);
  if (!value) return null;
  return (
    <div className={`payload ${open ? "open" : ""}`}>
      <button type="button" className="link" onClick={() => setOpen((v) => !v)}>{open ? "Hide details" : "Details"}</button>
      {open && <pre>{JSON.stringify(value, null, 2)}</pre>}
    </div>
  );
}

/** What changed: each field's old value (red, struck through) → new value (green). */
function Changes({ entry }: { entry: AuditEntry }) {
  const [all, setAll] = useState(false);
  if (!entry.before) return <Payload value={entry.after} />;
  const list = changes(entry);
  if (!list.length) return <span className="muted small">No change</span>;
  const shown = all ? list : list.slice(0, 3);
  return (
    <ul className="audit-changes">
      {shown.map((c) => (
        <li key={c.field}>
          <span className="audit-field">{c.field}</span>
          {c.before !== undefined && <span className="audit-old" title={c.before}>{c.before}</span>}
          {c.before !== undefined && c.after !== undefined && <span className="audit-arrow" aria-label="changed to">→</span>}
          {c.after !== undefined && <span className="audit-new" title={c.after}>{c.after}</span>}
        </li>
      ))}
      {list.length > 3 && (
        <li><button type="button" className="link small" onClick={() => setAll((v) => !v)}>
          {all ? "Show less" : `${list.length - 3} more`}</button></li>
      )}
    </ul>
  );
}

function download(entries: AuditEntry[]) {
  const url = URL.createObjectURL(new Blob([toCsv(entries)], { type: "text/csv" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = `audit-log-${new Date().toISOString().slice(0, 10)}.csv`;
  a.click();
  URL.revokeObjectURL(url);
}

export default function AuditLog() {
  const tenantId = useTenantId();
  const q = useQuery({
    queryKey: ["audit", tenantId],
    queryFn: () => api<{ entries: AuditEntry[] }>(`/api/tenants/${tenantId}/audit?limit=200`),
  });
  const [category, setCategory] = useState("");
  const [who, setWho] = useState("");
  const [search, setSearch] = useState("");
  const entries = q.data?.entries ?? [];
  const categories = useMemo(() => [...new Set(entries.map((e) => actionCategory(e.action)))].sort(), [entries]);
  const people = useMemo(() => [...new Set(entries.map((e) => e.actor ?? "System"))].sort(), [entries]);
  const shown = useMemo(() => {
    const needle = search.trim().toLowerCase();
    return entries.filter((e) => (!category || actionCategory(e.action) === category)
      && (!who || (e.actor ?? "System") === who)
      && (!needle || [e.action, actionLabel(e.action), e.actor ?? "System", summary(e), JSON.stringify(e.before ?? ""),
        JSON.stringify(e.after ?? "")].some((t) => t.toLowerCase().includes(needle))));
  }, [entries, category, who, search]);

  return (
    <>
      <div className="toolbar audit-head">
        <h1>Audit log</h1>
        {entries.length > 0 && <button type="button" className="secondary" onClick={() => download(shown)}>Export CSV</button>}
      </div>
      <p className="muted">Every upload, figure edit, approval, publish, and team, domain and analytics change. Entries can't be edited or deleted.</p>
      {q.isPending && <SkeletonRows rows={8} label="Loading the audit log" />}
      {q.isError && <p className="error">{q.error.message}</p>}
      {q.data && entries.length === 0 && <p className="muted">No activity yet.</p>}
      {entries.length > 0 && (
        <>
          <div className="toolbar audit-filters">
            <select value={category} onChange={(e) => setCategory(e.target.value)} aria-label="Filter by action">
              <option value="">All actions</option>
              {categories.map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
            <select value={who} onChange={(e) => setWho(e.target.value)} aria-label="Filter by person">
              <option value="">Everyone</option>
              {people.map((p) => <option key={p} value={p}>{p}</option>)}
            </select>
            <input type="search" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search audit entries"
              aria-label="Search audit entries" />
          </div>
          {shown.length === 0 && <p className="muted">No entries match these filters.</p>}
          {shown.length > 0 && (
            <div className="table-scroll">
              <table className="audit">
                <thead>
                  <tr>
                    <th scope="col">When</th>
                    <th scope="col">Who</th>
                    <th scope="col">Action</th>
                    <th scope="col">Summary</th>
                    <th scope="col">Changes (before → after)</th>
                  </tr>
                </thead>
                <tbody>
                  {shown.map((e) => (
                    <tr key={e.id}>
                      <td className="nowrap">{formatDateTime(e.at)}</td>
                      <td className="wrap">
                        <span className="audit-who">
                          <span className={`audit-avatar${e.actor ? "" : " system"}`} aria-hidden="true">{(e.actor ?? "S").charAt(0).toUpperCase()}</span>
                          {e.actor ?? <span className="muted">System</span>}
                        </span>
                      </td>
                      <td><span className={`badge ${actionTone(e.action)}`} title={e.action}>{actionLabel(e.action)}</span></td>
                      <td className="wrap small">{summary(e)}</td>
                      <td><Changes entry={e} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </>
  );
}
