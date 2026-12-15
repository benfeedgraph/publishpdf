// The policy pages a payment gateway (Razorpay) checks for: terms, privacy, cancellation and
// refunds, shipping and delivery, and contact. Each is prerendered, linked from every public
// page's footer, and states the company's details from src/legal.ts. node --test; Vite compiles the TS.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";
import { createServer } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
let vite, server, legal, enter, paths;
before(async () => {
  vite = await createServer({ root, logLevel: "error", server: { middlewareMode: true, hmr: false }, appType: "custom" });
  server = await vite.ssrLoadModule("/src/entry-server.tsx");
  legal = await vite.ssrLoadModule("/src/legal.ts");
  enter = await vite.ssrLoadModule("/src/enter.ts");
  paths = await vite.ssrLoadModule("/src/paths.ts");
});
after(() => vite?.close());

test("every policy Razorpay asks for has a page", () => {
  const titles = legal.LEGAL_PAGES.map((p) => p.title).join(" | ");
  for (const word of ["Terms", "Privacy", "Refund", "Shipping", "Contact"]) assert.match(titles, new RegExp(word), word);
});

test("each policy page is prerendered with its heading, the company and a contact email", () => {
  for (const p of legal.LEGAL_PAGES) {
    const html = server.render(p.path);
    assert.ok(html.includes('class="lp lg"'), p.path);
    assert.ok(html.includes(p.title), `${p.path}: heading`);
    assert.ok(html.includes(`mailto:${legal.BUSINESS.supportEmail}`), `${p.path}: support email`);
    assert.equal(server.render(`${p.path}/`).includes(p.title), true, `${p.path}/ with a trailing slash`);
  }
  const contact = server.render("/contact");
  for (const line of legal.BUSINESS.address) assert.ok(contact.includes(line), line);
  assert.ok(contact.includes(legal.BUSINESS.legalName));
});

test("the refund policy states the window and the time a refund takes", () => {
  const html = server.render("/legal/refunds").replace(/<!-- -->/g, "");
  assert.ok(html.includes(`within ${legal.REFUND_TERMS.requestDays} days`));
  assert.ok(html.includes(legal.REFUND_TERMS.processingDays));
});

test("every public page's footer links to every policy", () => {
  for (const url of ["/en-us/", "/pricing", "/legal/terms"]) {
    const html = server.render(url);
    for (const p of legal.LEGAL_PAGES) assert.ok(html.includes(`href="${p.path}"`), `${url} → ${p.path}`);
  }
});

test("the policy pages are taken over in place, are not workspace names, and are served by Vercel", () => {
  const vercel = JSON.parse(readFileSync(new URL("../vercel.json", import.meta.url), "utf8"));
  for (const p of legal.LEGAL_PAGES) {
    assert.equal(enter.firstRenderIsPrerendered(p.path), true, p.path);
    assert.ok(paths.APP_PAGES.has(p.path.split("/")[1]), p.path);
    const rule = vercel.rewrites.find((r) => r.source === p.path);
    assert.equal(rule?.destination, `${p.path}.html`, p.path);
    assert.ok(vercel.rewrites.indexOf(rule) < vercel.rewrites.findIndex((r) => r.source === "/(.*)"), "before the app fallback");
  }
  assert.equal(enter.firstRenderIsPrerendered("/legal/other"), false);
});
