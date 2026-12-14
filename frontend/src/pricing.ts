/* The published prices, as the public /pricing page states them. What a workspace is actually
 * charged comes from the server's settings (backend/app/plans.py: PLAN_PRICE_INR_STARTER,
 * PLAN_PRICE_INR_PRO, CREDIT_PACKS; the trial: TRIAL_*), which must be set to these values.
 * Allowances are kept in AI credits but always worded as pages (./allowance.ts). */
import { pagesFor } from "./allowance";

export interface PublicPlan {
  key: "free" | "starter" | "pro" | "enterprise";
  name: string;
  /** Whole rupees a month, before GST; null = agreed with each customer. */
  inr: number | null;
  /** The international price, whole US dollars a month. */
  usd: number | null;
  /** The allowance, in pages (or the trial's days). */
  allowance: string;
  /** How much that is in PDFs, as a buyer counts them. */
  buys: string;
  blurb: string;
  features: string[];
  cta: string;
  popular?: boolean;
}

export interface TrialTerms { days: number; dailyPdfs: number; pages: number; credits: number }
export const TRIAL: TrialTerms = { days: 7, dailyPdfs: 3, pages: 10, credits: 150 };

/** "225, 450 or 900": the top-ups, as pages. */
const TOP_UP_PAGES = "225, 450 or 900";

/** The plans as the pricing page words them. The dashboard's plan cards use the same words, with
 * the trial's terms as the server states them. */
export const planCopy = (trial: TrialTerms = TRIAL): PublicPlan[] => [
  {
    key: "free", name: "Free trial", inr: 0, usd: 0, allowance: `${trial.days} days free`,
    buys: `Up to ${trial.dailyPdfs} PDFs a day, first ${trial.pages} pages each`,
    blurb: `Try PublishPDF on your own PDFs for ${trial.days} days. No card needed.`,
    features: [
      `${trial.days} days, ${trial.dailyPdfs} PDFs a day`,
      `The first ${trial.pages} pages of each PDF converted; later pages shown blurred`,
      "All nine figure checks",
      "Publish to a preview site",
    ],
    cta: "Start free trial",
  },
  {
    key: "starter", name: "Starter", inr: 2499, usd: 29, allowance: `About ${pagesFor(500)} pages a month`,
    buys: "About 15 PDFs of 30 pages each",
    blurb: "Share brochures, guides and reports as pages on your own site.",
    features: [
      "Every page of every PDF converted",
      "Your own domain",
      "Exact PDF look or web page",
      `Add ${TOP_UP_PAGES} pages any time`,
    ],
    cta: "Choose Starter",
  },
  {
    key: "pro", name: "Pro", inr: 7999, usd: 99, allowance: `About ${pagesFor(2000).toLocaleString("en-US")} pages a month`,
    buys: "About 60 PDFs of 30 pages each",
    blurb: "Long PDFs and regular publishing, such as catalogues and annual reports.",
    features: [
      "Everything in Starter",
      "The full web page build on PDFs over 100 pages",
      "Markdown, JSON and CSV copies of every PDF",
      "The lowest price per page",
    ],
    cta: "Choose Pro", popular: true,
  },
  {
    key: "enterprise", name: "Enterprise", inr: null, usd: null, allowance: "Pages set for you",
    buys: "An allowance set for your teams, companies or brands",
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

/** Top-ups: credits (the server's CREDIT_PACKS), whole rupees before GST. Shown as pages. */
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
