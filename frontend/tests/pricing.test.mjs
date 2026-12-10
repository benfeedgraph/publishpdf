// The public pricing page (/pricing): prerendered with every plan, the trial's terms and the
// top-ups, from the one list of published prices (src/pricing.ts). node --test; Vite compiles the TS.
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
  assert.ok(html.includes("₹2,499") && html.includes("₹7,999"), "Starter and Pro in rupees");
  assert.ok(html.includes("$29 / month") && html.includes("$99 / month"), "and in dollars");
  assert.ok(html.includes("Most popular"));
});

test("it states the trial's terms and the top-ups", () => {
  const html = server.render("/pricing");
  const { days, dailyPdfs, pages } = pricing.TRIAL;
  assert.ok(html.includes(`${days} days, ${dailyPdfs} PDFs a day`));
  assert.ok(html.includes(`first ${pages} pages`));
  for (const [credits, rupees] of pricing.TOP_UPS) assert.ok(html.includes(pricing.inrPrice(rupees)), String(credits));
});

test("the landing page links to it", () => {
  assert.ok(server.render("/").includes('href="/pricing"'));
});
