/* The published prices, as the public /pricing page states them. What a workspace is actually
 * charged comes from the server's settings (backend/app/plans.py: PLAN_PRICE_INR_STARTER,
 * PLAN_PRICE_INR_PRO, CREDIT_PACKS; the trial: TRIAL_*), which must be set to these values. */

export interface PublicPlan {
  key: "free" | "starter" | "pro" | "enterprise";
  name: string;
  /** Whole rupees a month, before GST; null = agreed with each customer. */
  inr: number | null;
  /** The international price, whole US dollars a month. */
  usd: number | null;
  credits: string;
  /** How much that is in reports, as a buyer counts them. */
  buys: string;
  blurb: string;
  features: string[];
  cta: string;
  popular?: boolean;
}

export interface TrialTerms { days: number; dailyPdfs: number; pages: number; credits: number }
export const TRIAL: TrialTerms = { days: 7, dailyPdfs: 3, pages: 10, credits: 150 };

/** The plans as the pricing page words them. The dashboard's plan cards use the same words, with
 * the trial's terms as the server states them. */
export const planCopy = (trial: TrialTerms = TRIAL): PublicPlan[] => [
  {
    key: "free", name: "Free trial", inr: 0, usd: 0, credits: `${trial.credits} AI credits for the trial`,
    buys: `Up to ${trial.dailyPdfs} PDFs a day, first ${trial.pages} pages each`,
    blurb: `Try PublishPDF on your own reports for ${trial.days} days. No card needed.`,
    features: [
      `${trial.days} days, ${trial.dailyPdfs} PDFs a day`,
      `The first ${trial.pages} pages of each PDF converted; later pages shown blurred`,
      "All nine figure checks",
      "Publish to a preview site",
    ],
    cta: "Start free trial",
  },
  {
    key: "starter", name: "Starter", inr: 2499, usd: 29, credits: "500 AI credits a month",
    buys: "About 15 typical 30-page PDFs, or 5 dense financial statements",
    blurb: "A company publishing its quarterly results.",
    features: [
      "Every page of every PDF converted",
      "All nine figure checks",
      "Your own domain",
      "Top up 250, 500 or 1,000 credits any time",
    ],
    cta: "Choose Starter",
  },
  {
    key: "pro", name: "Pro", inr: 7999, usd: 99, credits: "2,000 AI credits a month",
    buys: "About 59 typical 30-page PDFs, or 23 dense financial statements",
    blurb: "Annual reports and investor decks, with AI on throughout.",
    features: [
      "Everything in Starter",
      "Full AI on 100+ page annual reports",
      "Markdown, JSON and CSV copies of every report",
      "The lowest price per credit",
    ],
    cta: "Choose Pro", popular: true,
  },
  {
    key: "enterprise", name: "Enterprise", inr: null, usd: null, credits: "Custom AI credits",
    buys: "An allowance set for your companies and brands",
    blurb: "Many companies or brands, with an allowance set for you.",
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

/** Credit top-ups: credits, whole rupees before GST. */
export const TOP_UPS: [number, number][] = [[250, 1499], [500, 2749], [1000, 4999]];

/** Measured on 23 real 30-page PDFs: credits each type takes. */
export const CREDIT_COSTS: [string, string][] = [
  ["Light ESG or sustainability deck", "14–18"],
  ["Investor presentation", "24–35"],
  ["Text-heavy or non-English report", "45–58"],
  ["Dense financial statements", "80–95"],
  ["Typical (median of all 23)", "34"],
];

export const inrPrice = (n: number) =>
  new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 }).format(n);
