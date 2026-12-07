// The redesign's links, and its promise that Usage and Billing keep today's look (node --test).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { KEEP_V1_PAGES, pageOf, reportPath, workspacePath } from "../src/links.ts";

const src = (p) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");

test("links build today's /t/ addresses with paths.ts's names and arguments", () => {
  assert.equal(workspacePath("T1"), "/t/T1");
  assert.equal(workspacePath("T1", "reports"), "/t/T1");
  assert.equal(workspacePath("T1", "upload"), "/t/T1/upload");
  assert.equal(workspacePath("T1", "brand"), "/t/T1/theme");
  assert.equal(workspacePath("T1", "audit-log"), "/t/T1/audit");
  assert.equal(workspacePath("T1", "usage"), "/t/T1/usage");
  assert.equal(reportPath("T1", { id: "R1", slug: null }), "/t/T1/reports/R1");
  assert.equal(reportPath("T1", "R1", "design"), "/t/T1/reports/R1?step=design");
  assert.equal(reportPath("T1", { id: "R1" }, "review", { tab: "issues" }), "/t/T1/reports/R1?step=review&tab=issues");
});

test("pageOf reads which page an address shows", () => {
  assert.equal(pageOf("/t/T1"), "reports");
  assert.equal(pageOf("/t/T1/"), "reports");
  assert.equal(pageOf("/t/T1/upload"), "upload");
  assert.equal(pageOf("/t/T1/theme"), "brand");
  assert.equal(pageOf("/t/T1/usage"), "usage");
  assert.equal(pageOf("/t/T1/billing"), "billing");
  assert.equal(pageOf("/t/T1/reports/R1"), "report");
  assert.equal(pageOf("/admin/tenants"), null);
  assert.deepEqual([...KEEP_V1_PAGES].sort(), ["billing", "usage"]);
});

// Every class the Usage and Billing pages render.
const PAGE_FILES = ["pages/UsagePage.tsx", "pages/Billing.tsx", "pages/Credits.tsx", "components/Usage.tsx", "components/BillingUi.tsx",
  "components/AiUsage.tsx", "components/Spinner.tsx", "components/Icons.tsx"];
const pageClasses = new Set(PAGE_FILES.flatMap((f) => [...src(f).matchAll(/className=\{?[`"']([^`"']*)[`"']/g)]
  .flatMap((m) => m[1].replace(/\$\{[^}]*\}?/g, " ").split(/\s+/)).filter((c) => /^[a-z][\w-]*$/.test(c))));
const ELEMENTS = /(^|[\s>+~(,])(h[1-6]|a|p|button|input|select|textarea|table|td|th|li|ul|ol|label|span|div|section|header|svg)(?=[\s.:[#>+~)]|$)/;

/** The selectors of every rule in a stylesheet, comments removed, at-rules unwrapped. */
function selectors(css) {
  css = css.replace(/\/\*[\s\S]*?\*\//g, "");
  const out = [];
  let depth = 0, start = 0;
  for (let i = 0; i < css.length; i++) {
    if (css[i] === "{") {
      const head = css.slice(start, i).trim();
      if (!head.startsWith("@") && !/^(from|to|\d+%)/.test(head) && head) {
        // split on top-level commas only
        let d = 0, s = 0;
        for (let j = 0; j <= head.length; j++) {
          if (head[j] === "(") d++; else if (head[j] === ")") d--;
          if ((head[j] === "," && d === 0) || j === head.length) { out.push(head.slice(s, j).trim()); s = j + 1; }
        }
      }
      depth++; start = i + 1;
    } else if (css[i] === "}") { depth--; start = i + 1; }
  }
  return out;
}

test("no redesign rule can reach inside Usage or Billing", () => {
  const bad = [];
  for (const file of ["theme-folio.css", "theme-classic.css", "onboarding/onboarding.css"]) {
    for (const sel of selectors(src(file))) {
      if (sel.includes(":not(.ui-v1 *)") || sel.includes(":not(.ui-v1)") || sel.includes(".content.ui-v1")) continue;
      const subject = sel.split(/\s+|>|~|\+/).filter(Boolean).pop();
      if (/^(html|body|:root)\b/.test(subject) || /^html\[data-theme="\w+"\]$/.test(sel)) continue;  // token hosts (pinned below)
      const classes = [...sel.replace(/:(where|is|not|has)\(/g, " (").matchAll(/\.([a-z][\w-]*)/g)].map((m) => m[1]);
      // Safe when the selector needs a class those pages never use (the sidebar, the new components).
      if (classes.some((c) => !pageClasses.has(c))) continue;
      if (classes.length || ELEMENTS.test(sel)) bad.push(`${file}: ${sel}`);
    }
  }
  assert.deepEqual(bad, [], `these rules would restyle Usage/Billing:\n${bad.join("\n")}`);
});

test("Folio gives Usage and Billing back every older token it re-points", () => {
  const folio = src("theme-folio.css").replace(/\/\*[\s\S]*?\*\//g, "");
  const block = (sel) => {
    const at = folio.indexOf(`${sel} {`);
    assert.ok(at >= 0, `no ${sel} block`);
    return folio.slice(at, folio.indexOf("}", at));
  };
  const names = (b) => new Set([...b.matchAll(/(--[\w-]+)\s*:/g)].map((m) => m[1]));
  const older = new Set(["styles.css", "theme-lavender.css", "brand/brand-tokens.css"].flatMap((f) => [...names(src(f))]));
  const repointed = [...names(block('html[data-theme="folio"] body'))].filter((n) => older.has(n));
  const restored = names(block('html[data-theme="folio"] .content.ui-v1'));
  const captured = names(block("html"));
  assert.ok(repointed.length > 20);
  for (const n of repointed) {
    assert.ok(restored.has(n), `${n} is re-pointed by Folio but not restored for .ui-v1`);
    assert.ok(captured.has(`--v1-${n.slice(2)}`), `--v1-${n.slice(2)} is not captured on <html>`);
  }
});
