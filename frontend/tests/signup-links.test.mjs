// The website's "Sign in" links open /login on Sign in; its free-trial and plan buttons open
// /login?new=1, which starts on Create an account. node --test; Vite compiles the TS.
import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";
import { createServer } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
let vite, server, login, pricing;
before(async () => {
  vite = await createServer({ root, logLevel: "error", server: { middlewareMode: true, hmr: false }, appType: "custom" });
  server = await vite.ssrLoadModule("/src/entry-server.tsx");
  login = await vite.ssrLoadModule("/tests/renderLogin.tsx");
  pricing = await vite.ssrLoadModule("/src/pricing.ts");
});
after(() => vite?.close());

/** Every link on the page as [href, text without tags]. */
function links(html) {
  return [...html.matchAll(/<a\b[^>]*href="([^"]*)"[^>]*>(.*?)<\/a>/gs)].map(([, href, inner]) => [href, inner.replace(/<[^>]*>/g, "").replace(/→/g, "").trim()]);
}

for (const url of ["/", "/pricing"]) {
  test(`${url}: "Start free trial" opens Create an account, "Sign in" opens Sign in`, () => {
    const all = links(server.render(url));
    const trial = all.filter(([, text]) => text === "Start free trial");
    const signIn = all.filter(([, text]) => text === "Sign in");
    assert.ok(trial.length >= 2, `trial buttons found: ${trial.length}`);
    assert.ok(signIn.length >= 2, `sign-in links found: ${signIn.length}`);
    for (const [href] of trial) assert.equal(href, "/login?new=1");
    for (const [href] of signIn) assert.equal(href, "/login");
  });
}

test("/pricing: every plan's button opens Create an account", () => {
  const all = links(server.render("/pricing"));
  for (const p of pricing.PUBLIC_PLANS) {
    const hrefs = all.filter(([, text]) => text === p.cta).map(([href]) => href);
    assert.ok(hrefs.length > 0, p.cta);
    for (const href of hrefs) assert.equal(href, "/login?new=1", p.cta);
  }
});

test("/login starts on Sign in", () => {
  const html = login.render("/login");
  assert.ok(html.includes(">Sign in</h1>"));
  assert.ok(!html.includes('aria-label="First name"'));
  assert.ok(html.includes(">Create an account</button>"), "with the switch to Create an account");
});

test("/login?new=1 starts on Create an account", () => {
  const html = login.render("/login?new=1");
  assert.ok(html.includes(">Create an account</h1>"));
  assert.ok(html.includes('aria-label="First name"') && html.includes('aria-label="Last name"'));
  assert.ok(html.includes(">Sign in here</button>"), "with the switch back to Sign in");
});
