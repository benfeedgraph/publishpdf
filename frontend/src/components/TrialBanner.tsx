import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { useMe } from "../App";
import { billingPlansPath } from "../links";
import { type PlanState, utcDay } from "../pages/Credits";
import { PlansPopup } from "./PlanCards";

/** A line over every workspace page while it is on the free trial: what is left of it, and the
 *  way to the plans. Nothing on a paid plan. Once the trial is over, the plans also open in a
 *  pop-up, once a session for each person. */
export default function TrialBanner({ tenantId, slug }: { tenantId: string; slug: string }) {
  const me = useMe().data;
  const plan = useQuery({ queryKey: ["plan", tenantId], queryFn: () => api<PlanState>(`/api/tenants/${tenantId}/plan`), staleTime: 60_000 });
  const t = plan.data?.trial;
  const [over, setOver] = useState(false);
  const seenKey = me ? `ppdf-free-period-over:${me.user.id}:${tenantId}` : null;
  useEffect(() => {
    if (!t?.ended || !seenKey) return;
    try {
      if (sessionStorage.getItem(seenKey)) return;
      sessionStorage.setItem(seenKey, "1");
    } catch { /* storage blocked: still say it */ }
    setOver(true);
  }, [t?.ended, seenKey]);
  if (!t) return null;
  return (
    <>
      <div className={`trial-banner${t.ended ? " ended" : ""}`} role="status">
        <span>
          {t.ended ? <><strong>Your free period is over.</strong> Choose a plan to upload and convert more PDFs.</> : (
            <><strong>Free trial: {t.days_left} {t.days_left === 1 ? "day" : "days"} left.</strong> {t.pdfs_today} of {t.daily_pdfs} PDFs
              today · first {t.pages} pages of each PDF converted.</>
          )}
        </span>
        <Link className="button primary" to={billingPlansPath(slug)}>{t.ended ? "Choose a plan" : "Upgrade"}</Link>
      </div>
      {over && (
        <PlansPopup tenantId={tenantId} title="Your free period is over" tone="warn" onClose={() => setOver(false)}>
          Your {t.days}-day free trial ended on {utcDay(t.ends_at)}. Choose a plan to upload and convert more PDFs.
          Pages you already published stay online.
        </PlansPopup>
      )}
    </>
  );
}
