// The first-run guide (components/GettingStarted.tsx): which step a new account is on, from the
// report it follows. node --test; Vite compiles the TS.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";
import { createServer } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
let vite, guide;
before(async () => {
  vite = await createServer({ root, logLevel: "error", server: { middlewareMode: true, hmr: false }, appType: "custom" });
  guide = await vite.ssrLoadModule("/src/components/GettingStarted.tsx");
});
after(() => vite?.close());

const report = (status, live = false) => ({ id: "r1", live_version_id: live ? "v1" : null, latest_version: status ? { status } : null });
const at = (r, reviewed = false) => guide.guideProgress(r, reviewed).at;

test("a new account starts on Upload a PDF", () => {
  assert.equal(at(undefined), 0);
});

test("while the PDF is read and checked, or needs a decision, the guide stays on Extract & verify", () => {
  assert.equal(at(report("processing")), 1);
  assert.equal(at(report("validation_issues")), 1);
  assert.equal(at(report("failed")), 1);
  assert.equal(at(report(null)), 1);   // uploaded, no version yet
});

test("checked: Review page, then Approve & publish once they move on to it", () => {
  assert.equal(at(report("needs_review")), 2);
  assert.equal(at(report("needs_review"), true), 3);
});

test("reviewed before the checks finished doesn't skip Review page", () => {
  assert.equal(at(report("processing"), true), 1);
});

test("live: every step is done, even with a new draft being built", () => {
  assert.equal(at(report("published", true)), -1);
  assert.equal(at(report("processing", true)), -1);
  assert.deepEqual(guide.guideProgress(report("published", true), false).done, [true, true, true, true]);
});

test("a new tour picks up the most recently changed PDF that isn't live yet, or none", () => {
  const r = (id, updated, live = false) => ({ id, updated_at: updated, live_version_id: live ? "v" : null });
  assert.equal(guide.inProgress([r("a", "2026-12-01T00:00:00Z"), r("b", "2026-12-03T00:00:00Z"), r("c", "2026-12-05T00:00:00Z", true)]).id, "b");
  assert.equal(guide.inProgress([r("c", "2026-12-05T00:00:00Z", true)]), undefined);
  assert.equal(guide.inProgress([]), undefined);
});

test("the guide's own words have no em dashes", () => {
  const src = readFileSync(new URL("../src/components/GettingStarted.tsx", import.meta.url), "utf8");
  assert.ok(!src.includes("—"));
});
