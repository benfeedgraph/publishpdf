// The public pricing page (/pricing): prerendered with every plan, the trial's terms and the
// top-ups, from the one list of published prices (src/pricing.ts), told in pages, PDFs and days,
// never AI credits. And the landing page's message. node --test; Vite compiles the TS.
import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";
import { createServer } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
let vite, server, pricing;
before(async () => {
  vite = await createServer({ root, logLevel: "error", server: { middlewareMode: true, hmr: false }, appType: "custom" });
  server = await vite.ssrLoadModule("/src/entry-server.tsx");
  pricing = await vite.ssrLoadModule("/src/pricing.ts");
});
after(() => vite?.close());

test("the pricing page shows every plan with its price", () => {
  const html = server.render("/pricing");
  for (const p of pricing.PUBLIC_PLANS) assert.ok(html.includes(`>${p.name}</h2>`), p.name);
  const t = text(html);
  assert.ok(t.includes("$29 / month") && t.includes("$99 / month"), "Starter and Pro lead in dollars");
  assert.ok(t.includes("₹2,499 / month + GST in India") && t.includes("₹7,999 / month + GST in India"), "with rupees for India");
  assert.ok(t.includes("Monthly") && t.includes("Yearly") && t.includes("2 months free"), "a monthly / yearly switch");
  assert.ok(html.includes("Most popular"));
});

test("a yearly plan costs ten months", () => {
  assert.equal(pricing.periodPrice(29, "yearly"), 290);
  assert.equal(pricing.periodPrice(7999, "yearly"), 79990);
  assert.equal(pricing.periodPrice(99, "monthly"), 99);
  assert.equal(pricing.usdPrice(990), "$990");
});

test("it states the trial's terms and the top-ups", () => {
  const html = server.render("/pricing");
  const { days, dailyPdfs, pages } = pricing.TRIAL;
  assert.ok(html.includes(`${days} days, ${dailyPdfs} projects a day`));
  assert.ok(html.includes(`first ${pages} pages`));
  for (const [credits, rupees] of pricing.TOP_UPS) assert.ok(html.includes(pricing.inrPrice(rupees)), String(credits));
  assert.ok(text(html).includes("About 225") && text(html).includes("About 900"), "top-ups as pages");
});

test("plans are told in pages and days, never credits", () => {
  const t = text(server.render("/pricing"));
  for (const s of ["Projects 15 a month", "Pages 450 a month", "Projects 60 a month", "Pages 1,800 a month", "7 days free", "About 225", "What a 30-page PDF uses"])
    assert.ok(t.includes(s), s);
  assert.ok(!/credit/i.test(t), "no credits on the pricing page");
});

test("the landing page links to it", () => {
  assert.ok(server.render("/").includes('href="/pricing"'));
});

test("the landing page leads with a PDF turned into a page you can share, with reports one use case", () => {
  const html = server.render("/");
  const h1 = text(html.match(/<h1[^>]*>([\s\S]*?)<\/h1>/)[1]).replace(/\s+([.,])/g, "$1").replace(/\s+/g, " ").trim();
  assert.equal(h1, "Turn any PDF into a page you can share.");
  assert.ok(html.includes('id="use-cases"') && html.includes("Financial and investor reports"), "reports are one use case");
  assert.ok(!html.includes("Make AI know"), "the old headline is gone");
  assert.ok(!/credit/i.test(text(html)), "no credits on the landing page");
});

test("the landing page speaks plainly: no file formats or crawler names", () => {
  const main = text(server.render("/").match(/<main>([\s\S]*?)<\/main>/)[1]);
  for (const w of ["schema.org", "JSON-LD", "llms.txt", "robots.txt", "sitemap", "crawler", "Googlebot", "GPTBot", "parser", "HTML"])
    assert.ok(!main.toLowerCase().includes(w.toLowerCase()), w);
  for (const s of ["Three simple steps", "Upload your PDF", "Share the link", "Found on Google and in AI answers"]) assert.ok(main.includes(s), s);
});

const text = (html) => html.replace(/<!-- -->/g, "").replace(/<[^>]+>/g, " ").replace(/&#x27;/g, "'").replace(/&amp;/g, "&").replace(/\s+/g, " ");
