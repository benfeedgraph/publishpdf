// After `vite build`: write the public pages as prerendered HTML (dist/index.html, served for
// "/"; dist/pricing.html, for "/pricing") and keep the plain app shell for every other route
// (dist/app.html, noindex).
import { readFileSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const dist = join(root, "dist");
const { render } = await import(join(root, "dist-ssr", "entry-server.js"));

const shell = readFileSync(join(dist, "index.html"), "utf8");
writeFileSync(join(dist, "app.html"), shell);

const description = "PublishPDF turns report PDFs into fast, on-brand web pages: every figure checked against the PDF, readable on any screen, found by search and AI.";
const landing = shell
  .replace('<div id="root"></div>', `<div id="root">${render("/")}</div>`)
  .replace('<meta name="robots" content="noindex, nofollow" />', '<meta name="robots" content="index, follow" />')
  .replace("<title>PublishPDF</title>",
    `<title>PublishPDF: report PDFs, rebuilt for the web</title>\n    <meta name="description" content="${description}" />` +
    `\n    <meta property="og:title" content="PublishPDF: report PDFs, rebuilt for the web" />\n    <meta property="og:description" content="${description}" />`);
if (!landing.includes('class="lp"')) throw new Error("prerender produced no landing markup");
writeFileSync(join(dist, "index.html"), landing);

const pricingDescription = "PublishPDF plans: a 7-day free trial, then Starter at ₹2,499 or Pro at ₹7,999 a month, priced by the AI credits you use. Building pages and all nine figure checks are free.";
const pricing = shell
  .replace('<div id="root"></div>', `<div id="root">${render("/pricing")}</div>`)
  .replace('<meta name="robots" content="noindex, nofollow" />', '<meta name="robots" content="index, follow" />')
  .replace("<title>PublishPDF</title>",
    `<title>Pricing · PublishPDF</title>\n    <meta name="description" content="${pricingDescription}" />` +
    `\n    <meta property="og:title" content="Pricing · PublishPDF" />\n    <meta property="og:description" content="${pricingDescription}" />`);
if (!pricing.includes('class="lp pr"')) throw new Error("prerender produced no pricing markup");
writeFileSync(join(dist, "pricing.html"), pricing);
rmSync(join(root, "dist-ssr"), { recursive: true, force: true });
console.log(`prerendered landing page: ${(landing.length / 1024).toFixed(1)} KB, pricing page: ${(pricing.length / 1024).toFixed(1)} KB`);
