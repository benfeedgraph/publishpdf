import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { api, post, useTenantRole } from "../api";
import { useMe } from "../App";
import { billingPlansPath } from "../links";
import { inr, type PlanState, usePlanCheckout } from "../pages/Credits";
import { inrPrice, PUBLIC_PLANS, TRIAL, type PublicPlan } from "../pricing";
import { useWorkspaceSlug } from "../workspace";
import { Modal } from "./BillingUi";
import { IconCheckCircle } from "./Icons";
import { type PayMethod, PayMethodChooser } from "./PayMethodChooser";
import { Button } from "./Spinner";

/** The plans as the pricing page shows them, with the workspace's own plan marked and a way to
 *  move to another: Razorpay checkout where payments are set up for that plan, else a request
 *  to PublishPDF (Enterprise always). `only`: the plans to show (default: all four). */
export function PlanCards({ tenantId, data, only }: { tenantId: string; data: PlanState; only?: PublicPlan["key"][] }) {
  const me = useMe().data;
  const { isAdmin } = useTenantRole(me, tenantId);
  const qc = useQueryClient();
  const { notice, setNotice, busy, pay } = usePlanCheckout(tenantId);
  const [choosing, setChoosing] = useState<string | null>(null);
  const [method, setMethod] = useState<PayMethod | null>("razorpay");
  const [msg, setMsg] = useState<string | null>(null);
  const ask = useMutation({
    mutationFn: (key: string) => post(`/api/tenants/${tenantId}/plan/request`, { plan: key }),
    onSuccess: () => { setMsg("Request sent. Your PublishPDF contact will set up the plan and let you know."); qc.invalidateQueries({ queryKey: ["plan", tenantId] }); },
    onError: (e: Error) => setMsg(e.message),
  });
  const plans = PUBLIC_PLANS.filter((p) => !only || only.includes(p.key));
  const server = (key: string) => data.plans.find((x) => x.key === key);
  const chosen = choosing ? server(choosing) ?? null : null;

  return (
    <div className="plan-cards">
      {notice && <div className={`callout ${notice.kind} small`} role="status">{notice.body}</div>}
      <div className={`pc-grid n${plans.length}`}>
        {plans.map((p) => {
          const current = data.plan === p.key;
          const requested = data.requested === p.key;
          const look = p.popular ? "primary" : "secondary";
          let action: ReactNode = null;
          if (current) action = <button type="button" className="secondary lg" disabled>Your current plan</button>;
          else if (p.key === "free") action = null;
          else if (!isAdmin) action = <button type="button" className={`${look} lg`} disabled title="Ask an admin of this workspace">{p.cta}</button>;
          else if (server(p.key)?.payable) action = (
            <button type="button" className={`${look} lg`} disabled={busy} onClick={() => { setNotice(null); setMsg(null); setChoosing(p.key); }}>{p.cta}</button>
          );
          else action = (
            <Button className={`${look} lg`} disabled={requested} busy={ask.isPending && ask.variables === p.key} busyLabel="Sending request"
              onClick={() => ask.mutate(p.key)}>{requested ? "Requested" : p.cta}</Button>
          );
          return (
            <div key={p.key} className={`pc-plan${p.popular ? " popular" : ""}${current ? " current" : ""}`}>
              {(current || p.popular) && <span className="pc-badge">{current ? "Your plan" : "Most popular"}</span>}
              <h3>{p.name}</h3>
              <p className="pc-blurb">{p.blurb}</p>
              <div className="pc-price">
                {p.inr === null ? <strong>Custom</strong> : p.inr === 0 ? <strong>Free</strong> : <><strong>{inrPrice(p.inr)}</strong><span>/ month + GST</span></>}
              </div>
              <p className="pc-usd">{p.usd ? `$${p.usd} / month for international customers` : p.inr === 0 ? `For ${TRIAL.days} days, no card needed` : "Priced for your allowance"}</p>
              <p className="pc-credits"><strong>{p.credits}</strong><span>{p.buys}</span></p>
              <ul>{p.features.map((f) => <li key={f}><IconCheckCircle size={16} />{f}</li>)}</ul>
              {action}
            </div>
          );
        })}
      </div>
      {!isAdmin && <p className="muted small" style={{ margin: 0 }}>Ask an admin of this workspace to choose a plan.</p>}
      {chosen && isAdmin && (
        <div className="pay-choose" role="region" aria-label="Choose how to pay">
          <p className="bp-paysum"><strong>{chosen.name} · 1 month</strong>{chosen.price_inr_month !== null && <span>{inr(chosen.price_inr_month)}</span>}</p>
          <PayMethodChooser value={method} onChange={setMethod} disabled={busy} />
          <div className="pay-actions">
            <button type="button" className="secondary lg" disabled={busy} onClick={() => { setChoosing(null); setNotice(null); }}>Back</button>
            <Button className="primary lg" busy={busy} busyLabel="Opening Razorpay checkout" disabled={method !== "razorpay"}
              onClick={() => { void pay(chosen.key, () => setChoosing(null)); }}>
              Pay{chosen.price_inr_month !== null && ` ${inr(chosen.price_inr_month)}`}
            </Button>
          </div>
        </div>
      )}
      {msg && <p className="small" role="status" style={{ margin: 0 }}>{msg}</p>}
    </div>
  );
}

/** The paid plans in a pop-up, with why it opened: a report was published, the free period is
 *  over, or a reader reached the pages the free trial locked. */
export function PlansPopup({ tenantId, title, children, tone = "info", onClose }: {
  tenantId: string; title: string; children?: ReactNode; tone?: "info" | "warn"; onClose: () => void;
}) {
  const ws = useWorkspaceSlug();
  const plan = useQuery({ queryKey: ["plan", tenantId], queryFn: () => api<PlanState>(`/api/tenants/${tenantId}/plan`) });
  return (
    <Modal title={title} onClose={onClose} wide>
      {children && <div className={`callout ${tone} upgrade-reason`} role={tone === "warn" ? "alert" : "status"}>{children}</div>}
      {plan.data ? <PlanCards tenantId={tenantId} data={plan.data} only={["starter", "pro", "enterprise"]} />
        : plan.isError ? <p className="error">{plan.error.message}</p> : <p className="muted small">Loading plans…</p>}
      <p className="small upgrade-more">
        <Link to={billingPlansPath(ws)} onClick={onClose}>All plans in Billing</Link> · <a href="/pricing" target="_blank" rel="noreferrer">Pricing page</a>
      </p>
    </Modal>
  );
}

/** Asked when the free trial doesn't allow what was tried (an upload after the trial, a fourth
 *  PDF in a day, a long PDF's later pages): why, and the plans to choose from. */
export function UpgradeDialog({ tenantId, reason, onClose }: { tenantId: string; reason: string; onClose: () => void }) {
  return <PlansPopup tenantId={tenantId} title="Upgrade to keep going" tone="warn" onClose={onClose}>{reason}</PlansPopup>;
}

/** The workspace's plan, and whether it is on the free trial (the plan pop-ups are for it only). */
export function useFreeTrial(tenantId: string | undefined) {
  const plan = useQuery({ queryKey: ["plan", tenantId], queryFn: () => api<PlanState>(`/api/tenants/${tenantId}/plan`),
    enabled: !!tenantId, staleTime: 60_000 });
  return plan.data?.trial ?? null;
}
