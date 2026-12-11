import { useQuery } from "@tanstack/react-query";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { CREDITS_PER_PAGE, pagesFor } from "../allowance";
import { api } from "../api";
import type { PlanState } from "../pages/Credits";
import { IconCalendar, IconDownload } from "./Icons";
import { SkeletonRows } from "./Spinner";
import { ReportLink } from "../workspace";

interface Amounts { credits: number; credits_exact: number; usd: number; requests: number; tokens: number }
interface Group extends Amounts { key: string; label: string; report_id: string | null }
interface UsageRange {
  from: string; to: string; days: number; group: GroupBy; credit_usd: number;
  totals: Amounts & { failed: number; input_tokens: number; output_tokens: number };
  previous: Amounts & { from: string; to: string };
  groups: Group[];
  series: (Amounts & { date: string; by: Record<string, Amounts> })[];
}
interface RequestRow {
  at: string; feature: string; label: string; model: string; input_tokens: number; output_tokens: number; usd: number;
  credits: number; ok: boolean; report: string | null; report_id: string | null; version_no: number | null;
}
interface RequestLog {
  total: number; page: number; page_size: number; rows: RequestRow[];
  options: { features: { key: string; label: string }[]; reports: { key: string; label: string }[]; models: string[] };
}

type Metric = "credits" | "usd" | "requests" | "tokens";
type GroupBy = "feature" | "report" | "model";
type Filters = { feature: string; report: string; model: string; status: string };

// "credits" is kept in AI credits and shown as pages (../allowance.ts).
const METRICS: { key: Metric; label: string }[] = [
  { key: "credits", label: "Pages" }, { key: "usd", label: "Cost" }, { key: "requests", label: "Requests" }, { key: "tokens", label: "Tokens" },
];
const GROUP_LABEL: Record<GroupBy, string> = { feature: "Feature", report: "PDF", model: "Model" };
const NO_FILTERS: Filters = { feature: "", report: "", model: "", status: "" };

const DAY = 86_400_000;
const iso = (d: Date) => d.toISOString().slice(0, 10);
const parse = (s: string) => new Date(`${s}T00:00:00Z`);
const shortDay = (s: string) => parse(s).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
const longDay = (s: string) => parse(s).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
const monthName = (s: string, year = true) =>
  parse(s).toLocaleDateString("en-GB", { month: "long", ...(year ? { year: "numeric" } : {}), timeZone: "UTC" });
/** "6 Nov – 5 Dec 2026"; the year is written once when both ends share it. */
const rangeText = (a: string, b: string) => `${a.slice(0, 4) === b.slice(0, 4) ? shortDay(a) : longDay(a)} – ${longDay(b)}`;
const compact = new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 });
const usd2 = (n: number) => `$${n.toFixed(2)}`;
const usdFine = (n: number) => `$${n.toFixed(n < 1 ? 4 : 2)}`;
const reqTime = (at: string) => new Date(at).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone: "UTC" });

/** A metric's value as shown on totals, tiles and group rows. */
function total(m: Metric, a: Amounts): string {
  return m === "credits" ? Math.round(a.credits / CREDITS_PER_PAGE).toLocaleString() : m === "usd" ? usd2(a.usd) : m === "requests" ? a.requests.toLocaleString() : compact.format(a.tokens);
}
/** The exact value plotted for a day. */
const plotted = (m: Metric, a: Amounts) => (m === "credits" ? a.credits_exact / CREDITS_PER_PAGE : m === "usd" ? a.usd : m === "requests" ? a.requests : a.tokens);
function exact(m: Metric, n: number): string {
  return m === "credits" ? n.toFixed(2) : m === "usd" ? usdFine(n) : m === "requests" ? n.toLocaleString() : compact.format(n);
}

/** Group colours: the first four groups in fixed order, then "not tied to a report" and "other". */
const colourOf = (groups: Group[]) => {
  const map: Record<string, string> = {};
  let i = 0;
  for (const g of groups) map[g.key] = g.key === "none" ? "var(--series-none)" : g.key === "other" ? "var(--series-other)" : `var(--series-${++i})`;
  return map;
};

type Preset = { key: string; label: string; from: string; to: string };
function presets(today: Date) {
  const t = iso(today);
  const back = (n: number) => iso(new Date(today.getTime() - n * DAY));
  const quick: Preset[] = [
    { key: "mtd", label: "Month to date", from: `${t.slice(0, 7)}-01`, to: t },
    { key: "7", label: "Last 7 days", from: back(6), to: t },
    { key: "30", label: "Last 30 days", from: back(29), to: t },
    { key: "90", label: "Last 90 days", from: back(89), to: t },
  ];
  const months: Preset[] = [];
  for (let k = 1; k <= 6; k++) {
    const first = new Date(Date.UTC(today.getUTCFullYear(), today.getUTCMonth() - k, 1));
    const last = new Date(Date.UTC(today.getUTCFullYear(), today.getUTCMonth() - k + 1, 0));
    months.push({ key: `m${iso(first).slice(0, 7)}`, label: monthName(iso(first)), from: iso(first), to: iso(last) });
  }
  return { quick, months };
}

/** Usage over a date range: totals, a per-day chart, the monthly limit, a split by feature/report/model and every request. */
export default function Usage({ tenantId, plan }: { tenantId: string; plan: PlanState | undefined }) {
  const base = `/api/tenants/${tenantId}/ai-usage`;
  const today = useMemo(() => new Date(), []);
  const { quick, months } = useMemo(() => presets(today), [today]);
  const [range, setRange] = useState<Preset>(quick[2]);
  const [metric, setMetric] = useState<Metric>("credits");
  const [group, setGroup] = useState<GroupBy>("feature");
  const span = `from=${range.from}&to=${range.to}`;
  const q = useQuery({
    queryKey: ["ai-range", tenantId, range.from, range.to, group],
    queryFn: () => api<UsageRange>(`${base}/range?${span}&group=${group}`), placeholderData: (p) => p,
  });
  const u = q.data;
  return (
    <section className="usage" aria-labelledby="usage-h">
      <div className="usage-head">
        <div>
          <h2 id="usage-h">Usage</h2>
          <p className="muted small" style={{ margin: 0 }}>AI requests in this workspace · dates in UTC</p>
        </div>
        <div className="btn-row">
          <RangePicker range={range} quick={quick} months={months} today={iso(today)} onPick={setRange} />
          <a className="button secondary" href={`${base}/range.csv?${span}&group=${group}`} download><IconDownload /> Export</a>
        </div>
      </div>
      {q.isError ? <div className="card"><p className="error small">{q.error.message}</p></div> : (
        <div className="usage-grid">
          <div className="card usage-main">
            {!u ? <SkeletonRows rows={6} label="Loading usage" /> : <Overview u={u} metric={metric} setMetric={setMetric} group={group} setGroup={setGroup} />}
          </div>
          <div className="usage-side">
            <MonthlyLimit plan={plan} />
            <div className="card">
              {!u ? <SkeletonRows rows={4} label="Loading usage" /> : <ByGroup u={u} metric={metric} tenantId={tenantId} />}
            </div>
          </div>
        </div>
      )}
      <Activity tenantId={tenantId} from={range.from} to={range.to} />
    </section>
  );
}

function RangePicker({ range, quick, months, today, onPick }: {
  range: Preset; quick: Preset[]; months: Preset[]; today: string; onPick: (p: Preset) => void;
}) {
  const [open, setOpen] = useState(false);
  const [from, setFrom] = useState(range.from);
  const [to, setTo] = useState(range.to);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("mousedown", away); document.removeEventListener("keydown", esc); };
  }, [open]);
  const pick = (p: Preset) => { onPick(p); setFrom(p.from); setTo(p.to); setOpen(false); };
  const customOk = from && to && from <= to;
  return (
    <div className="range-picker" ref={box}>
      <button type="button" className="secondary range-btn" aria-expanded={open} aria-haspopup="dialog" onClick={() => setOpen(!open)}>
        <IconCalendar /> <span>{range.label}</span> <span className="muted range-dates">{rangeText(range.from, range.to)}</span> <span aria-hidden>▾</span>
      </button>
      {open && (
        <div className="range-pop" role="dialog" aria-label="Date range">
          {quick.map((p) => <button type="button" key={p.key} className={p.key === range.key ? "on" : ""} onClick={() => pick(p)}>{p.label}</button>)}
          <div className="eyebrow">Months</div>
          {months.map((p) => <button type="button" key={p.key} className={p.key === range.key ? "on" : ""} onClick={() => pick(p)}>{p.label}</button>)}
          <div className="eyebrow">Custom (UTC)</div>
          <div className="range-custom">
            <label className="small">From<input type="date" value={from} max={to || today} onChange={(e) => setFrom(e.target.value)} /></label>
            <label className="small">To<input type="date" value={to} min={from} max={today} onChange={(e) => setTo(e.target.value)} /></label>
          </div>
          <button type="button" className="primary" disabled={!customOk}
            onClick={() => pick({ key: "custom", label: "Custom", from, to })}>Apply</button>
        </div>
      )}
    </div>
  );
}

function Overview({ u, metric, setMetric, group, setGroup }: {
  u: UsageRange; metric: Metric; setMetric: (m: Metric) => void; group: GroupBy; setGroup: (g: GroupBy) => void;
}) {
  const name = METRICS.find((m) => m.key === metric)!.label;
  const now = plotted(metric, u.totals);
  const before = plotted(metric, u.previous);
  const change = before > 0 ? Math.round(((now - before) / before) * 100) : null;
  const mono = metric === "usd" || metric === "tokens";
  return (
    <>
      <div className="eyebrow">{name} · {rangeText(u.from, u.to)}</div>
      <div className={`usage-big${mono ? " mono" : ""}`}>{total(metric, u.totals)}</div>
      <p className="small muted usage-change">
        {change !== null && <strong className="accent-text">{change >= 0 ? "▲" : "▼"} {Math.abs(change)}%</strong>}
        {change !== null ? " vs " : "vs "}{rangeText(u.previous.from, u.previous.to)} ({total(metric, u.previous)})
        {u.totals.failed > 0 && <> · {u.totals.failed.toLocaleString()} failed request{u.totals.failed === 1 ? "" : "s"} (still counted)</>}
      </p>
      <div className="metric-tiles" role="tablist" aria-label="What to show">
        {METRICS.map((m) => (
          <button type="button" role="tab" key={m.key} aria-selected={m.key === metric} className={m.key === metric ? "on" : ""} onClick={() => setMetric(m.key)}>
            <span className="small">{m.label}</span>
            <span className={m.key === "usd" || m.key === "tokens" ? "mono" : ""}>{total(m.key, u.totals)}</span>
          </button>
        ))}
      </div>
      <div className="chart-head">
        <span className="muted">{name} per day</span>
        <div className="seg-soft" role="group" aria-label="Group by">
          <span className="muted">Group by</span>
          {(Object.keys(GROUP_LABEL) as GroupBy[]).map((g) => (
            <button type="button" key={g} className={g === group ? "on" : ""} aria-pressed={g === group} onClick={() => setGroup(g)}>{GROUP_LABEL[g]}</button>
          ))}
        </div>
      </div>
      <DayBars u={u} metric={metric} />
    </>
  );
}

/** "Nice" axis maximum and step for 4 intervals. */
function axis(max: number): { top: number; step: number } {
  if (max <= 0) return { top: 4, step: 1 };
  const raw = max / 4;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((k) => k * mag).find((s) => s >= raw)!;
  return { top: step * 4, step };
}

function DayBars({ u, metric }: { u: UsageRange; metric: Metric }) {
  const wrap = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(640);
  const [hover, setHover] = useState<number | null>(null);
  useLayoutEffect(() => {
    const el = wrap.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setWidth(Math.max(240, Math.floor(e.contentRect.width))));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const colours = colourOf(u.groups);
  const height = width < 480 ? 160 : 200;
  const pad = { l: metric === "usd" ? 42 : 34, r: 4, t: 8, b: 22 };
  const plotW = width - pad.l - pad.r;
  const plotH = height - pad.t - pad.b;
  const n = u.series.length;
  const { top, step } = axis(Math.max(0, ...u.series.map((d) => plotted(metric, d))));
  const band = plotW / n;
  const barW = Math.max(1.5, Math.min(22, band * 0.64));
  const y = (v: number) => pad.t + plotH - (v / top) * plotH;
  const every = Math.max(1, Math.ceil(n / Math.max(2, Math.floor(plotW / 60))));
  const tick = (v: number) => (metric === "usd" ? `$${v.toFixed(step < 0.01 ? 3 : 2)}` : metric === "tokens" ? compact.format(v) : String(v));
  const hovered = hover === null ? null : u.series[hover];
  const gap = 1.5;
  return (
    <div className="day-bars" ref={wrap} onMouseLeave={() => setHover(null)}>
      <svg width={width} height={height} role="img" aria-label={`${METRICS.find((m) => m.key === metric)!.label} per day, ${rangeText(u.from, u.to)}`}>
        {Array.from({ length: 5 }, (_, i) => (
          <g key={i}>
            <line x1={pad.l} x2={width - pad.r} y1={y(step * i)} y2={y(step * i)} className={i === 0 ? "axis" : "grid"} />
            <text x={pad.l - 8} y={y(step * i) + 4} textAnchor="end" className="tick">{tick(step * i)}</text>
          </g>
        ))}
        {u.series.map((d, i) => {
          const x = pad.l + i * band + (band - barW) / 2;
          let acc = 0;
          return (
            <g key={d.date} opacity={hover === null || hover === i ? 1 : 0.35}>
              {u.groups.map((g) => {
                const v = d.by[g.key] ? plotted(metric, d.by[g.key]) : 0;
                if (v <= 0) return null;
                const y0 = y(acc), y1 = y(acc + v);
                acc += v;
                const h = Math.max(0.5, y0 - y1 - (acc > v ? gap : 0));
                return <rect key={g.key} x={x} y={y1} width={barW} height={h} rx={Math.min(2, barW / 4)} fill={colours[g.key]} />;
              })}
              <rect x={pad.l + i * band} y={pad.t} width={band} height={plotH} fill="transparent"
                onMouseEnter={() => setHover(i)} onClick={() => setHover(hover === i ? null : i)} />
              {i % every === 0 && <text x={pad.l + i * band + band / 2} y={height - 6} textAnchor="middle" className="tick">{shortDay(d.date)}</text>}
            </g>
          );
        })}
      </svg>
      {hovered && hover !== null && (
        <div className="chart-tip" style={{ left: Math.min(Math.max(pad.l + hover * band + band / 2, 120), width - 120) }} role="status">
          <div className="tip-day">{longDay(hovered.date)}</div>
          <div className="tip-total">{exact(metric, plotted(metric, hovered))}{metric === "credits" ? " pages" : metric === "requests" ? " requests" : metric === "tokens" ? " tokens" : ""}</div>
          {u.groups.filter((g) => hovered.by[g.key]).map((g) => (
            <div className="tip-row" key={g.key}>
              <i style={{ background: colours[g.key] }} /><span className="tip-label">{g.label}</span><span>{exact(metric, plotted(metric, hovered.by[g.key]))}</span>
            </div>
          ))}
        </div>
      )}
      <ul className="legend">
        {u.groups.map((g) => <li key={g.key}><i style={{ background: colours[g.key] }} />{g.label}</li>)}
      </ul>
    </div>
  );
}

function MonthlyLimit({ plan }: { plan: PlanState | undefined }) {
  if (!plan) return <div className="card"><SkeletonRows rows={3} label="Loading monthly limit" /></div>;
  const a = plan.allowance;
  return (
    <div className="card">
      <div className="card-head"><h3>Monthly limit</h3><span className="muted small">{monthName(plan.month_start.slice(0, 10), false)}</span></div>
      {a.limit === null ? <p className="muted small">No monthly page limit · about {pagesFor(a.used).toLocaleString()} pages used</p> : (
        <>
          <div className="limit-n mono">{pagesFor(a.used).toLocaleString()} <span className="muted">/ about {pagesFor(a.limit).toLocaleString()} pages</span></div>
          <div className="progress" role="img" aria-label={`About ${pagesFor(a.used)} of ${pagesFor(a.limit)} pages used`}>
            <span style={{ width: `${Math.min(100, (a.used / a.limit) * 100)}%` }} />
          </div>
          <p className="muted small" style={{ margin: "8px 0 0" }}>About {pagesFor(a.remaining!).toLocaleString()} pages left · resets {longDay(plan.renews_on.slice(0, 10))}</p>
        </>
      )}
    </div>
  );
}

function ByGroup({ u, metric, tenantId }: { u: UsageRange; metric: Metric; tenantId: string }) {
  const colours = colourOf(u.groups);
  const sum = u.groups.reduce((s, g) => s + plotted(metric, g), 0);
  return (
    <>
      <div className="card-head"><h3>By {GROUP_LABEL[u.group].toLowerCase()}</h3><span className="muted small">{METRICS.find((m) => m.key === metric)!.label}</span></div>
      {u.groups.length === 0 ? <p className="muted small" style={{ margin: 0 }}>No AI requests in this range.</p> : (
        <ul className="by-group">
          {u.groups.map((g) => {
            const share = sum > 0 ? (plotted(metric, g) / sum) * 100 : 0;
            return (
              <li key={g.key}>
                <i style={{ background: colours[g.key] }} />
                <span className="bg-label" title={g.label}>{g.report_id ? <ReportLink tenantId={tenantId} reportId={g.report_id}>{g.label}</ReportLink> : g.label}</span>
                <span className={`bg-n${metric === "usd" || metric === "tokens" ? " mono" : ""}`}>{total(metric, g)}</span>
                <span className="bg-pct muted small">{Math.round(share)}%</span>
                <span className="bg-bar"><span style={{ width: `${share}%`, background: colours[g.key] }} /></span>
              </li>
            );
          })}
        </ul>
      )}
    </>
  );
}

function Activity({ tenantId, from, to }: { tenantId: string; from: string; to: string }) {
  const base = `/api/tenants/${tenantId}/ai-usage`;
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  // A new range starts again at page 1.
  const [paged, setPaged] = useState({ span: `${from}/${to}`, page: 1 });
  const page = paged.span === `${from}/${to}` ? paged.page : 1;
  const setPage = (n: number) => setPaged({ span: `${from}/${to}`, page: n });
  const params = new URLSearchParams({ from, to, ...Object.fromEntries(Object.entries(filters).filter(([, v]) => v)) });
  const q = useQuery({
    queryKey: ["ai-requests", tenantId, from, to, filters, page],
    queryFn: () => api<RequestLog>(`${base}/requests?${params}&page=${page}`), placeholderData: (p) => p,
  });
  const d = q.data;
  const pages = d ? Math.max(1, Math.ceil(d.total / d.page_size)) : 1;
  const set = (k: keyof Filters, v: string) => { setFilters({ ...filters, [k]: v }); setPage(1); };
  const any = Object.values(filters).some(Boolean);
  const pickers: { key: keyof Filters; label: string; options: { key: string; label: string }[] }[] = d ? [
    { key: "feature", label: "Feature", options: d.options.features },
    { key: "report", label: "Report", options: d.options.reports },
    { key: "model", label: "Model", options: d.options.models.map((m) => ({ key: m, label: m })) },
    { key: "status", label: "Status", options: [{ key: "ok", label: "Succeeded" }, { key: "failed", label: "Failed" }] },
  ] : [];
  return (
    <div className="card activity">
      <div className="card-head">
        <h2>Activity</h2>
        <a className="small" href={`${base}/requests.csv?${params}`} download><IconDownload size={14} /> Export CSV</a>
      </div>
      {q.isError ? <p className="error small">{q.error.message}</p> : !d ? <SkeletonRows rows={6} label="Loading requests" /> : (
        <>
          <div className="activity-filters">
            {pickers.map((p) => (
              <select key={p.key} aria-label={p.label} className={filters[p.key] ? "on" : ""} value={filters[p.key]} onChange={(e) => set(p.key, e.target.value)}>
                <option value="">{p.label}: All</option>
                {p.options.map((o) => <option key={o.key} value={o.key}>{o.label}</option>)}
              </select>
            ))}
            {any && <button type="button" className="link" onClick={() => { setFilters(NO_FILTERS); setPage(1); }}>Clear filters</button>}
            <span className="muted small activity-count">{d.total.toLocaleString()} request{d.total === 1 ? "" : "s"}</span>
          </div>
          {d.rows.length === 0 ? <p className="muted small" style={{ margin: 0 }}>No requests match.</p> : (
            <div className="table-wrap">
              <table className="activity-table">
                <thead><tr><th>Time (UTC)</th><th>Feature</th><th className="hide-sm">PDF</th><th className="hide-sm">Model</th>
                  <th className="num hide-sm">Tokens in / out</th><th className="num hide-sm">Cost</th><th className="num">Pages</th></tr></thead>
                <tbody>
                  {d.rows.map((r, i) => (
                    <tr key={`${r.at}-${i}`}>
                      <td className="nowrap">{reqTime(r.at)}</td>
                      <td>{r.label}{!r.ok && <> <span className="badge bad">Failed</span></>}</td>
                      <td className="hide-sm">{r.report && r.report_id
                        ? <ReportLink tenantId={tenantId} reportId={r.report_id}>{r.report}{r.version_no ? ` · v${r.version_no}` : ""}</ReportLink> : "–"}</td>
                      <td className="hide-sm"><code className="muted small">{r.model}</code></td>
                      <td className="num hide-sm">{r.input_tokens.toLocaleString()} / {r.output_tokens.toLocaleString()}</td>
                      <td className="num hide-sm">{usdFine(r.usd)}</td>
                      <td className="num"><strong>{(r.credits / CREDITS_PER_PAGE).toFixed(2)}</strong></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {pages > 1 && (
            <div className="pager">
              <button type="button" className="secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>← Newer</button>
              <span className="muted small">Page {page} of {pages}</span>
              <button type="button" className="secondary" disabled={page >= pages} onClick={() => setPage(page + 1)}>Older →</button>
            </div>
          )}
        </>
      )}
    </div>
  );
}
