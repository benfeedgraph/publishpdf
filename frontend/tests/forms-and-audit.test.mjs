// The upload form's Currency and Reporting unit checks (src/reportFields.ts: the same rules the
// server applies) and how the audit log reads (src/auditFormat.ts). node --test; Vite compiles the TS.
import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";
import { createServer } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
let vite, fields, audit;
before(async () => {
  vite = await createServer({ root, logLevel: "error", server: { middlewareMode: true, hmr: false }, appType: "custom" });
  fields = await vite.ssrLoadModule("/src/reportFields.ts");
  audit = await vite.ssrLoadModule("/src/auditFormat.ts");
});
after(() => vite?.close());

test("currency must be a real 3-letter code", () => {
  assert.equal(fields.currencyError("INR"), null);
  assert.equal(fields.currencyError("usd"), null);
  assert.match(fields.currencyError("987"), /3-letter/);
  assert.match(fields.currencyError("XYZ"), /isn't a currency code/);
});

test("reporting unit is a currency and a scale, nothing else", () => {
  for (const ok of ["₹ crore", "crore", "₹ lakh", "Rs. in lakhs", "USD million", "₹ '000"]) {
    assert.equal(fields.unitError(ok, ok.startsWith("USD") ? "USD" : "INR"), null, ok);
  }
  assert.match(fields.unitError("ghy crore", "INR"), /currency and a scale/);
  assert.match(fields.unitError("crore crore", "INR"), /currency and a scale/);
  assert.match(fields.unitError("USD million", "INR"), /Make them match/);
  assert.deepEqual(fields.unitSuggestions("INR").slice(0, 2), ["₹ crore", "₹ lakh"]);
  assert.deepEqual(fields.unitSuggestions("USD"), ["USD million", "USD billion", "USD thousand"]);
});

test("audit actions get a plain label and a colour", () => {
  assert.equal(audit.actionLabel("team.member_removed"), "Team member removed");
  assert.equal(audit.actionLabel("tenant.plan_changed"), "Plan changed");
  assert.equal(audit.actionTone("team.member_removed"), "bad");
  assert.equal(audit.actionTone("report.published"), "ok");
  assert.equal(audit.actionTone("team.role_changed"), "role");
  assert.equal(audit.actionTone("analytics.changed"), "info");
  assert.equal(audit.actionTone("pipeline.validated"), "muted");
  assert.equal(audit.actionCategory("tenant.payment_failed"), "Billing");
});

test("audit changes list each field's before and after", () => {
  const e = { id: 1, at: "", actor: null, action: "analytics.changed", target_type: null, target_id: null,
    before: { ga4_measurement_id: "G-OLD1234567", consent_banner_enabled: true },
    after: { ga4_measurement_id: "G-NEW1234567", consent_banner_enabled: true } };
  assert.deepEqual(audit.changes(e), [{ field: "GA4 measurement ID", before: "G-OLD1234567", after: "G-NEW1234567" }]);
  assert.equal(audit.summary(e), "Changed GA4 measurement ID");
  assert.equal(audit.summary({ ...e, before: null, after: { run: 2, passed: 63 } }), "run: 2 · passed: 63");
  assert.match(audit.toCsv([e]), /^When,Who,Action,Summary,Before,After\n/);
});

test("an upload is offered as a new version only of a report of the same year, period and type", () => {
  const reports = [
    { id: "a", fiscal_year: 2026, period: "q2", report_type: "quarterly_results" },
    { id: "b", fiscal_year: 2026, period: "q3", report_type: "quarterly_results" },
    { id: "c", fiscal_year: 2026, period: "q2", report_type: "investor_presentation" },
  ];
  assert.deepEqual(fields.samePeriodReports(reports, 2026, "q2", "quarterly_results").map((r) => r.id), ["a"]);
  assert.deepEqual(fields.samePeriodReports(reports, 2025, "q2", "quarterly_results"), []);
  // the Year box not read yet, or no period or type chosen: nothing is offered
  assert.deepEqual(fields.samePeriodReports(reports, undefined, "q2", "quarterly_results"), []);
  assert.deepEqual(fields.samePeriodReports(reports, 2026, "", "quarterly_results"), []);
});
