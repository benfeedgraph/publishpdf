/* What customers see: pages, not AI credits.
 *
 * Billing still counts AI credits (backend/app/ai_usage.py), and every limit, price and payment is
 * kept in credits. Only the words on screen change: an amount of credits is shown as the pages it
 * buys at the typical rate, measured on 23 real 30-page PDFs (a median of 34 credits, about 1.1 a
 * page). Dense pages use more of the allowance than light ones, so every page figure is "about".
 * The backend says the same with the same rate (backend/app/plans.py: CREDITS_PER_PAGE). */

export const CREDITS_PER_PAGE = 10 / 9;

/** The pages an amount of credits buys at the typical rate, rounded: to the nearest 5 from 100 up,
 *  to a whole page below that. */
export function pagesFor(credits: number): number {
  const p = credits / CREDITS_PER_PAGE;
  if (p >= 100) return Math.round(p / 5) * 5;
  return Math.max(credits > 0 ? 1 : 0, Math.round(p));
}

/** "about 450 pages" (or "about 1 page"). */
export const pagesText = (credits: number) => {
  const n = pagesFor(credits);
  return `about ${n.toLocaleString("en-US")} page${n === 1 ? "" : "s"}`;
};

/** The same, capitalised to start a sentence or a label. */
export const PagesText = (credits: number) => {
  const t = pagesText(credits);
  return t[0].toUpperCase() + t.slice(1);
};
