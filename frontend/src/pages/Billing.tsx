import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useEffect, useRef, useState } from "react";
import { api, del, post, put, useTenantRole } from "../api";
import { useMe } from "../App";
import { useLocation } from "react-router-dom";
import {
  BillingPage, BuyCreditsDialog, type CreditsState, Modal, Row, Section, shortDate,
} from "../components/BillingUi";
import { PlanCards } from "../components/PlanCards";
import { IconCard, IconChevronRight, IconMore } from "../components/Icons";
import { Button, SkeletonRows } from "../components/Spinner";
import { inr, type PlanState, utcDay } from "./Credits";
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
interface Method {
  id: number; method: string; brand: string | null; last4: string | null; vpa: string | null;
  expiry_month: number | null; expiry_year: number | null; recurring: boolean; is_default: boolean;
}
interface Methods { methods: Method[]; synced: boolean | null; payments_ready: boolean }

const STATUS: Record<Txn["status"], { label: string; cls: string }> = {
  paid: { label: "Paid", cls: "ok" }, failed: { label: "Failed", cls: "bad" },
  refunded: { label: "Refunded", cls: "warn" }, void: { label: "Void", cls: "" },
};
const PREVIEW = 5;

/** Billing: the plan and when it ends with the plans to move to, transaction history, billing details, the payment
 * methods Razorpay saved, and cancelling the plan. */
export default function Billing() {
  const tenantId = useTenantId();
  const me = useMe().data;
  const { isAdmin } = useTenantRole(me, tenantId);
  const base = `/api/tenants/${tenantId}`;
  const plan = useQuery({ queryKey: ["plan", tenantId], queryFn: () => api<PlanState>(`${base}/plan`) });
  const [dialog, setDialog] = useState<"buy" | null>(null);
  const credits = useQuery({ queryKey: ["credits", tenantId], queryFn: () => api<CreditsState>(`${base}/credits`), enabled: dialog === "buy" });
  const p = plan.data;
  // Links to the plans (the trial banner, the plan pop-ups, the Domain page) land on them.
  const { hash } = useLocation();
  useEffect(() => {
    if (hash === "#plans" && p) document.getElementById("plans")?.scrollIntoView({ block: "start" });
  }, [hash, p]);
  return (
    <BillingPage title="Billing" intro="Review your subscription and payment details">
      <Section title="Plan" id="plans">
        {plan.isError ? <p className="error small">{plan.error.message}</p> : !p ? <SkeletonRows rows={1} label="Loading your plan" /> : (
          <>
            <Row label={<strong>{p.plan_info?.name ?? "No plan yet"}</strong>} detail={planEnd(p)} />
            <PlanCards tenantId={tenantId!} data={p} />
          </>
        )}
      </Section>
      <Transactions tenantId={tenantId!} />
      <BillingInfo tenantId={tenantId!} isAdmin={isAdmin} />
      <PaymentMethods tenantId={tenantId!} isAdmin={isAdmin} onBuy={() => setDialog("buy")} />
      {p && <CancelPlan tenantId={tenantId!} plan={p} isAdmin={isAdmin} />}
      {dialog === "buy" && credits.data && <BuyCreditsDialog tenantId={tenantId!} credits={credits.data} onClose={() => setDialog(null)} />}
    </BillingPage>
  );
}

function planEnd(p: PlanState): string {
  if (p.trial?.ended) return `Your free period is over. It ended on ${utcDay(p.trial.ends_at)}`;
  if (p.trial) return `${p.trial.days_left} ${p.trial.days_left === 1 ? "day" : "days"} left. The free trial ends on ${utcDay(p.trial.ends_at)}`;
  if (p.paid_through && p.cancelled_at) return `Cancelled. Your plan ends on ${utcDay(p.paid_through)}`;
  if (p.paid_through) return `Your plan will expire on ${utcDay(p.paid_through)}`;
  if (p.plan_info?.price_inr_month === 0) return "Free plan, with no end date";
  if (p.plan_info) return "Set up by your PublishPDF contact; it runs until they change it";
  return "Your PublishPDF contact's limit applies";
}

function Transactions({ tenantId }: { tenantId: string }) {
  const [all, setAll] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const q = useQuery({ queryKey: ["transactions", tenantId, all],
    queryFn: () => api<{ total: number; items: Txn[] }>(`/api/tenants/${tenantId}/billing/transactions?limit=${all ? 200 : PREVIEW}`),
    placeholderData: (prev) => prev });
  return (
    <Section title="Transaction history"
      action={q.data && q.data.total > PREVIEW && (
        <button type="button" className="secondary pill sm" onClick={() => setAll(!all)}>{all ? "Show fewer" : "View all"}</button>)}>
      {q.isError ? <p className="error small">{q.error.message}</p> : !q.data ? <SkeletonRows rows={3} label="Loading transactions" />
        : q.data.items.length === 0 ? <p className="muted bp-empty">No transactions yet</p> : (
          <ul className="bp-list">
            {q.data.items.map((t) => {
              const s = STATUS[t.status];
              const isOpen = open === t.order_id;
              return (
                <li key={t.order_id} className="bp-txn">
                  <button type="button" className="bp-row bp-txn-row" aria-expanded={isOpen} onClick={() => setOpen(isOpen ? null : t.order_id)}>
                    <span className="bp-row-main">
                      <span className="bp-row-label">{t.title}</span>
                      <span className="bp-row-detail muted">{shortDate(t.at)}</span>
                    </span>
                    <span className={`bp-pill ${s.cls}`}>{s.label}</span>
                    <span className="bp-num bp-amount">{inr(t.amount_paise / 100, t.amount_paise % 100 ? 2 : 0)}</span>
                    <span className={`bp-chev${isOpen ? " open" : ""}`} aria-hidden><IconChevronRight /></span>
                  </button>
                  {isOpen && (
                    <dl className="bp-txn-detail small">
                      <dt>What</dt><dd>{t.kind === "plan" ? `${t.title} of the plan` : `${t.credits.toLocaleString()} AI credits added to your balance`}</dd>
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
    <Section title="Billing information"
      action={isAdmin && !editing && q.data && <button type="button" className="secondary pill sm" onClick={start}>Edit</button>}>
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
        <>
          <Row label="Billing email" action={<span className="bp-value">{q.data.email ?? notSet}</span>} />
          <Row label="Name" action={<span className="bp-value">{q.data.name ?? notSet}</span>} />
          <Row label="Billing address" action={<span className="bp-value">{address(q.data) ?? notSet}</span>} />
        </>
      )}
    </Section>
  );
}

function methodName(m: Method): string {
  if (m.method === "card") return `${m.brand ?? "Card"} •••• ${m.last4 ?? ""}`.trim();
  if (m.method === "upi") return m.vpa ? `UPI · ${m.vpa}` : "UPI";
  const kind = { emandate: "Bank mandate", netbanking: "Netbanking", wallet: "Wallet", nach: "Bank mandate" }[m.method] ?? m.method;
  return m.brand ? `${kind} · ${m.brand}` : kind;
}

function PaymentMethods({ tenantId, isAdmin, onBuy }: { tenantId: string; isAdmin: boolean; onBuy: () => void }) {
  const qc = useQueryClient();
  const base = `/api/tenants/${tenantId}/billing/payment-methods`;
  const q = useQuery({ queryKey: ["payment-methods", tenantId], queryFn: () => api<Methods>(base) });
  const [menu, setMenu] = useState<number | null>(null);
  const [removing, setRemoving] = useState<Method | null>(null);
  const [adding, setAdding] = useState(false);
  const act = useMutation({
    mutationFn: ({ m, what }: { m: Method; what: "remove" | "default" }) =>
      what === "remove" ? del<Methods>(`${base}/${m.id}`) : post<Methods>(`${base}/${m.id}/default`),
    onSuccess: (out) => { qc.setQueryData(["payment-methods", tenantId], out); setRemoving(null); setMenu(null); },
  });
  const menuRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (menu === null) return;
    const away = (e: MouseEvent) => { if (!menuRef.current?.contains(e.target as Node)) setMenu(null); };
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") setMenu(null); };
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", key);
    return () => { document.removeEventListener("mousedown", away); document.removeEventListener("keydown", key); };
  }, [menu]);
  return (
    <Section title="Payment methods"
      action={isAdmin && <button type="button" className="secondary pill sm" onClick={() => setAdding(true)}>Add new</button>}>
      {q.isError ? <p className="error small">{q.error.message}</p> : !q.data ? <SkeletonRows rows={2} label="Loading payment methods" /> : (
        <>
          {q.data.synced === false && <p className="callout warn small">Razorpay didn't answer just now, so this is the list it gave last time.</p>}
          {q.data.methods.length === 0 ? <p className="muted bp-empty">No saved payment methods</p> : (
            <ul className="bp-list">
              {q.data.methods.map((m) => (
                <li key={m.id} className="bp-row">
                  <span className="bp-method-icon" aria-hidden><IconCard /></span>
                  <div className="bp-row-main">
                    <div className="bp-row-label">{methodName(m)} {m.is_default && <span className="bp-pill info">Default</span>}</div>
                    {m.expiry_month && m.expiry_year && <div className="bp-row-detail muted">Expires {String(m.expiry_month).padStart(2, "0")}/{m.expiry_year}</div>}
                  </div>
                  {isAdmin && (
                    <div className="bp-row-action bp-menu-wrap" ref={menu === m.id ? menuRef : undefined}>
                      <button type="button" className="bp-icon-btn" aria-haspopup="menu" aria-expanded={menu === m.id}
                        aria-label={`Options for ${methodName(m)}`} onClick={() => setMenu(menu === m.id ? null : m.id)}><IconMore /></button>
                      {menu === m.id && (
                        <div className="bp-menu" role="menu">
                          {!m.is_default && <button type="button" role="menuitem" onClick={() => act.mutate({ m, what: "default" })}>Make default</button>}
                          <button type="button" role="menuitem" className="danger" onClick={() => { setRemoving(m); setMenu(null); }}>Remove</button>
                        </div>
                      )}
                    </div>
                  )}
                </li>
              ))}
            </ul>
          )}
          {removing && (
            <div className="bp-confirm" role="alertdialog" aria-label="Remove payment method">
              <p style={{ margin: 0 }}>Remove <strong>{methodName(removing)}</strong>? Razorpay deletes the saved {removing.method === "upi" ? "UPI ID" : "card"}, and it
                can't be charged again.</p>
              <div className="bp-confirm-actions">
                <button type="button" className="secondary pill" disabled={act.isPending} onClick={() => setRemoving(null)}>Keep it</button>
                <Button className="danger-solid pill" busy={act.isPending} busyLabel="Removing" onClick={() => act.mutate({ m: removing, what: "remove" })}>Remove</Button>
              </div>
            </div>
          )}
          {act.isError && <p className="error small">{act.error.message}</p>}
        </>
      )}
      {adding && (
        <Modal title="Add a payment method" onClose={() => setAdding(false)}>
          <p style={{ marginTop: 0 }}>Razorpay saves a card or UPI ID when you pay: tick <strong>Save</strong> in Razorpay's checkout and it shows up
            here. PublishPDF never sees or keeps your card number; only Razorpay's reference, the card network and its last 4 digits (or
            your UPI ID).</p>
          <div className="bp-dialog-foot">
            <button type="button" className="secondary pill" onClick={() => setAdding(false)}>Close</button>
            <button type="button" className="primary pill" disabled={!q.data?.payments_ready} onClick={() => { setAdding(false); onBuy(); }}>Buy credits</button>
          </div>
          {q.data && !q.data.payments_ready && <p className="muted small" style={{ margin: "8px 0 0" }}>Payments aren't set up on this platform yet.</p>}
        </Modal>
      )}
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
  const paid = !!plan.paid_through;
  return (
    <Section title="Cancel plan">
      {plan.cancelled_at && plan.paid_through ? (
        <p className="bp-pad" role="status">Your {name} plan is cancelled. You keep its features until {utcDay(plan.paid_through)}; then the
          workspace moves to the Free plan. Paying for another month keeps {name} going.</p>
      ) : (
        <Row label={paid
          ? <>If you cancel, access to your plan features ends on {utcDay(plan.paid_through!)}, at the end of the month you paid for. The
              workspace then moves to the Free plan. Nothing is refunded for the days left.</>
          : <span className="muted">There's no paid plan to cancel. {plan.plan_info && plan.plan_info.price_inr_month !== 0
            ? "A plan your PublishPDF contact set up is changed by them." : ""}</span>}
          action={isAdmin && paid && !confirming && (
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
