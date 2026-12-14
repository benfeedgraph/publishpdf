import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type FormEvent } from "react";
import { api, put, useTenantRole } from "../api";
import { useMe } from "../App";
import { Button, SkeletonRows, Spinner } from "../components/Spinner";
import { useTenantId } from "../workspace";

const GA4_ID = /^G-[A-Z0-9]{10}$/;

interface Stats {
  days: number;
  reports: { report_id: string; label: string; views: number; crawlers: Record<string, number> }[];
  daily: { day: string; views: number; crawler_visits: number }[];
}

export default function Analytics() {
  const tenantId = useTenantId();
  const me = useMe().data;
  const { isAdmin } = useTenantRole(me, tenantId);
  const qc = useQueryClient();
  const settings = useQuery({ queryKey: ["settings", tenantId], queryFn: () => api<{ ga4_measurement_id: string | null; consent_banner_enabled: boolean }>(`/api/tenants/${tenantId}/settings`) });
  const [days, setDays] = useState(30);
  const stats = useQuery({ queryKey: ["stats", tenantId, days], queryFn: () => api<Stats>(`/api/tenants/${tenantId}/analytics/stats?days=${days}`) });
  const [gid, setGid] = useState("");
  const [banner, setBanner] = useState(true);
  const [ack, setAck] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  useEffect(() => { if (settings.data) { setGid(settings.data.ga4_measurement_id ?? ""); setBanner(settings.data.consent_banner_enabled); } }, [settings.data]);
  const save = useMutation({
    mutationFn: () => put(`/api/tenants/${tenantId}/analytics`, { ga4_measurement_id: gid || null, consent_banner_enabled: banner, consent_banner_off_ack: banner ? null : ack }),
    onSuccess: () => { setMsg("Saved. Your published pages use this from the next visit."); qc.invalidateQueries({ queryKey: ["settings", tenantId] }); },
    onError: (e: Error) => setMsg(e.message),
  });
  // A GA4 web stream's Measurement ID: "G-" and exactly 10 letters or digits (the server checks the same).
  const gidBad = !!gid.trim() && !GA4_ID.test(gid.trim());
  function submit(e: FormEvent) { e.preventDefault(); if (!gidBad) save.mutate(); }

  const maxDay = Math.max(1, ...(stats.data?.daily.map((d) => d.views + d.crawler_visits) ?? [1]));
  const crawlers = new Map<string, number>();
  stats.data?.reports.forEach((r) => Object.entries(r.crawlers).forEach(([k, n]) => crawlers.set(k, (crawlers.get(k) ?? 0) + n)));

  return (
    <>
      <h1>Analytics</h1>
      <p className="muted analytics-intro">
        Track who reads <strong className="ink">your published report site</strong>: the pages your investors and readers visit
        . This is your own tracking, for your site only. It has nothing to do with PublishPDF's
        website or this dashboard.
      </p>
      <form className="card stack" onSubmit={submit}>
        <h2>Connect your Google Analytics</h2>
        <ol className="analytics-steps small">
          <li>In <strong>your</strong> Google Analytics account, open Admin → Data streams and add a Web stream for your report site's address.</li>
          <li>Copy that stream's <strong>Measurement ID</strong> (it starts with <code>G-</code>) and paste it below.</li>
          <li>Save. Every page of your published reports sends visits to your GA property from the next visit on, so the numbers show up in
            your own Google Analytics reports.</li>
        </ol>
        <p className="muted small">Your ID is added only to your published report pages, never to this dashboard, PublishPDF's website or
          anyone else's site. Without an ID, the visit counts below still work.</p>
        <label className="field"><span className="label">Your GA4 Measurement ID</span><input value={gid} disabled={!isAdmin} onChange={(e) => setGid(e.target.value.toUpperCase().trim())} placeholder="G-XXXXXXXXXX"
          aria-invalid={gidBad || undefined} aria-describedby="ga4-note" />
          {gidBad && <span className="error small" id="ga4-note" role="alert">A Measurement ID is G- followed by 10 letters or digits, like G-AB12CD34EF. Copy it from GA4 Admin → Data streams.</span>}</label>
        <label className="check"><input type="checkbox" checked={banner} disabled={!isAdmin} onChange={(e) => setBanner(e.target.checked)} /> Show a cookie consent banner (analytics load only after a visitor accepts)</label>
        {!banner && (
          <label className="field"><span className="label">Why no banner? (recorded in the audit log)</span>
            <input required value={ack} onChange={(e) => setAck(e.target.value)} placeholder="e.g. Legal confirmed another lawful basis for our markets" /></label>
        )}
        {isAdmin && <div><Button className="primary" busy={save.isPending} busyLabel="Saving" disabled={gidBad}>Save</Button></div>}
        {msg && <p className="small" role="status">{msg}</p>}
      </form>

      <div className="card">
        <div className="toolbar">
          <h2>Visits to your report site</h2>
          <select value={days} onChange={(e) => setDays(Number(e.target.value))} aria-label="Period"><option value={7}>Last 7 days</option><option value={30}>Last 30 days</option><option value={90}>Last 90 days</option></select>
          {stats.isFetching && !stats.isPending && <Spinner label="Updating" />}
        </div>
        {stats.isPending && <SkeletonRows label="Loading visits" />}
        {stats.isError && <p className="error">{stats.error.message}</p>}
        <p className="muted small" style={{ margin: "0 0 10px" }}>Counted by PublishPDF's servers as pages of your published reports are served:
          no cookies and no Google Analytics needed. Your GA reports may differ, since they count only visitors who accept cookies.</p>
        {stats.data && stats.data.daily.length === 0 && <p className="muted">No visits yet. Publish a report and share its link.</p>}
        {stats.data && stats.data.daily.length > 0 && (
          <>
            <div className="bars" role="img" aria-label="Daily visits: people and crawlers">
              {stats.data.daily.map((d) => (
                <div key={d.day} className="bar" title={`${d.day}: ${d.views} people, ${d.crawler_visits} crawler visits`}>
                  <span className="b-bot" style={{ height: `${(d.crawler_visits / maxDay) * 100}%` }} />
                  <span className="b-human" style={{ height: `${(d.views / maxDay) * 100}%` }} />
                </div>
              ))}
            </div>
            <p className="legend small"><i className="b-human" /> people <i className="b-bot" /> AI and search crawlers</p>
            <h3>By report</h3>
            <table>
              <thead><tr><th scope="col">Report</th><th scope="col">Page views</th><th scope="col">Crawler visits</th></tr></thead>
              <tbody>
                {stats.data.reports.map((r) => (
                  <tr key={r.report_id}><td>{r.label}</td><td>{r.views}</td>
                    <td className="small">{Object.entries(r.crawlers).sort((a, b) => b[1] - a[1]).map(([k, n]) => `${k} ${n}`).join(" · ") || "–"}</td></tr>
                ))}
              </tbody>
            </table>
            <h3>By crawler</h3>
            <table>
              <thead><tr><th scope="col">Crawler</th><th scope="col">Visits</th></tr></thead>
              <tbody>{[...crawlers.entries()].sort((a, b) => b[1] - a[1]).map(([k, n]) => <tr key={k}><td>{k}</td><td>{n}</td></tr>)}</tbody>
            </table>
          </>
        )}
      </div>
    </>
  );
}
