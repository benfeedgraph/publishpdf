// The home page for a signed-in visitor: forwarded to their workspace, and the prerendered
// landing page is only taken over in place when the app's first render is that same page
// (otherwise it stayed on screen with the dashboard drawn below it). node --test; Vite compiles the TS.
import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";
import { createServer } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
let vite, enter;
before(async () => {
  vite = await createServer({ root, logLevel: "error", server: { middlewareMode: true, hmr: false }, appType: "custom" });
  enter = await vite.ssrLoadModule("/src/enter.ts");
});
after(() => vite?.close());

const me = ({ full = true, tenants = [{ id: "t1", slug: "demo", name: "Demo", status: "active", role: "client_admin" }], admin = false } = {}) => ({
  user: { id: "u", email: "a@example.com", name: "A", is_platform_admin: admin },
  mfa: { required: false, enrolled: false, verified: false }, fully_authenticated: full, tenants,
});

test("a signed-in visitor on the home page goes to their workspace", () => {
  assert.equal(enter.homeRedirect(me()), "/demo/reports");
  assert.equal(enter.homeRedirect(me({ tenants: [], admin: true })), "/admin/tenants");
});

test("everyone else sees the home page", () => {
  assert.equal(enter.homeRedirect(undefined), null);
  assert.equal(enter.homeRedirect(null), null);
  assert.equal(enter.homeRedirect(me({ full: false })), null, "half signed in (MFA pending)");
  assert.equal(enter.homeRedirect(me({ tenants: [] })), null, "no workspace and not an admin: nowhere else to go");
});

test("the prerendered landing page is taken over in place only when the first render is that page", () => {
  assert.equal(enter.firstRenderIsLanding("/en-us/", undefined), true, "a new visitor");
  assert.equal(enter.firstRenderIsLanding("/en-us", me({ full: false })), true);
  assert.equal(enter.firstRenderIsLanding("/en-us/", me()), false, "remembered as signed in: forwarded on the first render");
  assert.equal(enter.firstRenderIsLanding("/", undefined), false, "the old homepage redirects");
  assert.equal(enter.firstRenderIsLanding("/index.html", undefined), false, "any other address renders the app");
  assert.equal(enter.firstRenderIsLanding("/demo/reports", undefined), false);
});

test("the reports page greets by time of day and first name", async () => {
  const { greeting } = await vite.ssrLoadModule("/src/pages/Home.tsx");
  assert.equal(greeting("Aarav Mehta", 14), "Good afternoon, Aarav");
  assert.equal(greeting("Demo", 9), "Good morning, Demo");
  assert.equal(greeting("  Asha  ", 19), "Good evening, Asha");
  assert.equal(greeting(null, 14), "Good afternoon", "no name: no comma");
  assert.equal(greeting("", 11), "Good morning");
});
