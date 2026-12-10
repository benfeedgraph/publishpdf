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
  limits: [{ key: "monthly_credits", name: "Monthly AI credits", limit: 2000, used: 500, remaining: 1500, resets_at: day(21) }],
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
    { at: day(-1), kind: "credits", title: "500 AI credits", plan: null, amount_paise: 129900, credits: 500, status: "paid", reason: null, order_id: "order_A", payment_id: "pay_A", paid_through: null, refunded_at: null },
    { at: day(-2), kind: "credits", title: "100 AI credits", plan: null, amount_paise: 29900, credits: 100, status: "refunded", reason: null, order_id: "order_B", payment_id: "pay_B", paid_through: null, refunded_at: day(-1) },
    { at: day(-3), kind: "credits", title: "100 AI credits", plan: null, amount_paise: 29900, credits: 100, status: "void", reason: null, order_id: "order_C", payment_id: null, paid_through: null, refunded_at: null },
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
  for (const s of ["Track your usage and check your limits", "Overview", "Analytics", "Your plan", "Pro", "₹2,999 / month",
    "Monthly AI credits", "75% left", "1,500 of 2,000 credits",
    "Bought credits", "120", "credits remaining", "Current balance", "Add more", "Automatic reload", "How credits are used",
    "Automatically buy more credits when your balance drops below the minimum you set",
    "Credit usage history", "No credit usage recorded yet"]) assert.ok(t.includes(s), `missing: ${s}`);
  assert.match(t, /Resets in 20d 23h|Resets in 21d 0h/);
});

test("a reviewer sees Usage but can't buy credits or switch reload", () => {
  const html = usage("client_reviewer");
  assert.ok(!text(html).includes("Add more"));
  assert.match(html, /role="switch"[^>]*disabled=""/);
});

test("credit usage history lists each request that used bought credits", () => {
  const t = text(usage("client_admin", { [k("credit-history", T)]: { total: 1, items: [
    { at: day(0), credits: 12.5, balance_after: 107, feature: "page_layout", label: "AI layout of design pages", model: "m", report: "Demo Co · Q2 FY2027", report_id: "r1" }] } }));
  assert.ok(t.includes("AI layout of design pages") && t.includes("−12.50") && t.includes("Demo Co · Q2 FY2027"));
  assert.ok(!t.includes("No credit usage recorded yet"));
});

test("Billing shows the plan's end, transactions with status pills, details, methods and cancel", () => {
  const t = text(billing("client_admin"));
  for (const s of ["Review your subscription and payment details", "Your plan will expire on", "Transaction history",
    "500 AI credits", "Paid", "Refunded", "Void", "Failed", "₹1,299", "₹2,999", "Billing information", "Edit", "accounts@example.com",
    "1 Test Road, Pune, Maharashtra, 411001 India", "Payment methods", "Add new", "Visa •••• 4242", "Default", "Expires 08/2029",
    "UPI · payer@okstandin", "Cancel plan", "If you cancel, access to your plan features ends on"]) assert.ok(t.includes(s), `missing: ${s}`);
  // the plans are in Billing (the Plans page and its View plans buttons are gone)
  assert.ok(t.includes("Change plan") && !t.includes("View plans"));
  assert.ok(billing("client_admin").includes('id="plans"'));
});

test("Usage has no View plans: the plans are in Billing", () => {
  assert.ok(!text(usage("client_admin")).includes("View plans"));
});

test("a cancelled plan says when it ends and offers no second cancel", () => {
  const t = text(billing("client_admin", { plan: { cancelled_at: day(-1) } }));
  assert.ok(t.includes("Cancelled. Your plan ends on") && t.includes("is cancelled"));
  assert.ok(!/Cancel plan\s*$/.test(t) && !t.includes("If you cancel"));
});

test("a reviewer can't edit details, add or change methods, or cancel", () => {
  const html = billing("client_reviewer");
  const t = text(html);
  assert.ok(!t.includes("Add new") && !t.includes(" Edit ") && !html.includes("Options for Visa"));
  assert.ok(!html.includes('class="danger-solid pill"'));
});

const PLANS = [
  { key: "free", name: "Free trial", price_inr_month: 0, credits: 150, blurb: "server words", features: ["server feature"], payable: false, per_credit_inr: null, builds: 13, trial: true },
  { key: "starter", name: "Starter", price_inr_month: 2499, credits: 500, blurb: "server words", features: ["server feature"], payable: true, per_credit_inr: 5, builds: 45 },
  { key: "pro", name: "Pro", price_inr_month: 7999, credits: 2000, blurb: "server words", features: ["server feature"], payable: true, per_credit_inr: 4, builds: 181 },
  { key: "enterprise", name: "Enterprise", price_inr_month: null, credits: null, blurb: "server words", features: ["server feature"], payable: false, per_credit_inr: null, builds: null },
];
const trialPlan = (extra = {}) => plan({ plan: "free", plan_info: PLANS[0], plans: PLANS, paid_through: null,
  trial: { started_at: day(-1), ends_at: day(6), ended: false, days: 7, days_left: 6, daily_pdfs: 3, pdfs_today: 1, next_upload_at: null, pages: 10, credits: 150 }, ...extra });

test("plan cards say what the pricing page says, and choosing one goes straight to Razorpay", () => {
  const html = renderPlans(trialPlan());
  const t = text(html);
  for (const s of ["A company publishing its quarterly results.", "Your own domain", "Markdown, JSON and CSV copies of every report",
    "About 15 typical 30-page PDFs", "Onboarding and review support", "Most popular", "₹2,499", "₹7,999", "Choose Starter", "Choose Pro",
    "Talk to us", "Your current plan", "Publish to a preview site"]) assert.ok(t.includes(s), `missing: ${s}`);
  assert.ok(!t.includes("server words") && !t.includes("server feature"), "the website's words, not the server's");
  assert.ok(!t.includes("Choose how to pay") && !t.includes("Coming soon") && !html.includes('type="radio"'), "no payment-method step");
  assert.match(html, /<button[^>]*>(<span[^>]*>)?Choose Starter/);
  assert.doesNotMatch(html, /disabled=""[^>]*>(<span[^>]*>)?Choose Starter/);
});

test("without payments set up, plans show their price but can't be bought, and say why", () => {
  const html = renderPlans(trialPlan({ payments_ready: false }));
  assert.match(html, /disabled=""[^>]*>(<span[^>]*>)?Choose Starter/);
  assert.ok(text(html).includes("Payments aren't set up on this platform yet"));
});

test("time until a reset reads as days and hours", () => {
  const now = Date.UTC(2026, 11, 7, 10, 0);
  assert.equal(timeUntil(new Date(Date.UTC(2027, 0, 1)).toISOString(), now), "24d 14h");
  assert.equal(timeUntil(new Date(now + 5 * 3_600_000).toISOString(), now), "5h");
  assert.equal(timeUntil(new Date(now + 60_000).toISOString(), now), "less than an hour");
  assert.equal(timeUntil(new Date(now - 60_000).toISOString(), now), "less than an hour");
});
