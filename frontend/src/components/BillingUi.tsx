/* The list-style building blocks of the Usage and Billing pages: a titled section with a thin
 * rule under its title, rows with a right-aligned action, a switch, a dialog, and the two
 * dialogs both pages open (the plans, and buying a credit pack through Razorpay). */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { type ReactNode, useEffect, useId, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api, post, useTenantRole } from "../api";
import { useMe } from "../App";
import { workspacePath } from "../paths";
import { useWorkspaceSlug } from "../workspace";
import { type Order, payOrder } from "../checkout";
import { ChangePlanCard, inr, type PlanState } from "../pages/Credits";
import { IconClose } from "./Icons";
import { type PayMethod, PayMethodChooser } from "./PayMethodChooser";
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

export function Section({ title, action, children, id }: { title: string; action?: ReactNode; children: ReactNode; id?: string }) {
  const auto = useId();
  const hid = id ?? auto;
  return (
    <section className="bp-section" aria-labelledby={hid}>
      <div className="bp-section-head">
        <h2 id={hid}>{title}</h2>
        {action}
      </div>
      {children}
    </section>
  );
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
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    ref.current?.focus();
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    document.addEventListener("keydown", key);
    return () => { document.removeEventListener("keydown", key); before?.focus?.(); };
  }, [onClose]);
  return (
    <div className="bp-overlay" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className={`bp-dialog${wide ? " wide" : ""}`} role="dialog" aria-modal="true" aria-labelledby={hid} tabIndex={-1} ref={ref}>
        <div className="bp-dialog-head">
          <h2 id={hid}>{title}</h2>
          <button type="button" className="bp-icon-btn" onClick={onClose} aria-label="Close"><IconClose /></button>
        </div>
        {children}
      </div>
    </div>
  );
}

export function PlansDialog({ tenantId, plan, isAdmin, onClose }: { tenantId: string; plan: PlanState; isAdmin: boolean; onClose: () => void }) {
  return (
    <Modal title="Plans" onClose={onClose} wide>
      <ChangePlanCard tenantId={tenantId} data={plan} isAdmin={isAdmin} />
    </Modal>
  );
}

/** Asked when the free trial doesn't allow what was tried (an upload after the trial, a fourth
 *  PDF in a day, a long PDF's later pages): why, and the plans to choose from. */
export function UpgradeDialog({ tenantId, reason, onClose }: { tenantId: string; reason: string; onClose: () => void }) {
  const me = useMe().data;
  const { isAdmin } = useTenantRole(me, tenantId);
  const ws = useWorkspaceSlug();
  const plan = useQuery({ queryKey: ["plan", tenantId], queryFn: () => api<PlanState>(`/api/tenants/${tenantId}/plan`) });
  return (
    <Modal title="Upgrade to keep going" onClose={onClose} wide>
      <div className="callout warn upgrade-reason" role="alert">{reason}</div>
      {!isAdmin && <p className="muted small">Ask an admin of this workspace to choose a plan.</p>}
      {plan.data ? <ChangePlanCard tenantId={tenantId} data={plan.data} isAdmin={isAdmin} />
        : plan.isError ? <p className="error">{plan.error.message}</p> : <p className="muted small">Loading plans…</p>}
      <p className="small upgrade-more">
        <Link to={workspacePath(ws, "plans")} onClick={onClose}>Compare plans and top-ups</Link> · <a href="/pricing" target="_blank" rel="noreferrer">Pricing page</a>
      </p>
    </Modal>
  );
}

type Notice = { kind: "info" | "ok" | "bad"; body: ReactNode } | null;
interface PackPaid { counted: boolean; credits: CreditsState; plan_state: PlanState }

/** Pick a credit pack, choose how to pay, and pay for it with Razorpay. The server prices the
 * pack; the credits are added only after it has checked Razorpay's signature. A failed or
 * closed checkout says so, adds nothing, and Pay tries again with a new order. */
export function BuyCreditsDialog({ tenantId, credits, onClose }: { tenantId: string; credits: CreditsState; onClose: () => void }) {
  const qc = useQueryClient();
  const base = `/api/tenants/${tenantId}`;
  const [pick, setPick] = useState<number | null>(credits.packs[0]?.credits ?? null);
  const [step, setStep] = useState<"pack" | "method">("pack");
  const [method, setMethod] = useState<PayMethod | null>("razorpay");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<Notice>(null);
  const chosen = credits.packs.find((p) => p.credits === pick) ?? null;
  const refresh = () => {
    for (const k of ["credits", "plan", "transactions", "credit-history", "payment-methods"]) qc.invalidateQueries({ queryKey: [k, tenantId] });
  };

  async function pay() {
    if (!chosen || method !== "razorpay") return;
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

  if (step === "method" && chosen) {
    return (
      <Modal title="Buy credits" onClose={onClose}>
        <p className="bp-paysum"><strong>{chosen.credits.toLocaleString()} credits</strong><span>{inr(chosen.price_inr)}</span></p>
        <PayMethodChooser value={method} onChange={setMethod} disabled={busy} />
        {notice && <div className={`callout ${notice.kind} small`} role="status" style={{ margin: "14px 0 0" }}>{notice.body}</div>}
        <div className="bp-dialog-foot">
          <button type="button" className="secondary pill" disabled={busy} onClick={() => { setStep("pack"); setNotice(null); }}>Back</button>
          <Button className="primary pill" busy={busy} busyLabel="Opening Razorpay checkout" disabled={method !== "razorpay" || !credits.payments_ready}
            onClick={() => { void pay(); }}>
            {`Pay ${inr(chosen.price_inr)}`}
          </Button>
        </div>
      </Modal>
    );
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
              <input type="radio" name="pack" checked={pick === p.credits} onChange={() => setPick(p.credits)} />
              <span className="bp-pack-n">{p.credits.toLocaleString()} credits</span>
              <span className="bp-pack-p">{inr(p.price_inr)}</span>
              <span className="muted small">{inr(p.per_credit_inr, 2)} per credit</span>
            </label>
          ))}
        </div>
      )}
      <div className="bp-dialog-foot">
        <button type="button" className="secondary pill" onClick={onClose}>Close</button>
        <button type="button" className="primary pill" disabled={!chosen || !credits.payments_ready} onClick={() => setStep("method")}>
          Continue
        </button>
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
