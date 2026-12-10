import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api, useTenantRole } from "../api";
import { useMe } from "../App";
import { BillingPage, BuyCreditsDialog, type CreditsState, Meter, Row, Section, Stat } from "../components/BillingUi";
import { IconCalendar, IconDocument, IconGauge, IconUpload } from "../components/Icons";
import { SkeletonRows } from "../components/Spinner";
import { ChangePlanCard, inr, type PlanState, type TrialState, utcDay } from "./Credits";
import { useTenantId } from "../workspace";

/** Plans: the free trial and what is left of it, the plans to move to (paid through Razorpay),
 *  and credit top-ups. */
export default function Plans() {
  const tenantId = useTenantId()!;
  const me = useMe().data;
  const { isAdmin } = useTenantRole(me, tenantId);
  const base = `/api/tenants/${tenantId}`;
  const plan = useQuery({ queryKey: ["plan", tenantId], queryFn: () => api<PlanState>(`${base}/plan`) });
  const credits = useQuery({ queryKey: ["credits", tenantId], queryFn: () => api<CreditsState>(`${base}/credits`), enabled: isAdmin });
  const [buying, setBuying] = useState(false);
  const data = plan.data;

  return (
    <BillingPage title="Plans" intro="Choose the plan that fits how many reports you publish">
      {plan.isError ? <p className="error">{plan.error.message}</p> : !data ? <SkeletonRows rows={3} label="Loading plans" /> : (
        <>
          {data.trial && <TrialSection trial={data.trial} used={data.allowance.used} />}
          <ChangePlanCard tenantId={tenantId} data={data} isAdmin={isAdmin} />
          <Section title="Top-ups">
            {!isAdmin ? <p className="muted small bp-pad">Ask an admin of this workspace to buy more credits.</p>
              : !credits.data ? <SkeletonRows rows={1} label="Loading top-ups" /> : credits.data.packs.length === 0 ? (
                <p className="muted small bp-pad">Top-ups aren't on sale yet.</p>
              ) : (
                <Row label={<strong>Need more credits this month?</strong>}
                  detail={`${credits.data.packs.map((p) => `${p.credits.toLocaleString()} for ${inr(p.price_inr)}`).join(" · ")}. They don't expire.`}
                  action={<button type="button" className="secondary pill" onClick={() => setBuying(true)}>Buy credits</button>} />
              )}
          </Section>
          <p className="muted small plans-foot">
            Prices are before 18% GST and charged monthly; nothing renews by itself. Building pages and all nine figure checks
            are free on every plan. <a href="/pricing" target="_blank" rel="noreferrer">See the pricing page</a>.
          </p>
        </>
      )}
      {buying && credits.data && <BuyCreditsDialog tenantId={tenantId} credits={credits.data} onClose={() => setBuying(false)} />}
    </BillingPage>
  );
}

function TrialSection({ trial, used }: { trial: TrialState; used: number }) {
  if (trial.ended) {
    return (
      <div className="callout warn small trial-ended" role="status">
        <strong>Your free trial ended on {utcDay(trial.ends_at)}.</strong> Choose a plan below to upload and convert more PDFs.
        Pages you already published stay online.
      </div>
    );
  }
  const spent = Math.min(used, trial.credits);
  const left = trial.credits > 0 ? Math.round(((trial.credits - spent) / trial.credits) * 100) : 0;
  return (
    <div className="bp-stats four" aria-label="Your free trial">
      <Stat icon={<IconCalendar size={17} />} label="Free trial" value={`${trial.days_left} ${trial.days_left === 1 ? "day" : "days"} left`}
        sub={`The trial ends on ${utcDay(trial.ends_at)}.`} />
      <Stat icon={<IconUpload size={17} />} label="PDFs today" value={`${trial.pdfs_today} of ${trial.daily_pdfs}`} unit="used"
        sub={trial.next_upload_at ? `You can upload again after ${new Date(trial.next_upload_at).toLocaleString()}.` : "Counted over the last 24 hours."} />
      <Stat icon={<IconDocument size={17} />} label="Pages per PDF" value={`First ${trial.pages}`}
        sub="Later pages are shown blurred on the web page and in the PDF. Any plan converts every page." />
      <Stat icon={<IconGauge size={17} />} label="AI credits" tone="accent" value={`${spent.toLocaleString()} of ${trial.credits.toLocaleString()}`} unit="used"
        sub={`The trial's credits are for all ${trial.days} days.`} foot={<Meter left={left} label={`${left}% of the trial's AI credits left`} />} />
    </div>
  );
}
