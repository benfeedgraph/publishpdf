/* The published prices, as the public /pricing page states them. What a workspace is actually
 * charged comes from the server's settings (backend/app/plans.py: PLAN_PRICE_INR_STARTER,
 * PLAN_PRICE_INR_PRO, CREDIT_PACKS; the trial: TRIAL_*), which must be set to these values.
 * Allowances are kept in AI credits but always worded as pages (./allowance.ts). */
import { pagesFor } from "./allowance";

/** One of a plan's two figures, under its heading (Projects, Pages): "15" "a month". */
export interface Limit { value: string; unit: string }

/** The pages a typical project has: the projects a plan's pages make. */
export const PROJECT_PAGES = 30;

export interface PublicPlan {
  key: "free" | "starter" | "pro" | "enterprise";
  name: string;
  /** Whole rupees a month, the amount charged; null = agreed with each customer. */
  inr: number | null;
  /** The international price, whole US dollars a month. */
  usd: number | null;
  /** The allowance as two figures, side by side: how many projects, and how many pages. */
  projects: Limit;
  pages: Limit;
  /** One line under them: what the figures assume, or the trial's length. */
  note: string;
  blurb: string;
  features: string[];
  cta: string;
  popular?: boolean;
}

export interface TrialTerms { days: number; dailyPdfs: number; pages: number; credits: number }
export const TRIAL: TrialTerms = { days: 7, dailyPdfs: 3, pages: 10, credits: 150 };

/** Each paid plan's monthly allowance, in credits (the server's PLANS; shown as pages). */
const STARTER_CREDITS = 500, PRO_CREDITS = 2000;

/** The plan whose monthly pages cover `pages` (the pricing page's plan finder), and how much of
 * them that uses: Starter, then Pro, else Enterprise (an allowance set for you). */
export function planFor(pages: number): { key: PublicPlan["key"]; limit: number | null } {
  for (const [key, credits] of [["starter", STARTER_CREDITS], ["pro", PRO_CREDITS]] as const) {
    if (pages <= pagesFor(credits)) return { key, limit: pagesFor(credits) };
  }
  return { key: "enterprise", limit: null };
}

/** A monthly plan's figures: its pages, and the projects of PROJECT_PAGES pages they make. */
const monthly = (credits: number): Pick<PublicPlan, "projects" | "pages" | "note"> => {
  const pages = pagesFor(credits);
  return {
    projects: { value: Math.round(pages / PROJECT_PAGES).toLocaleString("en-US"), unit: "a month" },
    pages: { value: pages.toLocaleString("en-US"), unit: "a month" },
    note: `About ${PROJECT_PAGES} pages per project`,
  };
};

/** The plans as the pricing page words them. The dashboard's plan cards use the same words, with
 * the trial's terms as the server states them. */
export const planCopy = (trial: TrialTerms = TRIAL): PublicPlan[] => [
  {
    key: "free", name: "Free trial", inr: 0, usd: 0,
    projects: { value: String(trial.dailyPdfs), unit: "a day" },
    pages: { value: String(trial.pages), unit: "per project" },
    note: `${trial.days} days free`,
    blurb: `Try PublishPDF on your own PDFs for ${trial.days} days. No card needed.`,
    features: [
      `${trial.days} days, ${trial.dailyPdfs} projects a day`,
      `The first ${trial.pages} pages of each project converted; later pages shown blurred`,
      "All nine figure checks",
      "Publish to a preview site",
    ],
    cta: "Start free trial",
  },
  {
    key: "starter", name: "Starter", inr: 2499, usd: 29, ...monthly(STARTER_CREDITS),
    blurb: "Share brochures, guides and reports as pages on your own site.",
    features: [
      "Every page of every project converted",
      "Your own domain",
      "Exact PDF look or web page",
      "Buy extra pages whenever you need them",
    ],
    cta: "Choose Starter",
  },
  {
    key: "pro", name: "Pro", inr: 7999, usd: 99, ...monthly(PRO_CREDITS),
    blurb: "Long PDFs and regular publishing, such as catalogues and annual reports.",
    features: [
      "Everything in Starter",
      "The full web page build on projects over 100 pages",
      "Markdown, JSON and CSV copies of every project",
      "The lowest price per page",
    ],
    cta: "Choose Pro", popular: true,
  },
  {
    key: "enterprise", name: "Enterprise", inr: null, usd: null,
    projects: { value: "Custom", unit: "set for you" },
    pages: { value: "Custom", unit: "a month" },
    note: "For your teams, companies or brands",
    blurb: "Many teams, companies or brands, with an allowance set for you.",
    features: [
      "Everything in Pro",
      "Custom monthly allowance",
      "A named PublishPDF contact",
      "Onboarding and review support",
    ],
    cta: "Talk to us",
  },
];

export const PUBLIC_PLANS: PublicPlan[] = planCopy();

/** Top-ups: credits (the server's CREDIT_PACKS), whole rupees, the amount charged. Shown as pages. */
export const TOP_UPS: [number, number][] = [[250, 1499], [500, 2749], [1000, 4999]];

/** Measured on 23 real 30-page PDFs: how many pages of the allowance each type uses. A light,
 *  picture-led deck counts for fewer pages than it has, dense tables for more (credits 14–18,
 *  24–35, 45–58, 80–95 and a median of 34, at ./allowance.ts's rate). */
export const PAGE_COSTS: [string, string][] = [
  ["Light brochure or picture-led deck", "13–16"],
  ["Presentation or slide deck", "22–32"],
  ["Text-heavy or non-English document", "41–52"],
  ["Dense financial statements", "72–86"],
  ["Typical (median of all 23)", "31"],
];

export const inrPrice = (n: number) =>
  new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 }).format(n);

/** Whole US dollars, the way the pricing page leads with them: "$29", "$2,990". */
export const usdPrice = (n: number) =>
  new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 0 }).format(n);

export type Billing = "monthly" | "yearly";

/** A year is billed as this many months: two months free. */
export const YEAR_BILLED_MONTHS = 10;

/** What one billing period costs, in whole units of the plan's currency. */
export const periodPrice = (monthly: number, billing: Billing) =>
  billing === "yearly" ? monthly * YEAR_BILLED_MONTHS : monthly;
