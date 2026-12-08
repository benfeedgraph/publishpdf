// Dashboard addresses are names and small numbers, never ids; an old address (/t/{id}/...?v=&issue=)
// turns into today's address of the same page (node --test; Vite compiles the TS).
import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";
import { createServer } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
let vite, paths, ws;
before(async () => {
  vite = await createServer({ root, logLevel: "error", server: { middlewareMode: true, hmr: false }, appType: "custom" });
  paths = await vite.ssrLoadModule("/src/paths.ts");
  ws = await vite.ssrLoadModule("/src/workspace.tsx");
});
after(() => vite?.close());

const UUID = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i;
const T = "af2ef6cc-f15a-417f-b0af-36e4c755642a", OTHER = "c3192dba-f925-4c0a-9ac9-74654c6523f3";
const R = "4555d784-0c1f-4e09-aecc-ba8ed2a378d9", V1 = "33088d4b-3540-4d77-a053-ce459ae6c88b", V2 = "0b6c1c7e-1111-4e09-aecc-ba8ed2a378d9";
const I = "bcacef9a-ce72-4ad6-88f2-0123456789ab";
const me = (admin = false) => ({ user: { id: "u", email: "a@example.com", name: "A", is_platform_admin: admin },
  mfa: { required: false, enrolled: false, verified: false }, fully_authenticated: true,
  tenants: [{ id: T, slug: "demo-co", name: "Demo Co (synthetic)", status: "active", role: "client_admin" }] });
const report = { id: R, slug: "q2-fy2027-quarterly-results", versions: [{ id: V2, version_no: 2 }, { id: V1, version_no: 1 }] };

// The API as the old addresses would find it: this workspace's report, one item, nothing else.
function serve(calls) {
  globalThis.fetch = async (url) => {
    calls.push(url);
    const json = (status, body) => ({ status, ok: status < 400, json: async () => body });
    if (url === `/api/tenants/${T}/reports/${R}`) return json(200, report);
    if (url.startsWith(`/api/tenants/${T}/reports/${R}/versions/`) && url.endsWith("/issues"))
      return json(200, { issues: [{ id: "other", no: 3 }, { id: I, no: 12 }] });
    if (url === `/api/tenants/${OTHER}`) return json(200, { id: OTHER, slug: "other-ltd" });
    return json(404, { detail: "Not found." });
  };
}
const to = (path, search = "", who = me()) => ws.newAddress(who, path.split("/")[2], path.split("/").slice(3).join("/"), new URLSearchParams(search));

test("addresses are built from names and version / item numbers", () => {
  const { reportPath, workspacePath } = paths;
  assert.equal(workspacePath("demo-co"), "/demo-co/reports");
  assert.equal(workspacePath("demo-co", "brand"), "/demo-co/brand");
  assert.equal(reportPath("demo-co", report), "/demo-co/reports/q2-fy2027-quarterly-results");
  assert.equal(reportPath("demo-co", report, "verify", { version: 1, item: 12 }), "/demo-co/reports/q2-fy2027-quarterly-results/verify?version=1&item=12");
  assert.equal(reportPath("demo-co", report, "review", { tab: "issues" }), "/demo-co/reports/q2-fy2027-quarterly-results/review?tab=issues");
  for (const p of [workspacePath("demo-co", "audit-log"), reportPath("demo-co", report, "publish", { version: 1 })]) assert.doesNotMatch(p, UUID);
});

test("an old report address with ?v= and &issue= opens the same version, step and item", async () => {
  const calls = [];
  serve(calls);
  assert.equal(await to(`/t/${T}/reports/${R}`, `v=${V1}&step=verify&issue=${I}`), "/demo-co/reports/q2-fy2027-quarterly-results/verify?version=1&item=12");
  // the newest version has no ?version; an unknown step is left to the page to choose
  assert.equal(await to(`/t/${T}/reports/${R}`, `v=${V2}&step=design`), "/demo-co/reports/q2-fy2027-quarterly-results/design");
  assert.equal(await to(`/t/${T}/reports/${R}`, "step=nope&tab=issues"), "/demo-co/reports/q2-fy2027-quarterly-results?tab=issues");
  assert.equal(await to(`/t/${T}/reports/${R}`, `v=${V1}&step=review&issue=gone`), "/demo-co/reports/q2-fy2027-quarterly-results/review?version=1");
});

test("old page addresses go to today's page names", async () => {
  serve([]);
  const pages = { "": "/demo-co/reports", reports: "/demo-co/reports", theme: "/demo-co/brand", audit: "/demo-co/audit-log", credits: "/demo-co/usage",
    domain: "/demo-co/domain", analytics: "/demo-co/analytics", team: "/demo-co/team", usage: "/demo-co/usage", billing: "/demo-co/billing",
    settings: "/demo-co/settings", upload: "/demo-co/upload", jobs: "/demo-co/jobs" };
  for (const [old, now] of Object.entries(pages)) assert.equal(await to(`/t/${T}/${old}`), now, old);
  assert.equal(await to(`/t/${T}/usage`, "tab=analytics"), "/demo-co/usage?tab=analytics");
});

test("a workspace you aren't in is not found, without asking the API; a platform admin's view is", async () => {
  const calls = [];
  serve(calls);
  assert.equal(await to(`/t/${OTHER}/reports`), null);
  assert.equal(await to(`/t/not-an-id/reports`), null);
  assert.deepEqual(calls, []);
  assert.equal(await to(`/t/${OTHER}/theme`, "", me(true)), "/other-ltd/brand");
  // a report the API won't show (another workspace's, a deleted one) is not found either
  assert.equal(await to(`/t/${T}/reports/${OTHER}`), null);
  assert.equal(await to(`/t/${T}/reports/not-an-id`), null);
});
