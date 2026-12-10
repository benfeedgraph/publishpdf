import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api, put, useTenantRole } from "../api";
import { useMe } from "../App";
import {
  BillingPage, BuyCreditsDialog, type CreditsState, PlansDialog, Row, Section, shortDate, timeUntil, Toggle,
} from "../components/BillingUi";
import { Button, SkeletonRows } from "../components/Spinner";
import Usage from "../components/Usage";
import { inr, type PlanState } from "./Credits";
import { ReportLink, useTenantId } from "../workspace";

interface CreditUse {
  at: string; credits: number; balance_after: number; feature: string; label: string; model: string;
  report: string | null; report_id: string | null;
}

/** Usage: the plan, its limits, bought credits (with automatic reload) and where they went;
 * the Analytics tab is AI use over time by feature, report or model. */
export default function UsagePage() {
  const tenantId = useTenantId();
  const [params, setParams] = useSearchParams();
  const tab = params.get("tab") === "analytics" ? "analytics" : "overview";
  const base = `/api/tenants/${tenantId}`;
  const plan = useQuery({ queryKey: ["plan", tenantId], queryFn: () => api<PlanState>(`${base}/plan`) });
  return (
    <BillingPage title="Usage" intro="Track your usage and check your limits">
      <div className="bp-tabs" role="tablist" aria-label="Usage">
        {(["overview", "analytics"] as const).map((t) => (
          <button key={t} type="button" role="tab" aria-selected={tab === t} className={tab === t ? "on" : ""}
            onClick={() => setParams(t === "overview" ? {} : { tab: t }, { replace: true })}>
            {t === "overview" ? "Overview" : "Analytics"}
          </button>
        ))}
      </div>
      {tab === "overview" ? <Overview tenantId={tenantId!} plan={plan.data} planError={plan.error?.message} />
        : <div className="bp-analytics"><Usage tenantId={tenantId!} plan={plan.data} /></div>}
    </BillingPage>
  );
}

function Overview({ tenantId, plan, planError }: { tenantId: string; plan: PlanState | undefined; planError?: string }) {
  const me = useMe().data;
  const { isAdmin } = useTenantRole(me, tenantId);
  const base = `/api/tenants/${tenantId}`;
  const credits = useQuery({ queryKey: ["credits", tenantId], queryFn: () => api<CreditsState>(`${base}/credits`) });
  const history = useQuery({ queryKey: ["credit-history", tenantId],
    queryFn: () => api<{ total: number; items: CreditUse[] }>(`${base}/credits/history?limit=20`) });
  const [dialog, setDialog] = useState<"plans" | "buy" | null>(null);

  return (
    <>
      <Section title="Your plan">
        {planError ? <p className="error small">{planError}</p> : !plan ? <SkeletonRows rows={1} label="Loading your plan" /> : (
          <Row label={<strong>{plan.plan_info?.name ?? "No plan yet"}</strong>}
            detail={plan.plan_info?.price_inr_month ? `${inr(plan.plan_info.price_inr_month)} / month`
              : plan.plan_info?.price_inr_month === 0 ? "Free" : plan.plan_info ? "Set up by your PublishPDF contact" : "Your PublishPDF contact's limit applies"}
            action={<button type="button" className="secondary pill" onClick={() => setDialog("plans")}>View plans</button>} />
        )}
      </Section>

      <Section title="Plan limits">
        {!plan ? <SkeletonRows rows={2} label="Loading plan limits" /> : plan.limits.length === 0 ? (
          <p className="muted small bp-pad">Your plan has no monthly limit. {plan.allowance.used.toLocaleString()} credits used this month.</p>
        ) : plan.limits.map((l) => {
          const left = l.limit > 0 ? Math.round((l.remaining / l.limit) * 100) : 0;
          return (
            <div key={l.key} className="bp-limit">
              <div className="bp-limit-top">
                <strong>{l.name}</strong>
                <span className="muted small">{l.resets_at ? `Resets in ${timeUntil(l.resets_at)}` : "For the whole free trial"}</span>
              </div>
              <div className="bp-limit-mid">
                <span><strong>{left}% left</strong> <span className="muted small">· {l.remaining.toLocaleString()} of {l.limit.toLocaleString()} credits</span></span>
              </div>
              <div className="bp-bar" role="img" aria-label={`${left}% of ${l.name.toLowerCase()} left`}><span style={{ width: `${left}%` }} /></div>
            </div>
          );
        })}
      </Section>

      <Section title="Credits">
        <p className="muted small bp-pad">Buy credits to keep using AI layout, AI checks and AI reading when you reach your plan's monthly limit.</p>
        {credits.isError ? <p className="error small">{credits.error.message}</p> : !credits.data ? <SkeletonRows rows={2} label="Loading credits" /> : (
          <>
            <Row label={<strong>{credits.data.balance.toLocaleString()} credits remaining</strong>} detail="Current balance"
              action={isAdmin && <button type="button" className="secondary pill" onClick={() => setDialog("buy")}>Add more</button>} />
            <AutoReloadRow tenantId={tenantId} data={credits.data} isAdmin={isAdmin} />
          </>
        )}
      </Section>

      <Section title="Credit usage history">
        {history.isError ? <p className="error small">{history.error.message}</p> : !history.data ? <SkeletonRows rows={3} label="Loading credit usage" />
          : history.data.items.length === 0 ? <p className="muted bp-empty">No credit usage recorded yet</p> : (
            <ul className="bp-list">
              {history.data.items.map((h, i) => (
                <li key={i} className="bp-row">
                  <div className="bp-row-main">
                    <div className="bp-row-label">{h.label}</div>
                    <div className="bp-row-detail muted">
                      {shortDate(h.at)}{h.report && <> · {h.report_id ? <ReportLink tenantId={tenantId!} reportId={h.report_id}>{h.report}</ReportLink> : h.report}</>}
                    </div>
                  </div>
                  <div className="bp-row-action bp-num">−{h.credits.toFixed(2)} <span className="muted small">credits</span></div>
                </li>
              ))}
            </ul>
          )}
      </Section>

      {dialog === "plans" && plan && <PlansDialog tenantId={tenantId} plan={plan} isAdmin={isAdmin} onClose={() => setDialog(null)} />}
      {dialog === "buy" && credits.data && <BuyCreditsDialog tenantId={tenantId} credits={credits.data} onClose={() => setDialog(null)} />}
    </>
  );
}

/** The automatic reload switch and its settings (the balance to reload below, the pack). It is
 * saved as chosen; it only charges once recurring payments are on (the note says so). */
function AutoReloadRow({ tenantId, data, isAdmin }: { tenantId: string; data: CreditsState; isAdmin: boolean }) {
  const qc = useQueryClient();
  const a = data.auto_reload;
  const [open, setOpen] = useState(false);                 // switched on here, not saved yet
  const [below, setBelow] = useState(a.below === null ? "" : String(a.below));
  const [pack, setPack] = useState<number | null>(a.pack ?? data.packs[0]?.credits ?? null);
  const save = useMutation({
    mutationFn: (body: { enabled: boolean; below: number | null; pack: number | null }) =>
      put<CreditsState>(`/api/tenants/${tenantId}/credits/auto-reload`, body),
    onSuccess: (out) => { qc.setQueryData(["credits", tenantId], out); setOpen(false); },
  });
  const n = below.trim() === "" ? Number.NaN : Number(below);
  const valid = Number.isInteger(n) && n >= 0 && pack !== null;
  const on = a.enabled || open;
  const unsaved = open || (a.enabled && (n !== a.below || pack !== a.pack));
  return (
    <div className="bp-reload">
      <Row label={<strong>Automatic reload</strong>}
        detail="Automatically buy more credits when your balance drops below the minimum you set"
        action={<Toggle label="Automatic reload" on={on} disabled={!isAdmin || save.isPending || data.packs.length === 0}
          onChange={(v) => { if (v) setOpen(true); else if (open) setOpen(false); else save.mutate({ enabled: false, below: a.below, pack: a.pack }); }} />} />
      {on && (
        <div className="bp-reload-set">
          <label>When the balance drops below
            <input type="number" min={0} step={1} inputMode="numeric" value={below} disabled={!isAdmin} placeholder="0"
              onChange={(e) => setBelow(e.target.value)} aria-label="Minimum balance in credits" />
            credits, buy
          </label>
          <select value={pack ?? ""} disabled={!isAdmin} onChange={(e) => setPack(Number(e.target.value))} aria-label="Credit pack to buy">
            {data.packs.map((p) => <option key={p.credits} value={p.credits}>{p.credits.toLocaleString()} credits · {inr(p.price_inr)}</option>)}
          </select>
          {unsaved && isAdmin && (
            <Button className="primary pill" busy={save.isPending} busyLabel="Saving" disabled={!valid}
              onClick={() => save.mutate({ enabled: true, below: n, pack })}>Save</Button>
          )}
        </div>
      )}
      {on && <p className="callout info small bp-note" role="note">{a.note}</p>}
      {save.isError && <p className="error small">{save.error.message}</p>}
    </div>
  );
}
