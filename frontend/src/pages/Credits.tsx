import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type ReactNode, useState } from "react";
import { api, post, useTenantRole } from "../api";
import { useMe } from "../App";
import AiUsagePanel, { type AiUsageSummary } from "../components/AiUsage";
import { Button, SkeletonRows } from "../components/Spinner";
import Usage from "../components/Usage";
import { type Order, payOrder } from "../checkout";
import { ReportLink, useTenantId } from "../workspace";
import { IconCheck } from "../components/Icons";
import { pagesFor } from "../allowance";
import { PlanLimits } from "../components/PlanLimits";
import { planCopy } from "../pricing";

interface Plan {
  key: string; name: string; price_inr_month: number | null; credits: number | null; blurb: string; features: string[];
  payable: boolean; per_credit_inr: number | null; builds: number | null;
  /** The Free plan while the free trial is on (backend/app/plans.py): its credits are for the trial. */
  trial?: boolean;
  /** What choosing it now does (backend/app/payments.py plan_quote), or null when it can't be bought here. */
  quote?: PlanQuote | null;
}
export interface PlanQuote {
  /** new: a month from now · renew: another month after the paid one · upgrade: starts now, the unused
   *  part of the current month taken off · downgrade: paid now, starts when the paid month ends. */
  action: "new" | "renew" | "upgrade" | "downgrade";
  amount_inr: number; credit_inr: number; starts_at: string;
  /** Why it can't be bought right now (a switch is already booked), or null. */
  blocked: string | null;
}
/** What a plan unlocks (backend/app/plans.py FEATURES). */
export type Feature = "custom_domain" | "data_exports" | "long_ai";
export interface PlanLimit { key: string; name: string; limit: number; used: number; remaining: number; resets_at: string | null }
export interface PlanState {
  plan: string | null; plan_info: Plan | null; requested: string | null; requested_at: string | null;
  paid_through: string | null; cancelled_at: string | null; month_start: string; renews_on: string; credit_usd: number;
  reference_pages: number; build_credits: number; payments_ready: boolean;
  allowance: { limit: number | null; used: number; remaining: number | null; balance: number; available: number | null };
  limits: PlanLimit[]; plans: Plan[];
  /** The free trial (backend/app/trial.py), or null on a paid plan. */
  trial?: TrialState | null;
  /** A cheaper plan already paid for, starting when the current paid month ends. */
  next?: { plan: string; name: string; starts_at: string; paid_through: string } | null;
  /** What this plan unlocks, and the cheapest plan with each feature. */
  features?: Record<Feature, boolean>;
  feature_plans?: Record<Feature, string>;
  long_report_pages?: number;
}

/** Said when Razorpay isn't connected yet: to a customer, not to whoever runs the platform. */
export const PAY_OFF = "Online payment is being switched on. To change your plan now, write to your PublishPDF contact.";
export interface TrialState {
  started_at: string; ends_at: string; ended: boolean; days: number; days_left: number;
  daily_pdfs: number; pdfs_today: number; next_upload_at: string | null; pages: number; credits: number;
}
interface Payment {
  at: string; plan: string; plan_name: string; amount_paise: number; currency: string; credits: number;
  status: "paid" | "failed"; reason: string | null; order_id: string; payment_id: string | null; paid_through: string | null;
}
interface Verified { counted: boolean; payment: Payment | null; plan_state: PlanState }

export const inr = (n: number, digits = 0) =>
  new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", minimumFractionDigits: digits, maximumFractionDigits: digits }).format(n);
export const utcDay = (iso: string) => new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });

/** The workspace's credits this month, its plan (paid through Razorpay), payments, this month's
 * AI spend, the credit history and usage. */
export default function Credits() {
  const tenantId = useTenantId();
  const me = useMe().data;
  const { isAdmin } = useTenantRole(me, tenantId);
  const base = `/api/tenants/${tenantId}`;
  const plan = useQuery({ queryKey: ["plan", tenantId], queryFn: () => api<PlanState>(`${base}/plan`) });
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Credits &amp; plan</h1>
          <p className="muted credits-intro">
            Building pages and all nine figure checks are free on every plan. Credits are only used when a report is built
            with AI, and every upload shows the most it can use before anything runs.
          </p>
        </div>
      </div>
      {plan.isError ? <p className="error">{plan.error.message}</p> : !plan.data ? (
        <>
          <div className="card"><SkeletonRows rows={3} label="Loading credits" /></div>
          <div className="card"><div className="plans" aria-busy="true" role="status" aria-label="Loading plans">
            {Array.from({ length: 4 }, (_, i) => <div key={i} className="sk sk-tile" />)}
          </div></div>
        </>
      ) : (
        <>
          <BalanceCard data={plan.data} />
          <ChangePlanCard tenantId={tenantId!} data={plan.data} isAdmin={isAdmin} />
          <PaymentsCard tenantId={tenantId!} />
        </>
      )}
      <ThisMonthCard tenantId={tenantId!} />
      <HistoryCard tenantId={tenantId!} />
      <Usage tenantId={tenantId!} plan={plan.data} />
    </>
  );
}

function BalanceCard({ data }: { data: PlanState }) {
  const a = data.allowance;
  const pct = a.limit ? Math.min(100, (a.used / a.limit) * 100) : 0;
  const monthly = data.plan_info?.credits ?? a.limit;
  return (
    <div className="card balance">
      <div className="balance-top">
        <div className="balance-main">
          <div className="eyebrow">Credits left this month</div>
          {a.limit === null ? (
            <div className="balance-n">{a.used.toLocaleString()}<span className="balance-of"> used · no monthly limit</span></div>
          ) : (
            <>
              <div className="balance-n">{a.remaining!.toLocaleString()}<span className="balance-of"> / {a.limit.toLocaleString()}</span></div>
              <div className="progress" role="img" aria-label={`${a.used} of ${a.limit} credits used`}><span style={{ width: `${pct}%` }} /></div>
            </>
          )}
          <p className="muted small" style={{ margin: 0 }}>
            {a.used.toLocaleString()} used · renews on {utcDay(data.renews_on)} (UTC)
            {data.paid_through && <> · plan paid through <strong className="ink">{utcDay(data.paid_through)}</strong></>}
          </p>
        </div>
        <div className="plan-chip">
          <span className="muted small">Plan</span>
          <strong>{data.plan_info?.name ?? "Custom"}</strong>
          <span className="muted small">{monthly === null ? "No monthly limit" : `${monthly.toLocaleString()} credits a month`}</span>
        </div>
      </div>
      <p className="small balance-buys">
        <strong>What a credit buys:</strong> 1 credit = ${data.credit_usd.toFixed(2)} of AI model use. AI layout on
        a {data.reference_pages}-page report uses at most {data.build_credits} credits.
      </p>
    </div>
  );
}

type Notice = { kind: "info" | "ok" | "bad"; body: ReactNode } | null;

/** A plan card's words: the pricing page's (src/pricing.ts), so the dashboard and the website say the
 * same thing. The server's plan still decides the price charged, the credits and what can be bought;
 * a plan the website doesn't describe (the old Free plan, with the trial off) keeps the server's words. */
function cardCopy(p: Plan, trial: TrialState | null | undefined) {
  const site = planCopy(trial ? { days: trial.days, dailyPdfs: trial.daily_pdfs, pages: trial.pages, credits: trial.credits } : undefined)
    .find((c) => c.key === p.key && (p.key !== "free" || p.trial));
  // Kept in AI credits, shown as pages (../allowance.ts). A plan the website describes shows its
  // projects and pages (PlanLimits); one it doesn't keeps a line of its own.
  const credits = p.credits === null ? "Pages set for you"
    : p.trial ? `About ${pagesFor(p.credits).toLocaleString()} pages for the trial` : `About ${pagesFor(p.credits).toLocaleString()} pages a month`;
  return {
    name: site?.name ?? p.name, blurb: site?.blurb ?? p.blurb, features: site?.features ?? p.features, credits,
    limits: site ? { projects: site.projects, pages: site.pages, note: site.note } : null, popular: !!site?.popular, cta: site?.cta ?? `Choose ${p.name}`,
    /** The price shown: the server's, else (a paid plan whose price isn't set here) the website's. */
    price: p.price_inr_month ?? (p.payable ? site?.inr ?? null : null),
  };
}

export function ChangePlanCard({ tenantId, data, isAdmin }: { tenantId: string; data: PlanState; isAdmin: boolean }) {
  const qc = useQueryClient();
  const base = `/api/tenants/${tenantId}`;
  const [paying, setPaying] = useState<string | null>(null);     // the plan whose Razorpay checkout is opening or open
  const [notice, setNotice] = useState<Notice>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const ask = useMutation({
    mutationFn: (key: string) => post(`${base}/plan/request`, { plan: key }),
    onSuccess: () => { setMsg("Request sent. Your PublishPDF contact will switch the plan and let you know."); qc.invalidateQueries({ queryKey: ["plan", tenantId] }); },
    onError: (e: Error) => setMsg(e.message),
  });

  const refresh = () => {
    for (const k of ["payments", "transactions", "credits"]) qc.invalidateQueries({ queryKey: [k, tenantId] });
  };

  /** Choosing a plan opens Razorpay's checkout for one month of it straight away. */
  async function pay(plan: Plan) {
    setNotice(null);
    setPaying(plan.key);
    let order: Order;
    try {
      order = await post<Order>(`${base}/plan/checkout`, { plan: plan.key });
    } catch (e) {
      setPaying(null);
      setNotice({ kind: "bad", body: (e as Error).message });
      return;
    }
    // The same Checkout path as credit packs: verified on the server, a close recorded as void.
    await payOrder<Verified>(base, order, {
      paid: (out) => {
        setPaying(null);
        qc.setQueryData(["plan", tenantId], out.plan_state);
        const p = out.payment;
        const booked = out.plan_state.next;
        setNotice({ kind: "ok", body: booked && booked.plan === plan.key ? <>
          <strong>Payment received. {booked.name} starts on {utcDay(booked.starts_at)}.</strong><br />You keep {out.plan_state.plan_info?.name} and its
          pages until then. Payment ID <code>{p?.payment_id}</code>.
        </> : <>
          <strong>Payment received. You're on {p?.plan_name}.</strong><br />About {pagesFor(p?.credits ?? 0).toLocaleString()} pages a month are ready to use now.
          {p?.paid_through && <> Paid through {utcDay(p.paid_through)}.</>} Payment ID <code>{p?.payment_id}</code>.
        </> });
        refresh();
      },
      failed: (why) => {
        setNotice({ kind: "bad", body: <>
          <strong>The payment didn't go through.</strong> {why} Your plan hasn't changed. If money left your account, Razorpay
          refunds it automatically. You can try again.
        </> });
      },
      closed: (afterFailure) => {
        setPaying(null);
        if (!afterFailure) setNotice({ kind: "info", body: "Checkout closed. You weren't charged." });
        refresh();
      },
      error: (m) => { setPaying(null); setNotice({ kind: "bad", body: m }); refresh(); },
    });
  }

  return (
    <div className="card change-plan">
      <div className="card-head">
        <h2>Change plan</h2>
        <span className="muted small">Prices in INR before 18% GST · paid monthly through Razorpay</span>
      </div>
      {notice && <div className={`callout ${notice.kind} small notice`} role="status">{notice.body}</div>}
      {data.next && (
        <p className="callout info small"><strong>{data.next.name} starts on {utcDay(data.next.starts_at)}</strong>, when your
          {" "}{data.plan_info?.name} month ends. It's paid for; you keep {data.plan_info?.name} until then.</p>
      )}
      {data.requested && data.requested !== data.plan && (
        <p className="callout info small">You asked about <strong>{data.plans.find((p) => p.key === data.requested)?.name}</strong>
          {data.requested_at ? ` on ${utcDay(data.requested_at)}` : ""}. Our team will get in touch to set it up.</p>
      )}
      <div className="plans">
        {data.plans.map((p) => {
          const c = cardCopy(p, data.trial);
          const isCurrent = p.key === data.plan;
          const q = data.payments_ready ? p.quote : null;
          const isNext = data.next?.plan === p.key;
          return (
            <div key={p.key} className={`plan${isCurrent ? " current" : ""}${c.popular ? " popular" : ""}${paying === p.key ? " selected" : ""}`}>
              {c.popular && !isCurrent && <span className="plan-badge">Most popular</span>}
              <div className="plan-name"><h3>{c.name}</h3>{isCurrent ? <span className="badge info">Current</span> : isNext ? <span className="badge">Next</span> : null}</div>
              <p className="plan-blurb">{c.blurb}</p>
              <div className="plan-price">
                {p.trial ? <><strong>Free</strong><span>for {data.trial?.days ?? 7} days</span></>
                  : c.price === 0 ? <strong>Free</strong>
                  : c.price !== null ? <><strong>{inr(c.price)}</strong><span>/ month + GST</span></>
                  : <strong>Custom</strong>}
              </div>
              {c.limits ? (
                <PlanLimits plan={c.limits} kind="plan"
                  extra={p.price_inr_month && p.credits && !p.trial ? `${inr(p.price_inr_month / pagesFor(p.credits), 2)} per page` : null} />
              ) : (
                <div className="plan-credits">
                  <strong>{c.credits}</strong>
                  {p.builds !== null && !p.trial && <span>About {p.builds.toLocaleString()} projects of {data.reference_pages} pages</span>}
                  {p.price_inr_month && p.credits && !p.trial ? <span className="plan-unit">{inr(p.price_inr_month / pagesFor(p.credits), 2)} per page</span> : null}
                </div>
              )}
              <ul className="plan-features">{c.features.map((f) => <li key={f}><IconCheck size={15} />{f}</li>)}</ul>
              <div className="plan-cta">
                {isAdmin && q && !isNext && <p className="plan-switch small">{switchLine(q, p, data)}</p>}
                {isNext ? <button type="button" className="secondary" disabled>Starts {utcDay(data.next!.starts_at)}</button>
                  : isCurrent && !(isAdmin && q) ? <button type="button" className="secondary" disabled>Your current plan</button>
                  : !isAdmin ? null
                  : p.payable ? (
                    <Button className={c.popular || q?.action === "upgrade" ? "primary" : "secondary"} busy={paying === p.key} busyLabel="Opening Razorpay"
                      disabled={!q || !!q.blocked || (paying !== null && paying !== p.key)} onClick={() => { void pay(p); }}>
                      {ctaLabel(q, c.cta, c.name)}
                    </Button>
                  ) : p.price_inr_month === null ? (
                    <Button className="secondary" disabled={data.requested === p.key}
                      busy={ask.isPending && ask.variables === p.key} busyLabel="Sending request" onClick={() => ask.mutate(p.key)}>
                      {data.requested === p.key ? "Request sent" : c.cta}
                    </Button>
                  ) : null}
              </div>
            </div>
          );
        })}
      </div>
      {isAdmin && (
        <p className="pay-hint small">
          {!data.payments_ready ? PAY_OFF
            : blockedWhy(data) ?? "Plans are paid one month at a time through Razorpay's secure checkout. Nothing renews by itself. Moving up starts straight away, with the unused days of your current month taken off the price; moving down starts when your paid month ends."}
        </p>
      )}
      {msg && <p className="small" role="status" style={{ margin: "8px 0 0" }}>{msg}</p>}
    </div>
  );
}

/** The plan button's words, from what choosing it does. */
function ctaLabel(q: PlanQuote | null | undefined, cta: string, name: string): string {
  if (!q) return cta;
  if (q.action === "renew") return "Add another month";
  if (q.action === "upgrade") return `Upgrade to ${name}`;
  if (q.action === "downgrade") return `Switch to ${name}`;
  return cta;
}

/** What paying does and costs, over the button: "₹6,850 today · ₹1,149 off for unused Starter days". */
function switchLine(q: PlanQuote, p: Plan, data: PlanState): ReactNode {
  const now = data.plan_info?.name ?? "your plan";
  if (q.action === "upgrade") {
    return <><strong>{inr(q.amount_inr, q.amount_inr % 1 ? 2 : 0)} today</strong> · starts now{q.credit_inr > 0 && <>, {inr(q.credit_inr, 0)} off for the unused days of {now}</>}</>;
  }
  if (q.action === "downgrade") return <>Pay {inr(q.amount_inr)} now · starts {utcDay(q.starts_at)}, when {now} ends</>;
  if (q.action === "renew") return <>Pay {inr(q.amount_inr)} · runs from {utcDay(q.starts_at)} for a month</>;
  return p.price_inr_month ? <>Pay {inr(q.amount_inr)} · starts as soon as it's paid</> : null;
}

/** Why no plan can be bought right now (a switch already booked), or null. */
function blockedWhy(data: PlanState): string | null {
  return data.plans.map((p) => p.quote?.blocked).find(Boolean) ?? null;
}

function PaymentsCard({ tenantId }: { tenantId: string }) {
  const q = useQuery({ queryKey: ["payments", tenantId], queryFn: () => api<{ payments: Payment[] }>(`/api/tenants/${tenantId}/payments`) });
  return (
    <div className="card">
      <h2>Payments</h2>
      {q.isError ? <p className="error small">{q.error.message}</p> : !q.data ? <SkeletonRows rows={2} label="Loading payments" />
        : q.data.payments.length === 0 ? (
          <div className="empty-box">
            <strong>No payments yet.</strong>
            <span className="muted small">When you pay for a plan, the receipt details show up here.</span>
          </div>
        ) : (
          <div className="table-wrap">
            <table className="payments-table">
              <thead><tr><th>Date</th><th>Plan</th><th className="num">Amount</th><th>Status</th><th>Payment ID</th></tr></thead>
              <tbody>
                {q.data.payments.map((p) => (
                  <tr key={p.order_id}>
                    <td className="nowrap">{utcDay(p.at)}</td>
                    <td>{p.plan_name}{p.paid_through && <span className="muted"> · until {utcDay(p.paid_through)}</span>}</td>
                    <td className="num">{inr(p.amount_paise / 100)}</td>
                    <td>{p.status === "paid" ? <span className="badge ok">Paid</span>
                      : <><span className="badge bad">Failed</span> <span className="muted small">{p.reason}</span></>}</td>
                    <td><code className="muted small">{p.payment_id ?? p.order_id}</code></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
    </div>
  );
}

interface History {
  month: string; credit_usd: number;
  months: { month: string; requests: number; credits: number; usd: number }[];
  reports: { report_id: string | null; report: string | null; requests: number; credits: number; usd: number;
             features: { feature: string; label: string; credits: number }[]; versions: number[] }[];
  total: number; page: number; page_size: number;
  rows: { at: string; feature: string; label: string; provider: string; model: string; input_tokens: number; output_tokens: number;
          usd: number; credits: number; ok: boolean; report: string | null; report_id: string | null; version_no: number | null }[];
}

const monthName = (m: string) => new Date(`${m}-01T00:00:00Z`).toLocaleDateString(undefined, { month: "long", year: "numeric", timeZone: "UTC" });
const fmtUsd = (n: number) => `$${n.toFixed(n < 1 ? 4 : 2)}`;
const requestTime = (at: string) =>
  new Date(at).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit", hour12: true });

/** This month's AI spend: totals against the limit, by feature, and the latest requests. */
function ThisMonthCard({ tenantId }: { tenantId: string }) {
  const usage = useQuery({ queryKey: ["ai-usage", tenantId], queryFn: () => api<AiUsageSummary>(`/api/tenants/${tenantId}/ai-usage`) });
  return (
    <div className="card">
      <h2>This month</h2>
      {usage.isError ? <p className="error small">{usage.error.message}</p>
        : usage.data ? <AiUsagePanel data={usage.data} tenantId={tenantId} /> : <SkeletonRows rows={3} label="Loading AI usage" />}
    </div>
  );
}

/** Credit history: 12 months of totals, then one month by report and request by request. */
function HistoryCard({ tenantId }: { tenantId: string }) {
  const [month, setMonth] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const url = `/api/tenants/${tenantId}/ai-usage/history?${new URLSearchParams({ ...(month ? { month } : {}), page: String(page) })}`;
  const q = useQuery({ queryKey: ["ai-history", tenantId, month, page], queryFn: () => api<History>(url), placeholderData: (p) => p });
  const h = q.data;
  const max = h ? Math.max(1, ...h.months.map((m) => m.credits)) : 1;
  const pages = h ? Math.max(1, Math.ceil(h.total / h.page_size)) : 1;
  return (
    <div className="card">
      <div className="card-head">
        <div>
          <h2>Credit history</h2>
          <p className="muted small" style={{ margin: "2px 0 0" }}>Last 12 months. Pick a month to see what used its credits.</p>
        </div>
        {h && <a className="small" href={`/api/tenants/${tenantId}/ai-usage/history.csv?${h.month ? `month=${h.month}` : ""}`}>Download {monthName(h.month)} (CSV)</a>}
      </div>
      {q.isError ? <p className="error small">{q.error.message}</p> : !h ? <SkeletonRows rows={4} label="Loading credit history" /> : (
        <div className="stack">
          {h.months.length === 0 ? <p className="muted small">No AI credits used in the last 12 months.</p> : (
            <ul className="month-bars" aria-label="Credits used per month">
              {h.months.map((m) => (
                <li key={m.month}>
                  <button type="button" className={m.month === h.month ? "on" : ""} onClick={() => { setMonth(m.month); setPage(1); }}
                    aria-pressed={m.month === h.month}>
                    <span className="mb-label">{monthName(m.month)}</span>
                    <span className="mb-bar"><span style={{ width: `${(m.credits / max) * 100}%` }} /></span>
                    <span className="mb-n">{m.credits.toLocaleString()} credits</span>
                    <span className="mb-usd muted small">{fmtUsd(m.usd)} · {m.requests} requests</span>
                  </button>
                </li>
              ))}
            </ul>
          )}

          <h3 style={{ margin: "6px 0 0" }}>{monthName(h.month)} by report</h3>
          {h.reports.length === 0 ? <p className="muted small">Nothing used this month.</p> : (
            <div className="table-wrap">
              <table>
                <thead><tr><th>Report</th><th>What used credits</th><th className="num">Requests</th><th className="num">Cost</th><th className="num">Credits</th></tr></thead>
                <tbody>
                  {h.reports.map((r, i) => (
                    <tr key={r.report_id ?? i}>
                      <td>{r.report_id ? <ReportLink tenantId={tenantId!} reportId={r.report_id}>{r.report}</ReportLink> : <span className="muted">Not tied to a report</span>}
                        {r.versions.length > 0 && <span className="muted small"> · v{r.versions.join(", v")}</span>}</td>
                      <td className="small">{r.features.map((f) => `${f.label} (${f.credits})`).join(" · ")}</td>
                      <td className="num">{r.requests}</td><td className="num">{fmtUsd(r.usd)}</td><td className="num"><strong>{r.credits}</strong></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <h3 style={{ margin: "6px 0 0" }}>Every request</h3>
          {h.rows.length === 0 ? <p className="muted small">No requests this month.</p> : (
            <>
              <div className="table-wrap">
                <table>
                  <thead><tr><th>When</th><th>Feature</th><th>Report</th><th>Model</th><th className="num">Tokens in / out</th><th className="num">Cost</th><th className="num">Credits</th></tr></thead>
                  <tbody>
                    {h.rows.map((r, i) => (
                      <tr key={i}>
                        <td className="small">{requestTime(r.at)}</td>
                        <td>{r.label}{!r.ok && <span className="muted small"> (failed)</span>}</td>
                        <td className="small">{r.report && r.report_id ? <ReportLink tenantId={tenantId!} reportId={r.report_id}>{r.report}</ReportLink> : r.report ?? "–"}{r.version_no ? ` · v${r.version_no}` : ""}</td>
                        <td className="small muted">{r.model}</td>
                        <td className="num small">{r.input_tokens.toLocaleString()} / {r.output_tokens.toLocaleString()}</td>
                        <td className="num small">{fmtUsd(r.usd)}</td>
                        <td className="num small">{r.credits.toFixed(2)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {pages > 1 && (
                <div className="btn-row" style={{ alignItems: "center" }}>
                  <button type="button" className="secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>← Newer</button>
                  <span className="muted small">Page {page} of {pages} · {h.total.toLocaleString()} requests</span>
                  <button type="button" className="secondary" disabled={page >= pages} onClick={() => setPage(page + 1)}>Older →</button>
                </div>
              )}
              <p className="muted small" style={{ margin: 0 }}>Each request shows its exact credits; totals round up, so you're never shown less than was used.</p>
            </>
          )}
        </div>
      )}
    </div>
  );
}
