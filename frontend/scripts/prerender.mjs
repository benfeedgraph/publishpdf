// After `vite build`: write the public pages as prerendered HTML (dist/en-us/index.html, served for
// "/en-us/"; dist/pricing.html, for "/pricing") and keep the plain app shell for every other route
// (dist/app.html, noindex).
import { mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const dist = join(root, "dist");
const { render, PUBLIC_HOME } = await import(join(root, "dist-ssr", "entry-server.js"));

const shell = readFileSync(join(dist, "index.html"), "utf8");
writeFileSync(join(dist, "app.html"), shell);

const description = "Your results, annual reports and investor decks hide their numbers from AI in PDFs. PublishPDF checks every figure against the PDF and publishes it as a page on your domain that AI and search can read, quote and link to.";
const canonical = new URL(PUBLIC_HOME, "https://publishpdf.ai").href;
const landing = shell
  .replace('<html lang="en">', '<html lang="en-US">')
  .replace('<div id="root"></div>', `<div id="root">${render(PUBLIC_HOME)}</div>`)
  .replace('<meta name="robots" content="noindex, nofollow" />', '<meta name="robots" content="index, follow" />')
  .replace("<title>PublishPDF</title>",
    `<title>PublishPDF: make AI know the data in your PDF reports</title>\n    <meta name="description" content="${description}" />` +
    `\n    <link rel="canonical" href="${canonical}" />\n    <link rel="alternate" hreflang="en-US" href="${canonical}" />` +
    `\n    <meta property="og:url" content="${canonical}" />\n    <meta property="og:locale" content="en_US" />` +
    `\n    <meta property="og:title" content="PublishPDF: make AI know the data in your PDF reports" />\n    <meta property="og:description" content="${description}" />`);
if (!landing.includes('class="lp"')) throw new Error("prerender produced no landing markup");
const landingDirectory = join(dist, PUBLIC_HOME);
mkdirSync(landingDirectory, { recursive: true });
writeFileSync(join(landingDirectory, "index.html"), landing);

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
