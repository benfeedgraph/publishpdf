/* The building blocks of the Usage, Plans and Billing pages: summary tiles with a meter, titled
 * card sections, rows with a right-aligned action, a switch, a dialog, and the two dialogs the
 * pages open (the plans when the trial stops something, and buying a credit pack through Razorpay). */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { type ReactNode, useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Link } from "react-router-dom";
import { api, post, useTenantRole } from "../api";
import { useMe } from "../App";
import { billingPlansPath } from "../paths";
import { useWorkspaceSlug } from "../workspace";
import { type Order, payOrder } from "../checkout";
import { ChangePlanCard, inr, type PlanState } from "../pages/Credits";
import { IconClose } from "./Icons";
import { Button } from "./Spinner";

export interface Pack { credits: number; price_inr: number; per_credit_inr: number }
export interface AutoReload { enabled: boolean; below: number | null; pack: number | null; charging: boolean; note: string }
export interface CreditsState { balance: number; packs: Pack[]; payments_ready: boolean; auto_reload: AutoReload }

export function BillingPage({ title, intro, children }: { title: string; intro: string; children: ReactNode }) {
  return (
    <div className="billing-page">
      <header className="bp-head">
        <h1>{title}</h1>
        <p className="muted">{intro}</p>
      </header>
      {children}
    </div>
  );
}

/** A titled card. `icon` sits in a tinted chip before the title; `sub` is a line under it. */
export function Section({ title, sub, icon, action, children, id, className = "" }: {
  title: string; sub?: ReactNode; icon?: ReactNode; action?: ReactNode; children: ReactNode; id?: string; className?: string;
}) {
  const auto = useId();
  const hid = id ?? auto;
  return (
    <section className={`bp-section ${className}`} aria-labelledby={hid}>
      <div className="bp-section-head">
        {icon && <span className="bp-chip" aria-hidden>{icon}</span>}
        <div className="bp-section-title">
          <h2 id={hid}>{title}</h2>
          {sub && <p className="muted">{sub}</p>}
        </div>
        {action && <div className="bp-section-action">{action}</div>}
      </div>
      <div className="bp-section-body">{children}</div>
    </section>
  );
}

/** A summary tile: what it is, the figure, a line under it, and an action or meter at the foot. */
export function Stat({ icon, label, value, unit, sub, foot, tone }: {
  icon: ReactNode; label: string; value: ReactNode; unit?: ReactNode; sub?: ReactNode; foot?: ReactNode; tone?: "accent";
}) {
  return (
    <div className={`bp-stat${tone ? ` ${tone}` : ""}`}>
      <div className="bp-stat-head"><span className="bp-chip" aria-hidden>{icon}</span><span className="bp-stat-label">{label}</span></div>
      <div className="bp-stat-value">{value}{unit && <span className="bp-stat-unit">{unit}</span>}</div>
      {sub && <div className="bp-stat-sub">{sub}</div>}
      {foot && <div className="bp-stat-foot">{foot}</div>}
    </div>
  );
}

/** How much of an allowance is left, coloured as it runs low (under 50% amber, under 20% red). */
export function Meter({ left, label }: { left: number; label: string }) {
  const tone = left < 20 ? "low" : left < 50 ? "mid" : "";
  return <div className={`bp-bar ${tone}`} role="img" aria-label={label}><span style={{ width: `${Math.max(0, Math.min(100, left))}%` }} /></div>;
}

/** One line of a section: what it is on the left, its action on the right. */
export function Row({ label, detail, action, className = "" }: { label: ReactNode; detail?: ReactNode; action?: ReactNode; className?: string }) {
  return (
    <div className={`bp-row ${className}`}>
      <div className="bp-row-main">
        <div className="bp-row-label">{label}</div>
        {detail && <div className="bp-row-detail muted">{detail}</div>}
      </div>
      {action && <div className="bp-row-action">{action}</div>}
    </div>
  );
}

export function Toggle({ on, onChange, label, disabled }: { on: boolean; onChange: (v: boolean) => void; label: string; disabled?: boolean }) {
  return (
    <button type="button" role="switch" aria-checked={on} aria-label={label} disabled={disabled}
      className={`bp-switch${on ? " on" : ""}`} onClick={() => onChange(!on)}>
      <span className="bp-knob" />
    </button>
  );
}

export function Modal({ title, onClose, children, wide }: { title: string; onClose: () => void; children: ReactNode; wide?: boolean }) {
  const ref = useRef<HTMLDivElement>(null);
  const hid = useId();
  // The latest onClose, so a parent's re-render doesn't move focus back to the dialog.
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    ref.current?.focus();
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") close.current(); };
    document.addEventListener("keydown", key);
    return () => { document.removeEventListener("keydown", key); before?.focus?.(); };
  }, []);
  // On the page itself, so the card or panel it is opened from doesn't style or clip it.
  return createPortal(
    <div className="bp-overlay" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className={`bp-dialog${wide ? " wide" : ""}`} role="dialog" aria-modal="true" aria-labelledby={hid} tabIndex={-1} ref={ref}>
        <div className="bp-dialog-head">
          <h2 id={hid}>{title}</h2>
          <button type="button" className="bp-icon-btn" onClick={onClose} aria-label="Close"><IconClose /></button>
        </div>
        {children}
      </div>
    </div>,
    document.body,
  );
}

/** Asked when the free trial doesn't allow what was tried (an upload after the trial, a fourth
 *  PDF in a day, a long PDF's later pages): why, and the plans to choose from. */
export function UpgradeDialog({ tenantId, reason, title = "Upgrade to keep going", tone = "warn", onClose }: {
  tenantId: string; reason: ReactNode; title?: string; tone?: "warn" | "info"; onClose: () => void;
}) {
  const me = useMe().data;
  const { isAdmin } = useTenantRole(me, tenantId);
  const ws = useWorkspaceSlug();
  const plan = useQuery({ queryKey: ["plan", tenantId], queryFn: () => api<PlanState>(`/api/tenants/${tenantId}/plan`) });
  return (
    <Modal title={title} onClose={onClose} wide>
      <div className={`callout ${tone} upgrade-reason`} role={tone === "warn" ? "alert" : "status"}>{reason}</div>
      {!isAdmin && <p className="muted small">Ask an admin of this workspace to choose a plan.</p>}
      {plan.data ? <ChangePlanCard tenantId={tenantId} data={plan.data} isAdmin={isAdmin} />
        : plan.isError ? <p className="error">{plan.error.message}</p> : <p className="muted small">Loading plans…</p>}
      <p className="small upgrade-more">
        <Link to={billingPlansPath(ws)} onClick={onClose}>Compare plans and top-ups</Link> · <a href="/pricing" target="_blank" rel="noreferrer">Pricing page</a>
      </p>
    </Modal>
  );
}

type Notice = { kind: "info" | "ok" | "bad"; body: ReactNode } | null;
interface PackPaid { counted: boolean; credits: CreditsState; plan_state: PlanState }

/** Pick a credit pack and pay for it: Continue opens Razorpay's checkout straight away. The server prices the
 * pack; the credits are added only after it has checked Razorpay's signature. A failed or
 * closed checkout says so, adds nothing, and Pay tries again with a new order. */
export function BuyCreditsDialog({ tenantId, credits, onClose }: { tenantId: string; credits: CreditsState; onClose: () => void }) {
  const qc = useQueryClient();
  const base = `/api/tenants/${tenantId}`;
  const [pick, setPick] = useState<number | null>(credits.packs[0]?.credits ?? null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<Notice>(null);
  const chosen = credits.packs.find((p) => p.credits === pick) ?? null;
  const refresh = () => {
    for (const k of ["credits", "plan", "transactions", "credit-history", "payment-methods"]) qc.invalidateQueries({ queryKey: [k, tenantId] });
  };

  async function pay() {
    if (!chosen) return;
    setNotice(null);
    setBusy(true);
    let order: Order;
    try {
      order = await post<Order>(`${base}/credits/checkout`, { credits: chosen.credits });
    } catch (e) {
      setBusy(false);
      setNotice({ kind: "bad", body: (e as Error).message });
      return;
    }
    await payOrder<PackPaid>(base, order, {
      paid: (out) => {
        setBusy(false);
        qc.setQueryData(["credits", tenantId], out.credits);
        qc.setQueryData(["plan", tenantId], out.plan_state);
        refresh();
        setNotice({ kind: "ok", body: <><strong>Payment received.</strong> {chosen.credits.toLocaleString()} credits were added; your balance is
          now {out.credits.balance.toLocaleString()} credits.</> });
      },
      failed: (why) => {
        setNotice({ kind: "bad", body: <><strong>The payment didn't go through.</strong> {why} No credits were added. If money left
          your account, Razorpay refunds it automatically.</> });
      },
      closed: (afterFailure) => {
        setBusy(false);
        // Closed without paying: said in the same words as a plan's closed checkout.
        if (!afterFailure) setNotice({ kind: "info", body: "Checkout closed. You weren't charged and no credits were added; you can pay again." });
        refresh();
      },
      error: (m) => { setBusy(false); setNotice({ kind: "bad", body: m }); refresh(); },
    });
  }

  return (
    <Modal title="Buy credits" onClose={onClose}>
      <p className="muted small" style={{ marginTop: 0 }}>
        Bought credits are used after your plan's monthly credits run out, and they don't expire. Pay by card, UPI or netbanking
        through Razorpay; you can save your card or UPI ID there for next time.
      </p>
      {credits.packs.length === 0 ? (
        <p className="callout info small">Credit packs aren't on sale yet.</p>
      ) : (
        <div className="bp-packs" role="radiogroup" aria-label="Credit packs">
          {credits.packs.map((p) => (
            <label key={p.credits} className={`bp-pack${pick === p.credits ? " on" : ""}`}>
              <input type="radio" name="pack" checked={pick === p.credits} disabled={busy} onChange={() => { setPick(p.credits); setNotice(null); }} />
              <span className="bp-pack-n">{p.credits.toLocaleString()} credits</span>
              <span className="bp-pack-p">{inr(p.price_inr)}</span>
              <span className="muted small">{inr(p.per_credit_inr, 2)} per credit</span>
            </label>
          ))}
        </div>
      )}
      {notice && <div className={`callout ${notice.kind} small`} role="status" style={{ margin: "14px 0 0" }}>{notice.body}</div>}
      <div className="bp-dialog-foot">
        <button type="button" className="secondary pill" disabled={busy} onClick={onClose}>Close</button>
        <Button className="primary pill" busy={busy} busyLabel="Opening Razorpay checkout" disabled={!chosen || !credits.payments_ready}
          onClick={() => { void pay(); }}>
          {chosen ? `Continue to pay ${inr(chosen.price_inr)}` : "Continue"}
        </Button>
      </div>
      {!credits.payments_ready && <p className="muted small" style={{ margin: "8px 0 0" }}>Payments aren't set up on this platform yet.</p>}
    </Modal>
  );
}

export const shortDate = (iso: string) => new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });

/** "24d 5h" until a moment; "less than an hour" when it's close. */
export function timeUntil(iso: string, now = Date.now()): string {
  const ms = Math.max(0, new Date(iso).getTime() - now);
  const d = Math.floor(ms / 86_400_000);
  const h = Math.floor((ms % 86_400_000) / 3_600_000);
  if (d === 0 && h === 0) return "less than an hour";
  return d > 0 ? `${d}d ${h}h` : `${h}h`;
}
