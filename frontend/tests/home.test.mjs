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
  assert.equal(enter.firstRenderIsLanding("/", undefined), true, "a new visitor");
  assert.equal(enter.firstRenderIsLanding("/", me({ full: false })), true);
  assert.equal(enter.firstRenderIsLanding("/", me()), false, "remembered as signed in: forwarded on the first render");
  assert.equal(enter.firstRenderIsLanding("/index.html", undefined), false, "any other address renders the app");
  assert.equal(enter.firstRenderIsLanding("/demo/reports", undefined), false);
});

test("the prerendered pricing page is taken over in place for everyone", () => {
  assert.equal(enter.firstRenderIsPrerendered("/pricing", undefined), true);
  assert.equal(enter.firstRenderIsPrerendered("/pricing", me()), true, "signed in: /pricing isn't forwarded");
  assert.equal(enter.firstRenderIsPrerendered("/", undefined), true);
  assert.equal(enter.firstRenderIsPrerendered("/", me()), false);
  assert.equal(enter.firstRenderIsPrerendered("/demo/plans", undefined), false);
});
