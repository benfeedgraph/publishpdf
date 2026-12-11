import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { api, post, put, useTenantRole } from "../api";
import { useMe } from "../App";
import {
  BillingPage, BuyCreditsDialog, type CreditsState, PlansDialog, Row, Section, shortDate,
} from "../components/BillingUi";
import { IconCard, IconChevronRight, IconLayers, IconPencil, IconReceipt, IconShield } from "../components/Icons";
import { Button, SkeletonRows } from "../components/Spinner";
import { pagesFor } from "../allowance";
import { inr, PAY_OFF, type PlanState, utcDay } from "./Credits";
import { useTenantId } from "../workspace";

interface Txn {
  at: string; kind: "plan" | "credits"; title: string; plan: string | null; amount_paise: number; credits: number;
  status: "paid" | "failed" | "refunded" | "void"; reason: string | null; order_id: string; payment_id: string | null;
  paid_through: string | null; refunded_at: string | null;
}
interface Profile {
  email: string | null; name: string | null; address_line1: string | null; address_line2: string | null;
  city: string | null; state: string | null; postal_code: string | null; country: string | null; updated_at: string | null;
}
const STATUS: Record<Txn["status"], { label: string; cls: string }> = {
  paid: { label: "Paid", cls: "ok" }, failed: { label: "Failed", cls: "bad" },
  refunded: { label: "Refunded", cls: "warn" }, void: { label: "Void", cls: "" },
};
const PREVIEW = 5;

/** Billing: the plan and when it ends, transaction history, billing details, how payment works
 * (Razorpay only), and cancelling a paid plan. */
export default function Billing() {
  const tenantId = useTenantId();
  const me = useMe().data;
  const { isAdmin } = useTenantRole(me, tenantId);
  const base = `/api/tenants/${tenantId}`;
  const plan = useQuery({ queryKey: ["plan", tenantId], queryFn: () => api<PlanState>(`${base}/plan`) });
  const [dialog, setDialog] = useState<"plans" | "buy" | null>(null);
  const credits = useQuery({ queryKey: ["credits", tenantId], queryFn: () => api<CreditsState>(`${base}/credits`), enabled: dialog === "buy" });
  const p = plan.data;
  return (
    <BillingPage title="Billing" intro="Review your subscription and payment details">
      {plan.isError ? <p className="error small">{plan.error.message}</p> : !p ? <div className="bp-hero"><SkeletonRows rows={2} label="Loading your plan" /></div> : (
        <PlanSummary plan={p} isAdmin={isAdmin} onPlans={() => setDialog("plans")} onBuy={() => setDialog("buy")} />
      )}
      <Transactions tenantId={tenantId!} />
      <div className="bp-pair">
        <BillingInfo tenantId={tenantId!} isAdmin={isAdmin} />
        <Payments plan={p} />
      </div>
      {p?.paid_through && !p.next && <CancelPlan tenantId={tenantId!} plan={p} isAdmin={isAdmin} />}
      {dialog === "plans" && p && <PlansDialog tenantId={tenantId!} plan={p} isAdmin={isAdmin} onClose={() => setDialog(null)} />}
      {dialog === "buy" && credits.data && <BuyCreditsDialog tenantId={tenantId!} credits={credits.data} onClose={() => setDialog(null)} />}
    </BillingPage>
  );
}

function planEnd(p: PlanState): string {
  if (p.next && p.paid_through) return `${p.next.name} starts on ${utcDay(p.next.starts_at)}, when this month ends`;
  if (p.paid_through && p.cancelled_at) return `Cancelled. Your plan ends on ${utcDay(p.paid_through)}`;
  if (p.paid_through) return `Paid through ${utcDay(p.paid_through)}. Nothing renews by itself`;
  if (p.trial) return p.trial.ended ? `Your free trial ended on ${utcDay(p.trial.ends_at)}` : `Your free trial ends on ${utcDay(p.trial.ends_at)}`;
  if (p.plan_info?.price_inr_month === 0) return "Free plan, with no end date";
  return "Set up for you by PublishPDF";
}

function planStatus(p: PlanState): { label: string; cls: string } {
  if (p.trial) return p.trial.ended ? { label: "Trial ended", cls: "warn" } : { label: `${p.trial.days_left} ${p.trial.days_left === 1 ? "day" : "days"} left`, cls: "info" };
  if (p.paid_through && p.cancelled_at) return { label: "Cancelled", cls: "warn" };
  return { label: "Active", cls: "ok" };
}

/** The plan at the top of Billing: its name and state, what it costs, its pages and when it ends. */
function PlanSummary({ plan: p, isAdmin, onPlans, onBuy }: { plan: PlanState; isAdmin: boolean; onPlans: () => void; onBuy: () => void }) {
  const st = planStatus(p);
  const info = p.plan_info;
  const price = info?.price_inr_month;
  return (
    <section className="bp-hero" aria-label="Your plan">
      <div className="bp-hero-main">
        <span className="bp-chip lg" aria-hidden><IconLayers size={22} /></span>
        <div>
          <div className="bp-hero-eyebrow">Current plan</div>
          <div className="bp-hero-name">{info?.name ?? "Custom plan"} <span className={`bp-pill ${st.cls}`}>{st.label}</span></div>
          <div className="muted small">{planEnd(p)}</div>
        </div>
      </div>
      <dl className="bp-hero-facts">
        <div><dt>Price</dt><dd>{price ? <>{inr(price)}<span className="muted small"> / month</span></> : price === 0 ? "Free" : "Agreed with you"}</dd></div>
        <div><dt>{p.trial ? "Trial pages" : "Monthly pages"}</dt><dd>{p.allowance.limit === null ? "No limit" : `About ${pagesFor(p.allowance.limit).toLocaleString()}`}</dd></div>
        <div><dt>{p.paid_through ? (p.cancelled_at ? "Ends on" : "Paid through") : p.trial ? "Trial ends" : "Pages renew"}</dt>
          <dd>{utcDay(p.paid_through ?? p.trial?.ends_at ?? p.renews_on)}</dd></div>
      </dl>
      <div className="bp-hero-actions">
        <button type="button" className="primary pill" onClick={onPlans}>{p.trial ? "Choose a plan" : "Change plan"}</button>
        {isAdmin && <button type="button" className="secondary pill" onClick={onBuy}>Add pages</button>}
      </div>
    </section>
  );
}

function Transactions({ tenantId }: { tenantId: string }) {
  const [all, setAll] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const q = useQuery({ queryKey: ["transactions", tenantId, all],
    queryFn: () => api<{ total: number; items: Txn[] }>(`/api/tenants/${tenantId}/billing/transactions?limit=${all ? 200 : PREVIEW}`),
    placeholderData: (prev) => prev });
  return (
    <Section title="Transaction history" icon={<IconReceipt />} sub="Plan months and extra pages paid through Razorpay"
      action={q.data && q.data.total > PREVIEW && (
        <button type="button" className="secondary pill sm" onClick={() => setAll(!all)}>{all ? "Show fewer" : "View all"}</button>)}>
      {q.isError ? <p className="error small">{q.error.message}</p> : !q.data ? <SkeletonRows rows={3} label="Loading transactions" />
        : q.data.items.length === 0 ? (
          <div className="bp-empty">
            <span className="bp-empty-icon" aria-hidden><IconReceipt size={22} /></span>
            <strong>No transactions yet</strong>
            <span className="muted small">When you pay for a plan or extra pages, the receipt shows up here.</span>
          </div>
        ) : (
          <ul className="bp-list bp-txns">
            <li className="bp-txn-headrow" aria-hidden><span>Description</span><span>Status</span><span className="r">Amount</span><span /></li>
            {q.data.items.map((t) => {
              const s = STATUS[t.status];
              const isOpen = open === t.order_id;
              return (
                <li key={t.order_id} className="bp-txn">
                  <button type="button" className="bp-row bp-txn-row" aria-expanded={isOpen} onClick={() => setOpen(isOpen ? null : t.order_id)}>
                    <span className="bp-row-main">
                      <span className="bp-row-label"><span className="bp-row-icon sm" aria-hidden>{t.kind === "plan" ? <IconLayers size={14} /> : <IconCard size={14} />}</span>{t.title}</span>
                      <span className="bp-row-detail muted">{shortDate(t.at)}</span>
                    </span>
                    <span className={`bp-pill ${s.cls}`}>{s.label}</span>
                    <span className="bp-num bp-amount">{inr(t.amount_paise / 100, t.amount_paise % 100 ? 2 : 0)}</span>
                    <span className={`bp-chev${isOpen ? " open" : ""}`} aria-hidden><IconChevronRight /></span>
                  </button>
                  {isOpen && (
                    <dl className="bp-txn-detail small">
                      <dt>What</dt><dd>{t.kind === "plan" ? `${t.title} of the plan` : `About ${pagesFor(t.credits).toLocaleString()} pages added`}</dd>
                      {t.paid_through && <><dt>Paid through</dt><dd>{utcDay(t.paid_through)}</dd></>}
                      {t.reason && <><dt>Reason</dt><dd>{t.reason}</dd></>}
                      {t.refunded_at && <><dt>Refunded</dt><dd>{shortDate(t.refunded_at)}</dd></>}
                      {t.status === "void" && <><dt>Note</dt><dd>Checkout was closed before paying. Nothing was charged.</dd></>}
                      <dt>Payment ID</dt><dd><code>{t.payment_id ?? "–"}</code></dd>
                      <dt>Order ID</dt><dd><code>{t.order_id}</code></dd>
                    </dl>
                  )}
                </li>
              );
            })}
          </ul>
        )}
    </Section>
  );
}

const FIELDS: { key: keyof Profile; label: string; type?: string; auto?: string }[] = [
  { key: "email", label: "Billing email", type: "email", auto: "email" },
  { key: "name", label: "Name", auto: "organization" },
  { key: "address_line1", label: "Address line 1", auto: "address-line1" },
  { key: "address_line2", label: "Address line 2", auto: "address-line2" },
  { key: "city", label: "City", auto: "address-level2" },
  { key: "state", label: "State", auto: "address-level1" },
  { key: "postal_code", label: "PIN code", auto: "postal-code" },
  { key: "country", label: "Country", auto: "country-name" },
];

function address(p: Profile): string | null {
  const parts = [p.address_line1, p.address_line2, [p.city, p.state].filter(Boolean).join(", "), [p.postal_code, p.country].filter(Boolean).join(" ")]
    .filter((x) => x && x.trim());
  return parts.length ? parts.join(", ") : null;
}

function BillingInfo({ tenantId, isAdmin }: { tenantId: string; isAdmin: boolean }) {
  const qc = useQueryClient();
  const url = `/api/tenants/${tenantId}/billing/profile`;
  const q = useQuery({ queryKey: ["billing-profile", tenantId], queryFn: () => api<Profile>(url) });
  const [editing, setEditing] = useState(false);
  const [form, setForm] = useState<Record<string, string>>({});
  const save = useMutation({
    mutationFn: (body: Record<string, string>) => put<Profile>(url, Object.fromEntries(Object.entries(body).map(([k, v]) => [k, v.trim() || null]))),
    onSuccess: (out) => { qc.setQueryData(["billing-profile", tenantId], out); setEditing(false); },
  });
  const start = () => {
    setForm(Object.fromEntries(FIELDS.map((f) => [f.key, (q.data?.[f.key] as string | null) ?? ""])));
    save.reset();
    setEditing(true);
  };
  const submit = (e: FormEvent) => { e.preventDefault(); save.mutate(form); };
  const notSet = <span className="muted">Not set</span>;
  return (
    <Section title="Billing information" sub="Shown on your receipts"
      action={isAdmin && !editing && q.data && <button type="button" className="secondary pill sm bp-ib" onClick={start}><IconPencil size={13} /> Edit</button>}>
      {q.isError ? <p className="error small">{q.error.message}</p> : !q.data ? <SkeletonRows rows={3} label="Loading billing information" /> : editing ? (
        <form className="bp-form" onSubmit={submit}>
          {FIELDS.map((f) => (
            <label key={f.key} className={f.key.startsWith("address") ? "wide" : ""}>
              <span>{f.label}</span>
              <input type={f.type ?? "text"} autoComplete={f.auto} value={form[f.key] ?? ""} disabled={save.isPending}
                onChange={(e) => setForm({ ...form, [f.key]: e.target.value })} />
            </label>
          ))}
          {save.isError && <p className="error small wide">{save.error.message}</p>}
          <div className="bp-form-foot wide">
            <button type="button" className="secondary pill" disabled={save.isPending} onClick={() => setEditing(false)}>Cancel</button>
            <Button className="primary pill" type="submit" busy={save.isPending} busyLabel="Saving">Save</Button>
          </div>
        </form>
      ) : (
        <dl className="bp-fields">
          <div><dt>Billing email</dt><dd>{q.data.email ?? notSet}</dd></div>
          <div><dt>Name</dt><dd>{q.data.name ?? notSet}</dd></div>
          <div><dt>Billing address</dt><dd>{address(q.data) ?? notSet}</dd></div>
        </dl>
      )}
    </Section>
  );
}

/** How paying works: everything goes through Razorpay's checkout; nothing is kept here. */
function Payments({ plan }: { plan: PlanState | undefined }) {
  return (
    <Section title="Payments" icon={<IconShield size={17} />} sub="Through Razorpay's secure checkout">
      <ul className="bp-facts">
        <li><strong>One checkout for everything.</strong> <span className="muted">Plans and extra pages open Razorpay's checkout; you choose how to pay there.</span></li>
        <li><strong>Nothing stored here.</strong> <span className="muted">PublishPDF never sees or keeps your payment details. Razorpay handles them.</span></li>
        <li><strong>Nothing renews by itself.</strong> <span className="muted">Each plan month and each top-up of pages is a single payment, with a receipt in your transaction history.</span></li>
      </ul>
      {plan && !plan.payments_ready && <p className="callout info small bp-note">{PAY_OFF}</p>}
    </Section>
  );
}

function CancelPlan({ tenantId, plan, isAdmin }: { tenantId: string; plan: PlanState; isAdmin: boolean }) {
  const qc = useQueryClient();
  const [confirming, setConfirming] = useState(false);
  const cancel = useMutation({
    mutationFn: () => post<PlanState>(`/api/tenants/${tenantId}/plan/cancel`),
    onSuccess: (out) => { qc.setQueryData(["plan", tenantId], out); setConfirming(false); },
  });
  const name = plan.plan_info?.name ?? "your plan";
  return (
    <Section title="Cancel plan" className="bp-danger-zone">
      {plan.cancelled_at ? (
        <p className="bp-pad" role="status">Your {name} plan is cancelled. You keep its features until {utcDay(plan.paid_through!)}; then the
          workspace moves to the Free plan. Paying for another month keeps {name} going.</p>
      ) : (
        <Row label={<>If you cancel, {name} stays on until {utcDay(plan.paid_through!)}, the end of the month you paid for, and the
            workspace then moves to the Free plan. Nothing is refunded for the days left.</>}
          action={isAdmin && !confirming && (
            <button type="button" className="danger-solid pill" onClick={() => setConfirming(true)}>Cancel plan</button>)} />
      )}
      {confirming && (
        <div className="bp-confirm" role="alertdialog" aria-label="Cancel plan">
          <p style={{ margin: 0 }}>Cancel <strong>{name}</strong>? It stays on until {utcDay(plan.paid_through!)} and then ends.</p>
          <div className="bp-confirm-actions">
            <button type="button" className="secondary pill" disabled={cancel.isPending} onClick={() => setConfirming(false)}>Keep my plan</button>
            <Button className="danger-solid pill" busy={cancel.isPending} busyLabel="Cancelling" onClick={() => cancel.mutate()}>Yes, cancel plan</Button>
          </div>
        </div>
      )}
      {cancel.isError && <p className="error small">{cancel.error.message}</p>}
    </Section>
  );
}
