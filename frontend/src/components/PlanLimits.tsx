import { CountUp } from "../motion";
import type { Limit, PublicPlan } from "../pricing";

/** A figure's number, counting up as it scrolls into view when `animate` (a "Custom" stays as it is). */
function Figure({ limit, animate }: { limit: Limit; animate: boolean }) {
  const n = /^[\d,]+$/.test(limit.value) ? Number(limit.value.replace(/,/g, "")) : null;
  return animate && n !== null ? <CountUp to={n} ms={1100} /> : <strong>{limit.value}</strong>;
}

/** A plan's allowance as two figures side by side, projects and pages, with one note under them.
 * `kind`: "pr" on the public pricing page, "plan" on the dashboard's plan cards (their own styles).
 * `animate`: the figures count up as they come into view (the pricing page). */
export function PlanLimits({ plan, kind, extra, animate = false }: {
  plan: Pick<PublicPlan, "projects" | "pages" | "note">; kind: "pr" | "plan"; extra?: string | null; animate?: boolean;
}) {
  return (
    <div className={`${kind}-limits`}>
      <dl>
        <div><dt>Projects</dt><dd><Figure limit={plan.projects} animate={animate} /><span>{plan.projects.unit}</span></dd></div>
        <div><dt>Pages</dt><dd><Figure limit={plan.pages} animate={animate} /><span>{plan.pages.unit}</span></dd></div>
      </dl>
      <p>{plan.note}{extra ? <> · {extra}</> : null}</p>
    </div>
  );
}
