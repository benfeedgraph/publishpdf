import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api, useTenantRole } from "../api";
import { useMe } from "../App";
import { BillingPage, BuyCreditsDialog, type CreditsState, Row, Section } from "../components/BillingUi";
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
  return (
    <Section title="Your free trial">
      {trial.ended ? (
        <div className="callout warn small bp-pad" role="status">
          <strong>Your free trial ended on {utcDay(trial.ends_at)}.</strong> Choose a plan below to upload and convert more PDFs.
          Pages you already published stay online.
        </div>
      ) : (
        <>
          <Row label={<strong>{trial.days_left} {trial.days_left === 1 ? "day" : "days"} left</strong>}
            detail={`The trial ends on ${utcDay(trial.ends_at)}.`} />
          <Row label={<strong>{trial.pdfs_today} of {trial.daily_pdfs} PDFs used today</strong>}
            detail={trial.next_upload_at ? `You can upload again after ${new Date(trial.next_upload_at).toLocaleString()}.` : "Counted over the last 24 hours."} />
          <Row label={<strong>First {trial.pages} pages of each PDF</strong>}
            detail={`Later pages are shown blurred on the web page and in the PDF. Any plan converts every page.`} />
          <Row label={<strong>{Math.min(used, trial.credits).toLocaleString()} of {trial.credits.toLocaleString()} AI credits used</strong>}
            detail={`The trial's credits are for all ${trial.days} days.`} />
        </>
      )}
    </Section>
  );
}
