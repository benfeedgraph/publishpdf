// The Usage and Billing pages render what the API says (node --test; Vite compiles the TSX).
// Each page is server-rendered with the answers its requests would get, then the HTML is read.
import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";
import { createServer } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
let vite, render, renderPlans, timeUntil;
before(async () => {
  vite = await createServer({ root, logLevel: "error", server: { middlewareMode: true, hmr: false }, appType: "custom" });
  ({ render, renderPlans } = await vite.ssrLoadModule("/tests/renderBilling.tsx"));
  ({ timeUntil } = await vite.ssrLoadModule("/src/components/BillingUi.tsx"));
});
after(() => vite?.close());

const T = "11111111-2222-3333-4444-555555555555";
const day = (d) => new Date(Date.now() + d * 86_400_000).toISOString();
const me = (role) => ({ user: { id: "u1", email: "admin@example.com", name: "Admin", is_platform_admin: false },
  mfa: { required: false, enrolled: false, verified: false }, fully_authenticated: true,
  tenants: [{ id: T, slug: "demo", name: "Demo Co (synthetic)", status: "active", role }] });
const plan = (extra = {}) => ({
  plan: "pro", plan_info: { key: "pro", name: "Pro", price_inr_month: 2999, credits: 2000, blurb: "", features: [], payable: true, per_credit_inr: 1.5, builds: 181 },
  requested: null, requested_at: null, paid_through: day(20), cancelled_at: null, month_start: day(-10), renews_on: day(21),
  credit_usd: 0.01, reference_pages: 30, build_credits: 11, payments_ready: true,
  allowance: { limit: 2000, used: 500, remaining: 1500, balance: 120, available: 1620 },
  limits: [{ key: "monthly_credits", name: "Monthly pages", limit: 2000, used: 500, remaining: 1500, resets_at: day(21) }],
  plans: [], ...extra });
const credits = { balance: 120, payments_ready: true, packs: [{ credits: 500, price_inr: 1299, per_credit_inr: 2.6 }],
  auto_reload: { enabled: false, below: null, pack: null, charging: false, note: "Automatic reload starts once recurring payments are switched on for PublishPDF's Razorpay account." } };
const k = (...parts) => JSON.stringify(parts);

function usage(role, extra = {}) {
  return render(`/demo/usage`, {
    [k("me")]: me(role), [k("plan", T)]: plan(), [k("credits", T)]: credits,
    [k("credit-history", T)]: { total: 0, items: [] }, ...extra });
}
function billing(role, extra = {}) {
  const txns = { total: 4, items: [
    { at: day(-1), kind: "credits", title: "About 450 extra pages", plan: null, amount_paise: 129900, credits: 500, status: "paid", reason: null, order_id: "order_A", payment_id: "pay_A", paid_through: null, refunded_at: null },
    { at: day(-2), kind: "credits", title: "About 90 extra pages", plan: null, amount_paise: 29900, credits: 100, status: "refunded", reason: null, order_id: "order_B", payment_id: "pay_B", paid_through: null, refunded_at: day(-1) },
    { at: day(-3), kind: "credits", title: "About 90 extra pages", plan: null, amount_paise: 29900, credits: 100, status: "void", reason: null, order_id: "order_C", payment_id: null, paid_through: null, refunded_at: null },
    { at: day(-4), kind: "plan", title: "Pro · 1 month", plan: "pro", amount_paise: 299900, credits: 2000, status: "failed", reason: "Declined", order_id: "order_D", payment_id: null, paid_through: null, refunded_at: null }] };
  return render(`/demo/billing`, {
    [k("me")]: me(role), [k("plan", T)]: plan(extra.plan), [k("transactions", T, false)]: txns,
    [k("billing-profile", T)]: { email: "accounts@example.com", name: "Demo Co", address_line1: "1 Test Road", address_line2: null, city: "Pune", state: "Maharashtra", postal_code: "411001", country: "India", updated_at: null },
    [k("payment-methods", T)]: { synced: true, payments_ready: true, methods: [
      { id: 1, method: "card", brand: "Visa", last4: "4242", vpa: null, expiry_month: 8, expiry_year: 2029, recurring: false, is_default: true },
      { id: 2, method: "upi", brand: null, last4: null, vpa: "payer@okstandin", expiry_month: null, expiry_year: null, recurring: false, is_default: false }] } });
}
const text = (html) => html.replace(/<!-- -->/g, "").replace(/<[^>]+>/g, " ").replace(/&#x27;/g, "'").replace(/&amp;/g, "&").replace(/\s+/g, " ");

test("Usage shows the plan, its limit with reset time and % left, the balance and reload", () => {
  const t = text(usage("client_admin"));
  for (const s of ["Track your usage and check your limits", "Overview", "Analytics", "Your plan", "Pro", "₹2,999 / month", "Change plan",
    "Pages this month", "75% left", "1,350 of about 1,800 pages left", "About 450 used",
    "Added pages", "110", "Add pages", "Automatic reload", "How pages are counted",
    "Automatically add pages when your added pages drop below the minimum you set",
    "Added pages used", "No added pages used yet"]) assert.ok(t.includes(s), `missing: ${s}`);
  assert.ok(!/credit/i.test(t), "Usage says pages, never credits");
  assert.match(t, /\(in 20d 23h\)|\(in 21d 0h\)/);
  assert.ok(!t.includes("No plan yet"));
});

test("a reviewer sees Usage but can't add pages or switch reload", () => {
  const html = usage("client_reviewer");
  assert.ok(!text(html).includes("Add pages"));
  assert.match(html, /role="switch"[^>]*disabled=""/);
});

test("added pages used lists each request that used them", () => {
  const t = text(usage("client_admin", { [k("credit-history", T)]: { total: 1, items: [
    { at: day(0), credits: 12.5, balance_after: 107, feature: "page_layout", label: "AI layout of design pages", model: "m", report: "Demo Co · Q2 FY2027", report_id: "r1" }] } }));
  assert.ok(t.includes("AI layout of design pages") && t.includes("−11.3") && t.includes("Demo Co · Q2 FY2027"));
  assert.ok(!t.includes("No added pages used yet"));
});

test("a used-up allowance says what happens now and offers the way out", () => {
  const out = { allowance: { limit: 2000, used: 2000, remaining: 0, balance: 0, available: 0 },
    limits: [{ key: "monthly_credits", name: "Monthly pages", limit: 2000, used: 2000, remaining: 0, resets_at: day(21) }] };
  const t = text(usage("client_admin", { [k("plan", T)]: plan(out) }));
  for (const s of ["Used up", "0 of about 1,800 pages left", "AI builds are paused", "Upgrade", "Add pages"]) assert.ok(t.includes(s), `missing: ${s}`);
  const t2 = text(usage("client_admin", { [k("plan", T)]: plan({ ...out, allowance: { ...out.allowance, balance: 120 } }) }));
  assert.ok(t2.includes("Now using pages you added") && !t2.includes("AI builds are paused"));
});

test("Billing shows the plan's end, transactions with status pills, details, Razorpay and cancel", () => {
  const t = text(billing("client_admin"));
  for (const s of ["Review your subscription and payment details", "Paid through", "Transaction history",
    "About 450 extra pages", "Paid", "Refunded", "Void", "Failed", "₹1,299", "₹2,999", "Billing information", "Edit", "accounts@example.com",
    "1 Test Road, Pune, Maharashtra, 411001 India", "Payments", "Razorpay", "PublishPDF never sees or keeps your payment details",
    "Cancel plan", "If you cancel, Pro stays on until"]) assert.ok(t.includes(s), `missing: ${s}`);
  assert.ok(t.includes("Monthly pages") && t.includes("About 1,800"), "the plan's allowance in pages");
  assert.ok(!/credit/i.test(t), "Billing says pages, never credits");
  // Razorpay only: no saved cards, no "add a card", no card or UPI wording
  for (const s of ["Payment methods", "Add new", "Visa", "UPI", "netbanking"]) assert.ok(!t.includes(s), `should not show: ${s}`);
});

test("a cancelled plan says when it ends and offers no second cancel", () => {
  const t = text(billing("client_admin", { plan: { cancelled_at: day(-1) } }));
  assert.ok(t.includes("Cancelled. Your plan ends on") && t.includes("is cancelled"));
  assert.ok(!/Cancel plan\s*$/.test(t) && !t.includes("If you cancel"));
});

test("with no paid month there is nothing to cancel, so no cancel box", () => {
  const t = text(billing("client_admin", { plan: { paid_through: null } }));
  assert.ok(!t.includes("Cancel plan") && !t.includes("no paid plan"));
});

test("a booked move to a cheaper plan shows on Billing, with no cancel", () => {
  const t = text(billing("client_admin", { plan: { next: { plan: "starter", name: "Starter", starts_at: day(20), paid_through: day(50) } } }));
  assert.ok(t.includes("Starter starts on") && !t.includes("Cancel plan"));
});

test("a reviewer can't edit details or cancel", () => {
  const html = billing("client_reviewer");
  const t = text(html);
  assert.ok(!t.includes(" Edit "));
  assert.ok(!html.includes('class="danger-solid pill"'));
});

const quote = (action, amount, extra = {}) => ({ action, amount_inr: amount, credit_inr: 0, starts_at: day(0), blocked: null, ...extra });
const PLANS = [
  { key: "free", name: "Free trial", price_inr_month: 0, credits: 150, blurb: "server words", features: ["server feature"], payable: false, per_credit_inr: null, builds: 13, trial: true, quote: null },
  { key: "starter", name: "Starter", price_inr_month: 2499, credits: 500, blurb: "server words", features: ["server feature"], payable: true, per_credit_inr: 5, builds: 45, quote: quote("new", 2499) },
  { key: "pro", name: "Pro", price_inr_month: 7999, credits: 2000, blurb: "server words", features: ["server feature"], payable: true, per_credit_inr: 4, builds: 181, quote: quote("new", 7999) },
  { key: "enterprise", name: "Enterprise", price_inr_month: null, credits: null, blurb: "server words", features: ["server feature"], payable: false, per_credit_inr: null, builds: null },
];
const trialPlan = (extra = {}) => plan({ plan: "free", plan_info: PLANS[0], plans: PLANS, paid_through: null,
  trial: { started_at: day(-1), ends_at: day(6), ended: false, days: 7, days_left: 6, daily_pdfs: 3, pdfs_today: 1, next_upload_at: null, pages: 10, credits: 150 }, ...extra });

test("plan cards say what the pricing page says, and choosing one goes straight to Razorpay", () => {
  const html = renderPlans(trialPlan());
  const t = text(html);
  for (const s of ["Share brochures, guides and reports as pages on your own site.", "Your own domain", "Markdown, JSON and CSV copies of every project",
    "Pages 450 a month", "Pages 1,800 a month", "Projects 15 a month", "Projects 60 a month", "Projects 3 a day", "Pages 10 per project", "7 days free", "Onboarding and review support", "Most popular", "₹2,499", "₹7,999", "Choose Starter", "Choose Pro",
    "Talk to us", "Your current plan", "Publish to a preview site"]) assert.ok(t.includes(s), `missing: ${s}`);
  assert.ok(!t.includes("server words") && !t.includes("server feature"), "the website's words, not the server's");
  assert.ok(!/credit/i.test(t), "plans are told in pages and days, never credits");
  assert.ok(!t.includes("Choose how to pay") && !t.includes("Coming soon") && !html.includes('type="radio"'), "no payment-method step");
  assert.match(html, /<button[^>]*>(<span[^>]*>)?Choose Starter/);
  assert.doesNotMatch(html, /disabled=""[^>]*>(<span[^>]*>)?Choose Starter/);
});

test("without payments set up, plans show their price but can't be bought, and say why", () => {
  const html = renderPlans(trialPlan({ payments_ready: false }));
  assert.match(html, /disabled=""[^>]*>(<span[^>]*>)?Choose Starter/);
  assert.ok(text(html).includes("Online payment is being switched on"));
});

test("on a paid plan, cards say what switching does: upgrade now with credit, downgrade later, another month", () => {
  const plans = PLANS.map((p) => p.key === "starter" ? { ...p, quote: quote("renew", 2499, { starts_at: day(20) }) }
    : p.key === "pro" ? { ...p, quote: quote("upgrade", 6850.5, { credit_inr: 1648.5 }) } : p);
  const t = text(renderPlans(plan({ plan: "starter", plan_info: plans[1], plans })));
  for (const s of ["Upgrade to Pro", "₹6,850.50 today", "₹1,649 off for the unused days of Starter", "Add another month", "Current"])
    assert.ok(t.includes(s), `missing: ${s}`);
  const down = PLANS.map((p) => p.key === "starter" ? { ...p, quote: quote("downgrade", 2499, { starts_at: day(20) }) }
    : p.key === "pro" ? { ...p, quote: quote("renew", 7999, { starts_at: day(20) }) } : p);
  const t2 = text(renderPlans(plan({ plan: "pro", plan_info: down[2], plans: down })));
  assert.ok(t2.includes("Switch to Starter") && t2.includes("when Pro ends"));
});

test("an Enterprise request reads as a request, with a readable date", () => {
  const t = text(renderPlans(trialPlan({ requested: "enterprise", requested_at: "2026-12-10T08:00:00Z" })));
  assert.ok(t.includes("You asked about Enterprise on 10 Dec 2026") && t.includes("Request sent"));
  assert.ok(!t.includes("isn't on a plan yet"));
});

test("time until a reset reads as days and hours", () => {
  const now = Date.UTC(2026, 11, 7, 10, 0);
  assert.equal(timeUntil(new Date(Date.UTC(2027, 0, 1)).toISOString(), now), "24d 14h");
  assert.equal(timeUntil(new Date(now + 5 * 3_600_000).toISOString(), now), "5h");
  assert.equal(timeUntil(new Date(now + 60_000).toISOString(), now), "less than an hour");
  assert.equal(timeUntil(new Date(now - 60_000).toISOString(), now), "less than an hour");
});

test("a card Razorpay refuses for its currency gets a plain reason, other failures keep Razorpay's", async () => {
  const { failureReason, CURRENCY_REFUSED } = await vite.ssrLoadModule("/src/checkout.ts");
  assert.equal(failureReason({ error: { code: "BAD_REQUEST_ERROR", description: "Currency is not supported" } }), CURRENCY_REFUSED);
  assert.equal(failureReason({ error: { reason: "international_transaction_not_allowed" } }), CURRENCY_REFUSED);
  assert.equal(failureReason({ error: { description: "Your payment was declined by the bank", reason: "payment_declined" } }),
    "Your payment was declined by the bank");
  assert.equal(failureReason(undefined), "");
  assert.ok(CURRENCY_REFUSED.includes("rupees") && CURRENCY_REFUSED.includes("support@intelidex.ai"));
});
