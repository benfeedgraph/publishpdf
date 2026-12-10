// The home page for a signed-in visitor: shown like everyone else's (so going back from the app
// returns to the website), with a button to their workspace; the prerendered public pages are
// taken over in place. node --test; Vite compiles the TS.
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

test("a signed-in visitor gets a dashboard button to their workspace", () => {
  assert.equal(enter.dashboardPath(me()), "/demo/reports");
  assert.equal(enter.dashboardPath(me({ tenants: [], admin: true })), "/admin/tenants");
});

test("everyone else sees Sign in", () => {
  assert.equal(enter.dashboardPath(undefined), null);
  assert.equal(enter.dashboardPath(null), null);
  assert.equal(enter.dashboardPath(me({ full: false })), null, "half signed in (MFA pending)");
  assert.equal(enter.dashboardPath(me({ tenants: [] })), null, "no workspace and not an admin: nowhere else to go");
});

test("the prerendered home and pricing pages are taken over in place for everyone", () => {
  assert.equal(enter.firstRenderIsPrerendered("/en-us/"), true);
  assert.equal(enter.firstRenderIsPrerendered("/en-us"), true);
  assert.equal(enter.firstRenderIsPrerendered("/pricing"), true);
  assert.equal(enter.firstRenderIsPrerendered("/"), false, "the old homepage redirects to /en-us/");
  assert.equal(enter.firstRenderIsPrerendered("/index.html"), false, "any other address renders the app");
  assert.equal(enter.firstRenderIsPrerendered("/demo/reports"), false);
  assert.equal(enter.firstRenderIsPrerendered("/demo/plans"), false);
});

test("the reports page greets by time of day and first name", async () => {
  const { greeting } = await vite.ssrLoadModule("/src/pages/Home.tsx");
  assert.equal(greeting("Aarav Mehta", 14), "Good afternoon, Aarav");
  assert.equal(greeting("Demo", 9), "Good morning, Demo");
  assert.equal(greeting("  Asha  ", 19), "Good evening, Asha");
  assert.equal(greeting(null, 14), "Good afternoon", "no name: no comma");
  assert.equal(greeting("", 11), "Good morning");
});
