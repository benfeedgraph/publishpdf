import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api, put, useTenantRole } from "../api";
import { useMe } from "../App";
import {
  BillingPage, BuyCreditsDialog, CreditMeter, type CreditsState, PlansDialog, Row, Section, shortDate, Stat, Toggle,
} from "../components/BillingUi";
import { IconCard, IconChart, IconDocument, IconGauge, IconLayers, IconShield, IconSparkle } from "../components/Icons";
import { Button, SkeletonRows } from "../components/Spinner";
import Usage from "../components/Usage";
import { CREDITS_PER_PAGE, pagesFor } from "../allowance";
import { inr, type PlanState, utcDay } from "./Credits";
import { ReportLink, useTenantId } from "../workspace";

interface CreditUse {
  at: string; credits: number; balance_after: number; feature: string; label: string; model: string;
  report: string | null; report_id: string | null;
}

/** Usage: the plan, its limits, added pages (with automatic reload) and where they went; the
 * Analytics tab is AI use over time by feature, PDF or model. Kept in AI credits, shown as pages
 * (../allowance.ts). */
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
  if (plan.next) return `${plan.next.name} from ${utcDay(plan.next.starts_at)}`;
  if (p?.price_inr_month) return `${inr(p.price_inr_month)} / month${plan.paid_through ? ` · paid through ${utcDay(plan.paid_through)}` : ""}`;
  if (p?.price_inr_month === 0) return "Free";
  return "Set up for you by PublishPDF";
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
      <div className="bp-stats" aria-label="Summary">
        {planError ? <p className="error small">{planError}</p> : !plan ? <><div className="bp-stat"><SkeletonRows rows={2} label="Loading your plan" /></div><div className="bp-stat" /></> : (
          <>
            <Stat icon={<IconLayers />} label="Your plan" value={plan.plan_info?.name ?? "Custom plan"} sub={planLine(plan)}
              foot={<button type="button" className="secondary pill sm" onClick={() => setDialog("plans")}>{plan.trial ? "Choose a plan" : "Change plan"}</button>} />
            <CreditMeter plan={plan} onPlans={() => setDialog("plans")} onBuy={isAdmin ? () => setDialog("buy") : undefined} />
          </>
        )}
        {credits.isError ? <p className="error small">{credits.error.message}</p> : !credits.data ? <div className="bp-stat"><SkeletonRows rows={2} label="Loading added pages" /></div> : (
          <Stat icon={<IconCard />} label="Added pages" value={pagesFor(credits.data.balance).toLocaleString()} unit="pages"
            sub="Used after your plan's pages. They never expire."
            foot={isAdmin && <button type="button" className="secondary pill sm" onClick={() => setDialog("buy")}>Add pages</button>} />
        )}
      </div>

      <Section title="Added pages used" icon={<IconGauge size={17} />} sub="AI work paid for with pages you added, newest first"
        action={(history.data?.total ?? 0) > 0 && <span className="bp-count">{history.data!.total.toLocaleString()}</span>}>
        {history.isError ? <p className="error small">{history.error.message}</p> : !history.data ? <SkeletonRows rows={3} label="Loading added pages used" />
          : history.data.items.length === 0 ? (
            <div className="bp-empty">
              <span className="bp-empty-icon" aria-hidden><IconGauge size={22} /></span>
              <strong>No added pages used yet</strong>
              <span className="muted small">When a PDF is built with AI after your plan's pages run out, each use shows up here.</span>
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
                    <span className="bp-num">−{(h.credits / CREDITS_PER_PAGE).toFixed(1)}</span>
                    <span className="muted small">about {pagesFor(h.balance_after).toLocaleString()} pages left</span>
                  </div>
                </li>
              ))}
            </ul>
          )}
      </Section>

      <div className="bp-pair">
        <Section title="Automatic reload" sub="Top up before you run out">
          {credits.data ? <AutoReloadRow tenantId={tenantId} data={credits.data} isAdmin={isAdmin} /> : <SkeletonRows rows={1} label="Loading automatic reload" />}
        </Section>
        <Section title="How pages are counted">
          <ol className="bp-steps">
            <li><strong>Your plan's pages first.</strong> <span className="muted">{plan?.trial ? "The trial's pages last for the whole trial." : "They start again each month."}</span></li>
            <li><strong>Then pages you added.</strong> <span className="muted">They keep AI layout, AI checks and AI reading going once your plan's pages run out.</span></li>
            <li><strong>Light pages count for less.</strong> <span className="muted">Dense tables count for more, and the figure checks never count. Every upload shows the most it can use before it runs.</span></li>
          </ol>
          {plan && <p className="bp-foot-note muted small">A {plan.reference_pages}-page PDF uses at most about {pagesFor(plan.build_credits).toLocaleString()} pages for its AI layout.</p>}
        </Section>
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
  // Shown and typed as pages; saved as credits, the unit the reload is kept in.
  const [below, setBelow] = useState(a.below === null ? "" : String(Math.round(a.below / CREDITS_PER_PAGE)));
  const [pack, setPack] = useState<number | null>(a.pack ?? data.packs[0]?.credits ?? null);
  const save = useMutation({
    mutationFn: (body: { enabled: boolean; below: number | null; pack: number | null }) =>
      put<CreditsState>(`/api/tenants/${tenantId}/credits/auto-reload`, body),
    onSuccess: (out) => { qc.setQueryData(["credits", tenantId], out); setOpen(false); },
  });
  const pages = below.trim() === "" ? Number.NaN : Number(below);
  const n = Math.round(pages * CREDITS_PER_PAGE);
  const valid = Number.isInteger(pages) && pages >= 0 && pack !== null;
  const on = a.enabled || open;
  const unsaved = open || (a.enabled && (a.below === null || pages !== Math.round(a.below / CREDITS_PER_PAGE) || pack !== a.pack));
  return (
    <div className="bp-reload">
      <Row label={<strong>{on ? "On" : "Off"}</strong>}
        detail="Automatically add pages when your added pages drop below the minimum you set"
        action={<Toggle label="Automatic reload" on={on} disabled={!isAdmin || save.isPending || data.packs.length === 0}
          onChange={(v) => { if (v) setOpen(true); else if (open) setOpen(false); else save.mutate({ enabled: false, below: a.below, pack: a.pack }); }} />} />
      {on && (
        <div className="bp-reload-set">
          <label>When added pages drop below
            <input type="number" min={0} step={1} inputMode="numeric" value={below} disabled={!isAdmin} placeholder="0"
              onChange={(e) => setBelow(e.target.value)} aria-label="Minimum added pages" />
            pages, add
          </label>
          <select value={pack ?? ""} disabled={!isAdmin} onChange={(e) => setPack(Number(e.target.value))} aria-label="Pages to add">
            {data.packs.map((p) => <option key={p.credits} value={p.credits}>about {pagesFor(p.credits).toLocaleString()} pages · {inr(p.price_inr)}</option>)}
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
