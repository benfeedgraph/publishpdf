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

test("a signed-in visitor in no workspace is sent to make one, not back to the home page", () => {
  // Otherwise the header says Sign in, and the sign-in page sends them home again: a loop.
  const orphan = me({ tenants: [] });
  assert.equal(enter.workspacePath(orphan), "/login");
  assert.equal(enter.dashboardPath(orphan), "/login");
  assert.equal(enter.needsWorkspace(orphan), true);
  assert.equal(enter.needsWorkspace(me()), false);
  assert.equal(enter.needsWorkspace(me({ tenants: [], admin: true })), false);
  assert.equal(enter.needsWorkspace(me({ tenants: [], full: false })), false, "MFA first");
  assert.equal(enter.needsWorkspace(null), false);
});

test("everyone else sees Sign in", () => {
  assert.equal(enter.dashboardPath(undefined), null);
  assert.equal(enter.dashboardPath(null), null);
  assert.equal(enter.dashboardPath(me({ full: false })), null, "half signed in (MFA pending)");
});

test("the prerendered English home and pricing pages are taken over in place for everyone", () => {
  assert.equal(enter.firstRenderIsPrerendered("/en-us/"), true);
  assert.equal(enter.firstRenderIsPrerendered("/en-us"), true);
  assert.equal(enter.firstRenderIsPrerendered("/pricing"), true);
  assert.equal(enter.firstRenderIsPrerendered("/"), false, "the old homepage redirects");
  assert.equal(enter.firstRenderIsPrerendered("/index.html"), false, "any other address renders the app");
  assert.equal(enter.firstRenderIsPrerendered("/demo/reports"), false);
  assert.equal(enter.firstRenderIsPrerendered("/demo/plans"), false);
});
