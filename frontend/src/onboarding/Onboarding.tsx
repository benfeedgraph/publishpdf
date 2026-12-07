/* Mounts the onboarding pieces: the welcome (first visit to an empty workspace), the two tours and
 * the "Get your first report live" checklist. Test hooks in the address: ?welcome=1,
 * ?tour=dashboard, ?tour=report, ?checklist=open, ?onboarding=reset. */
import { useEffect } from "react";
import { useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { KEEP_V1_PAGES, pageOf, workspacePath } from "../links";
import { STEP } from "../steps";
import { ConfirmArt, DesignArt, DropArt, PublishArt, StepperArt, VerifyArt } from "./Art";
import Checklist, { checklistItems } from "./Checklist";
import { useOnboarding, useReports } from "./store";
import Tour, { type TourStep } from "./Tour";
import Welcome from "./Welcome";

export const DASHBOARD_TOUR: TourStep[] = [
  { target: "upload", tone: "processing", kicker: "Upload", title: "Drop in your report PDF", art: <DropArt />,
    body: <p>Annual reports, quarterly results and investor decks. 100+ pages is fine. Drag it here or click to choose.</p> },
  { target: "upload", tone: "design", kicker: "Confirm details", title: "We fill in the details, you confirm", art: <ConfirmArt />,
    body: <p>Company, year, period and report type are read from the PDF and marked <b>detected</b>. Fix anything that's off, then start.</p> },
  { target: "lane-decide", tone: "verify", kicker: STEP.verify.title, title: "Every number gets checked", art: <VerifyArt />,
    body: <p>We trace each figure back to the PDF, add up totals and compare tables. Anything we're unsure of lands here for your decision.</p> },
  { target: "lane-review", tone: "review", kicker: `${STEP.design.title} and ${STEP.review.title.toLowerCase()}`, title: "Pick a look, then compare", art: <DesignArt />,
    body: <p>Keep your brand (we read colours and fonts from your PDF) or try another. Then review the web page side by side with the PDF.</p> },
  { target: "lane-live", tone: "publish", kicker: STEP.publish.title, title: "Go live as crawlable HTML", art: <PublishArt />,
    body: <p>Approve and publish: a fast page on your domain that people and search engines can read. The checklist at the bottom right tracks the way there.</p> },
];

export const REPORT_TOUR: TourStep[] = [
  { target: "stepper", tone: "review", kicker: "Your report's workspace", title: "Four steps, always in view", art: <StepperArt />,
    body: <p>Each colour is one step. A tick means it's done and a red mark means it needs you. Click any step to jump to it.</p> },
  { target: "step-body", tone: "verify", kicker: "This step", title: "The work for this step", art: <VerifyArt />,
    body: <p>In {STEP.verify.title} you see how many figures we found and checked, and a list of anything flagged, with the PDF crop right beside it.</p> },
  { target: ["wizard-next", "step-next"], tone: "publish", kicker: "Moving on", title: "One button to the next step", art: <PublishArt />,
    body: <p>This bar always shows what's left and the next action. Nothing goes live until you approve it in the last step.</p> },
];

export default function Onboarding({ tenantId }: { tenantId: string | undefined }) {
  const ob = useOnboarding()!;
  const reports = useReports(tenantId);
  const [params, setParams] = useSearchParams();
  const location = useLocation();
  const page = pageOf(location.pathname);
  const onHome = page === "reports";
  const onReport = page === "report";
  const list = reports.data?.reports;

  // Test and support hooks in the address.
  useEffect(() => {
    const t = params.get("tour"), w = params.get("welcome"), c = params.get("checklist"), o = params.get("onboarding");
    if (!t && !w && !c && !o) return;
    if (o === "reset") ob.reset();
    if (w) ob.openWelcome();
    if (c === "open") { ob.update({ checklistHidden: false }); ob.setChecklistOpen(true); }
    if (t === "dashboard" || t === "report") window.setTimeout(() => ob.startTour(t), 600);
    const n = new URLSearchParams(params); ["tour", "welcome", "checklist", "onboarding"].forEach((k) => n.delete(k));
    setParams(n, { replace: true });
  }, [params, setParams, ob]);

  // New here: an empty workspace and no answer yet to the welcome.
  useEffect(() => {
    if (onHome && list && list.length === 0 && !ob.state.welcomed && !ob.tour) ob.openWelcome();
  }, [onHome, list, ob]);
  // Someone who already has a live report when onboarding first appears isn't new: no welcome and
  // no checklist about steps they've done.
  useEffect(() => {
    if (!list || !tenantId || ob.checklistOpen || ob.state.welcomed || ob.state.celebrated) return;
    if (list.length && checklistItems(tenantId, list).every((x) => x.done)) ob.update({ welcomed: true, tourDone: true, celebrated: true });
  }, [list, tenantId, ob]);
  // The first report opened after the main tour: a three-stop tour of the workspace, once.
  useEffect(() => {
    if (!onReport || ob.state.reportTourDone || ob.tour || !ob.state.tourDone) return;
    const t = window.setTimeout(() => { if (document.querySelector('[data-tour="stepper"]')) ob.startTour("report"); }, 1200);
    return () => window.clearTimeout(t);
  }, [onReport, location.pathname, ob]);

  if (!tenantId) return null;
  const items = list ? checklistItems(tenantId, list) : [];
  const allDone = items.length > 0 && items.every((x) => x.done);
  // Usage and Billing keep today's page exactly: nothing floats over them.
  const showChecklist = !!list && !(page && KEEP_V1_PAGES.has(page)) && !ob.state.checklistHidden
    && (!allDone || !ob.state.celebrated || ob.checklistOpen) && !ob.tour && !ob.welcomeOpen;
  return (
    <>
      {ob.welcomeOpen && <Welcome />}
      {ob.tour === "dashboard" && (onHome
        ? <Tour label="Product tour" steps={DASHBOARD_TOUR} onClose={() => { ob.endTour("dashboard"); ob.setChecklistOpen(true); }} />
        : <GoHome tenantId={tenantId} />)}
      {ob.tour === "report" && onReport && <Tour label="Report workspace tour" steps={REPORT_TOUR} onClose={() => ob.endTour("report")} />}
      {showChecklist && list && <Checklist tenantId={tenantId} reports={list} />}
    </>
  );
}

/** The dashboard tour runs on the Reports page: started elsewhere, it goes there first. */
function GoHome({ tenantId }: { tenantId: string }) {
  const navigate = useNavigate();
  useEffect(() => { navigate(workspacePath(tenantId)); }, [tenantId, navigate]);
  return null;
}
