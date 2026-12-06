import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type ReactNode, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, post, useTenantRole } from "../api";
import { useMe } from "../App";
import AiUsagePanel, { type AiUsageSummary } from "../components/AiUsage";
import { Button, SkeletonRows } from "../components/Spinner";
import Usage from "../components/Usage";

interface Plan {
  key: string; name: string; price_inr_month: number | null; credits: number | null; blurb: string; features: string[];
  payable: boolean; per_credit_inr: number | null; builds: number | null;
}
export interface PlanState {
  plan: string | null; plan_info: Plan | null; requested: string | null; requested_at: string | null;
  paid_through: string | null; month_start: string; renews_on: string; credit_usd: number;
  reference_pages: number; build_credits: number; payments_ready: boolean;
  allowance: { limit: number | null; used: number; remaining: number | null }; plans: Plan[];
}
interface Payment {
  at: string; plan: string; plan_name: string; amount_paise: number; currency: string; credits: number;
  status: "paid" | "failed"; reason: string | null; order_id: string; payment_id: string | null; paid_through: string | null;
}
interface Order {
  key_id: string; order_id: string; amount: number; currency: string; plan: string; name: string; description: string;
  prefill: { email?: string };
}
interface Verified { counted: boolean; payment: Payment | null; plan_state: PlanState }

/** Razorpay Checkout.js, as its docs describe it (only what this page uses). */
interface RazorpayFailure { error: { code?: string; description?: string; reason?: string; metadata?: { order_id?: string; payment_id?: string } } }
interface RazorpaySuccess { razorpay_order_id: string; razorpay_payment_id: string; razorpay_signature: string }
interface RazorpayCheckout { open(): void; on(event: "payment.failed", cb: (r: RazorpayFailure) => void): void }
declare global { interface Window { Razorpay?: new (options: Record<string, unknown>) => RazorpayCheckout } }

const CHECKOUT_JS = "https://checkout.razorpay.com/v1/checkout.js";
let checkoutLoading: Promise<void> | null = null;
function loadCheckout(): Promise<void> {
  if (window.Razorpay) return Promise.resolve();
  checkoutLoading ??= new Promise<void>((resolve, reject) => {
    const s = document.createElement("script");
    s.src = CHECKOUT_JS;
    s.async = true;
    s.onload = () => (window.Razorpay ? resolve() : reject(new Error("no Razorpay")));
    s.onerror = () => { checkoutLoading = null; s.remove(); reject(new Error("checkout.js did not load")); };
    document.head.appendChild(s);
  });
  return checkoutLoading;
}

export const inr = (n: number, digits = 0) =>
  new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", minimumFractionDigits: digits, maximumFractionDigits: digits }).format(n);
export const utcDay = (iso: string) => new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });

/** The workspace's credits this month, its plan (paid through Razorpay), payments, this month's
 * AI spend, the credit history and usage. */
export default function Credits() {
  const { tenantId } = useParams();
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
          <strong>{data.plan_info?.name ?? "No plan yet"}</strong>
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

function ChangePlanCard({ tenantId, data, isAdmin }: { tenantId: string; data: PlanState; isAdmin: boolean }) {
  const qc = useQueryClient();
  const base = `/api/tenants/${tenantId}`;
  const [selected, setSelected] = useState<string | null>(null);
  const [notice, setNotice] = useState<Notice>(null);
  const [busy, setBusy] = useState(false);
  const failed = useRef(false);
  const [msg, setMsg] = useState<string | null>(null);
  const ask = useMutation({
    mutationFn: (key: string) => post(`${base}/plan/request`, { plan: key }),
    onSuccess: () => { setMsg("Request sent. Your PublishPDF contact will switch the plan and let you know."); qc.invalidateQueries({ queryKey: ["plan", tenantId] }); },
    onError: (e: Error) => setMsg(e.message),
  });
  const chosen = data.plans.find((p) => p.key === selected) ?? null;

  const refresh = () => qc.invalidateQueries({ queryKey: ["payments", tenantId] });

  async function verify(r: RazorpaySuccess) {
    try {
      const out = await post<Verified>(`${base}/plan/checkout/verify`, r);
      qc.setQueryData(["plan", tenantId], out.plan_state);
      const p = out.payment;
      setSelected(null);
      setNotice({ kind: "ok", body: <>
        <strong>Payment received. You're on {p?.plan_name}.</strong><br />{p?.credits.toLocaleString()} AI credits a month are ready to use now.
        {p?.paid_through && <> Paid through {utcDay(p.paid_through)}.</>} Payment ID <code>{p?.payment_id}</code>.
      </> });
    } catch (e) {
      setNotice({ kind: "bad", body: (e as Error).message });
    } finally {
      setBusy(false);
      refresh();
    }
  }

  async function pay() {
    if (!chosen) return;
    setNotice(null);
    setBusy(true);
    failed.current = false;
    let order: Order;
    try {
      order = await post<Order>(`${base}/plan/checkout`, { plan: chosen.key });
      await loadCheckout();
    } catch (e) {
      setBusy(false);
      const m = (e as Error).message;
      setNotice({ kind: "bad", body: m === "checkout.js did not load" || m === "no Razorpay"
        ? "Razorpay's checkout didn't load, so nothing was charged. Check your connection and try again." : m });
      return;
    }
    const accent = getComputedStyle(document.documentElement).getPropertyValue("--accent").trim();
    const rzp = new window.Razorpay!({
      key: order.key_id, amount: order.amount, currency: order.currency, order_id: order.order_id,
      name: order.name, description: order.description, prefill: order.prefill,
      ...(accent ? { theme: { color: accent } } : {}),
      handler: (r: RazorpaySuccess) => { void verify(r); },
      modal: {
        ondismiss: () => {
          setBusy(false);
          if (!failed.current) setNotice({ kind: "info", body: "Checkout closed. You weren't charged; pick a plan to try again." });
        },
      },
    });
    rzp.on("payment.failed", (r) => {
      failed.current = true;
      const why = r.error?.description ?? "";
      setNotice({ kind: "bad", body: <>
        <strong>The payment didn't go through.</strong> {why} Your plan hasn't changed. If money left your account, Razorpay
        refunds it automatically. You can pick a plan and try again.
      </> });
      post(`${base}/plan/checkout/failed`, {
        razorpay_order_id: r.error?.metadata?.order_id ?? order.order_id,
        razorpay_payment_id: r.error?.metadata?.payment_id, description: why || undefined,
      }).catch(() => undefined).finally(refresh);
    });
    rzp.open();
  }

  return (
    <div className="card change-plan">
      <div className="card-head">
        <h2>Change plan</h2>
        <span className="muted small">Prices in INR, charged monthly by Razorpay</span>
      </div>
      {notice && <div className={`callout ${notice.kind} small notice`} role="status">{notice.body}</div>}
      {!data.plan && <p className="muted small">Your workspace isn't on a plan yet, so the limit your PublishPDF contact set applies.</p>}
      {data.requested && (
        <p className="callout info small">You asked to move to <strong>{data.plans.find((p) => p.key === data.requested)?.name}</strong>
          {data.requested_at ? ` on ${new Date(data.requested_at).toLocaleDateString()}` : ""}. We'll switch it and let you know.</p>
      )}
      <div className="plans">
        {data.plans.map((p) => {
          const isCurrent = p.key === data.plan;
          const canPick = isAdmin && p.payable && !isCurrent;
          const on = selected === p.key;
          const body = (
            <>
              <div className="plan-name">
                {canPick && <input type="radio" name="plan-choice" checked={on} disabled={busy} onChange={() => setSelected(p.key)} />}
                {p.name}{isCurrent && <span className="badge info">Current</span>}
              </div>
              {p.price_inr_month !== null
                ? <div className="plan-price">{inr(p.price_inr_month)}<span className="muted small"> / month</span></div>
                : !p.payable && <div className="plan-price">Talk to us</div>}
              <div className="plan-credits">{p.credits === null ? "Custom AI credits" : `${p.credits.toLocaleString()} AI credits a month`}</div>
              {p.builds !== null && (
                <div className="muted small plan-unit">
                  {p.per_credit_inr !== null ? `${inr(p.per_credit_inr, 2)} per credit` : "Free credits"} · about {p.builds.toLocaleString()} AI
                  builds of a {data.reference_pages}-page report
                </div>
              )}
              <p className="muted small" style={{ margin: 0 }}>{p.blurb}</p>
              <ul className="plan-features">{p.features.map((f) => <li key={f}>{f}</li>)}</ul>
              {!isCurrent && isAdmin && !p.payable && p.price_inr_month === null && (
                <Button className="secondary" disabled={data.requested === p.key}
                  busy={ask.isPending && ask.variables === p.key} busyLabel="Sending request" onClick={() => ask.mutate(p.key)}>
                  {data.requested === p.key ? "Requested" : "Contact us"}
                </Button>
              )}
            </>
          );
          const cls = `plan${isCurrent ? " current" : ""}${on ? " selected" : ""}`;
          return canPick ? <label key={p.key} className={`${cls} pickable`}>{body}</label> : <div key={p.key} className={cls}>{body}</div>;
        })}
      </div>
      {isAdmin && (chosen ? (
        <div className="pay-bar" role="region" aria-label="Pay for a plan">
          <div>
            <strong>{chosen.name} · 1 month</strong>
            <div className="muted small">
              {chosen.credits?.toLocaleString()} AI credits a month, starting as soon as the payment is confirmed. Cards, UPI,
              netbanking and wallets through Razorpay.
            </div>
          </div>
          <div className="pay-actions">
            <button type="button" className="secondary lg" disabled={busy} onClick={() => { setSelected(null); setNotice(null); }}>Cancel</button>
            <Button className="primary lg" busy={busy} busyLabel="Opening Razorpay checkout" onClick={() => { void pay(); }}>
              Pay{chosen.price_inr_month !== null && ` ${inr(chosen.price_inr_month)}`}
            </Button>
          </div>
        </div>
      ) : (
        <div className="pay-hint small">Pick a plan above to pay by card, UPI or netbanking. Your new credits start right after payment.</div>
      ))}
      {msg && <p className="small" role="status" style={{ margin: "8px 0 0" }}>{msg}</p>}
    </div>
  );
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
                      <td>{r.report_id ? <Link to={`/t/${tenantId}/reports/${r.report_id}`}>{r.report}</Link> : <span className="muted">Not tied to a report</span>}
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
                        <td className="small">{r.report && r.report_id ? <Link to={`/t/${tenantId}/reports/${r.report_id}`}>{r.report}</Link> : r.report ?? "—"}{r.version_no ? ` · v${r.version_no}` : ""}</td>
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
