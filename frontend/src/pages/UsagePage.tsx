import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api, put, useTenantRole } from "../api";
import { useMe } from "../App";
import {
  BillingPage, BuyCreditsDialog, type CreditsState, Meter, PlansDialog, Row, Section, shortDate, Stat, timeUntil, Toggle,
} from "../components/BillingUi";
import { IconCard, IconChart, IconDocument, IconGauge, IconLayers, IconShield, IconSparkle } from "../components/Icons";
import { Button, SkeletonRows } from "../components/Spinner";
import Usage from "../components/Usage";
import { inr, type PlanState, utcDay } from "./Credits";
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

/** What used the credits, as an icon: AI layout, AI checks, AI reading (OCR), anything else. */
function featureIcon(feature: string) {
  if (feature.includes("layout") || feature.includes("design")) return <IconDocument size={16} />;
  if (feature.includes("check") || feature.includes("verify")) return <IconShield size={16} />;
  if (feature.includes("ocr") || feature.includes("read") || feature.includes("label")) return <IconChart size={16} />;
  return <IconSparkle size={16} />;
}

function planLine(plan: PlanState): string {
  const p = plan.plan_info;
  if (plan.trial) return plan.trial.ended ? `Ended on ${utcDay(plan.trial.ends_at)}` : `${plan.trial.days_left} ${plan.trial.days_left === 1 ? "day" : "days"} left · ${plan.trial.pdfs_today} of ${plan.trial.daily_pdfs} PDFs today`;
  if (p?.price_inr_month) return `${inr(p.price_inr_month)} / month${plan.paid_through ? ` · until ${utcDay(plan.paid_through)}` : ""}`;
  if (p?.price_inr_month === 0) return "Free";
  return p ? "Set up by your PublishPDF contact" : "Your PublishPDF contact's limit applies";
}

function Overview({ tenantId, plan, planError }: { tenantId: string; plan: PlanState | undefined; planError?: string }) {
  const me = useMe().data;
  const { isAdmin } = useTenantRole(me, tenantId);
  const base = `/api/tenants/${tenantId}`;
  const credits = useQuery({ queryKey: ["credits", tenantId], queryFn: () => api<CreditsState>(`${base}/credits`) });
  const history = useQuery({ queryKey: ["credit-history", tenantId],
    queryFn: () => api<{ total: number; items: CreditUse[] }>(`${base}/credits/history?limit=20`) });
  const [dialog, setDialog] = useState<"plans" | "buy" | null>(null);
  const limit = plan?.limits[0];
  const left = limit && limit.limit > 0 ? Math.round((limit.remaining / limit.limit) * 100) : 0;

  return (
    <>
      <div className="bp-stats" aria-label="Summary">
        {planError ? <p className="error small">{planError}</p> : !plan ? <SkeletonRows rows={2} label="Loading your plan" /> : (
          <>
            <Stat icon={<IconLayers />} label="Your plan" value={plan.plan_info?.name ?? "No plan yet"} sub={planLine(plan)}
              foot={<button type="button" className="secondary pill sm" onClick={() => setDialog("plans")}>View plans</button>} />
            {limit ? (
              <Stat icon={<IconGauge />} label={limit.name} tone="accent"
                value={`${left}% left`}
                sub={<>{limit.remaining.toLocaleString()} of {limit.limit.toLocaleString()} credits · {limit.resets_at ? `Resets in ${timeUntil(limit.resets_at)}` : "For the whole free trial"}</>}
                foot={<Meter left={left} label={`${left}% of ${limit.name.toLowerCase()} left`} />} />
            ) : (
              <Stat icon={<IconGauge />} label="Monthly AI credits" value={plan.allowance.used.toLocaleString()} unit="used"
                sub="Your plan has no monthly limit" />
            )}
          </>
        )}
        {credits.isError ? <p className="error small">{credits.error.message}</p> : !credits.data ? <SkeletonRows rows={2} label="Loading credits" /> : (
          <Stat icon={<IconCard />} label="Bought credits" value={credits.data.balance.toLocaleString()} unit="credits remaining"
            sub="Current balance · used after your plan's credits, and they never expire"
            foot={isAdmin && <button type="button" className="primary pill sm" onClick={() => setDialog("buy")}>Add more</button>} />
        )}
      </div>

      <div className="bp-grid">
        <div className="bp-col">
          <Section title="Credit usage history" sub="The latest AI requests paid for with bought credits"
            action={(history.data?.total ?? 0) > 0 && <span className="bp-count">{history.data!.total.toLocaleString()}</span>}>
            {history.isError ? <p className="error small">{history.error.message}</p> : !history.data ? <SkeletonRows rows={3} label="Loading credit usage" />
              : history.data.items.length === 0 ? (
                <div className="bp-empty">
                  <span className="bp-empty-icon" aria-hidden><IconGauge size={22} /></span>
                  <strong>No credit usage recorded yet</strong>
                  <span className="muted small">When a report is built with AI after your plan's credits run out, each request shows up here.</span>
                </div>
              ) : (
                <ul className="bp-list bp-uses">
                  {history.data.items.map((h, i) => (
                    <li key={i} className="bp-row">
                      <span className="bp-row-icon" aria-hidden>{featureIcon(h.feature)}</span>
                      <div className="bp-row-main">
                        <div className="bp-row-label">{h.label}</div>
                        <div className="bp-row-detail muted">
                          {shortDate(h.at)}{h.report && <> · {h.report_id ? <ReportLink tenantId={tenantId!} reportId={h.report_id}>{h.report}</ReportLink> : h.report}</>}
                        </div>
                      </div>
                      <div className="bp-row-action bp-use-n">
                        <span className="bp-num">−{h.credits.toFixed(2)}</span>
                        <span className="muted small">{h.balance_after.toLocaleString()} left</span>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
          </Section>
        </div>
        <div className="bp-col">
          <Section title="Automatic reload" sub="Top up before you run out">
            {credits.data ? <AutoReloadRow tenantId={tenantId} data={credits.data} isAdmin={isAdmin} /> : <SkeletonRows rows={1} label="Loading automatic reload" />}
          </Section>
          <Section title="How credits are used">
            <ol className="bp-steps">
              <li><strong>Your plan's credits first.</strong> <span className="muted">{plan?.trial ? "The trial's credits last for the whole trial." : "They start again each month."}</span></li>
              <li><strong>Then bought credits.</strong> <span className="muted">Buy credits to keep using AI layout, AI checks and AI reading when you reach your plan's monthly limit.</span></li>
              <li><strong>Building pages is free.</strong> <span className="muted">So are all nine figure checks. Every upload shows the most it can use before it runs.</span></li>
            </ol>
            {plan && <p className="bp-foot-note muted small">1 credit = ${plan.credit_usd.toFixed(2)} of AI model use · AI layout on a {plan.reference_pages}-page report uses at most {plan.build_credits} credits.</p>}
          </Section>
        </div>
      </div>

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
      <Row label={<strong>{on ? "On" : "Off"}</strong>}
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
