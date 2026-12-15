// After `vite build`: write the public pages as prerendered HTML (dist/en-us/index.html, served for
// "/en-us/"; dist/pricing.html, for "/pricing"; dist/legal/terms.html and the other policy pages,
// for "/legal/terms" and so on, and dist/contact.html, for "/contact") and keep the plain app shell for every other route
// (dist/app.html, noindex).
import { mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const dist = join(root, "dist");
const { render, PUBLIC_HOME, LEGAL_PAGES } = await import(join(root, "dist-ssr", "entry-server.js"));

const shell = readFileSync(join(dist, "index.html"), "utf8");
writeFileSync(join(dist, "app.html"), shell);

const description = "Turn any PDF into a web page you can share. Upload a brochure, guide, paper or report and get a hosted page with its own link: no download, readable on phones, found by search and AI.";
const canonical = new URL(PUBLIC_HOME, "https://publishpdf.ai").href;
const landing = shell
  .replace('<html lang="en">', '<html lang="en-US">')
  .replace('<div id="root"></div>', `<div id="root">${render(PUBLIC_HOME)}</div>`)
  .replace('<meta name="robots" content="noindex, nofollow" />', '<meta name="robots" content="index, follow" />')
  .replace("<title>PublishPDF</title>",
    `<title>PublishPDF: turn any PDF into a page you can share</title>\n    <meta name="description" content="${description}" />` +
    `\n    <link rel="canonical" href="${canonical}" />\n    <link rel="alternate" hreflang="en-US" href="${canonical}" />` +
    `\n    <meta property="og:url" content="${canonical}" />\n    <meta property="og:locale" content="en_US" />` +
    `\n    <meta property="og:title" content="PublishPDF: turn any PDF into a page you can share" />\n    <meta property="og:description" content="${description}" />`);
if (!landing.includes('class="lp"')) throw new Error("prerender produced no landing markup");
const landingDirectory = join(dist, PUBLIC_HOME);
mkdirSync(landingDirectory, { recursive: true });
writeFileSync(join(landingDirectory, "index.html"), landing);

const pricingDescription = "PublishPDF plans: a 7-day free trial, then Starter at $29 for about 450 pages a month or Pro at $99 for about 1,800 pages a month, with two months free on yearly plans. Every PDF becomes a hosted page with a link you can share.";
const pricing = shell
  .replace('<div id="root"></div>', `<div id="root">${render("/pricing")}</div>`)
  .replace('<meta name="robots" content="noindex, nofollow" />', '<meta name="robots" content="index, follow" />')
  .replace("<title>PublishPDF</title>",
    `<title>Pricing · PublishPDF</title>\n    <meta name="description" content="${pricingDescription}" />` +
    `\n    <meta property="og:title" content="Pricing · PublishPDF" />\n    <meta property="og:description" content="${pricingDescription}" />`);
if (!pricing.includes('class="lp pr"')) throw new Error("prerender produced no pricing markup");
writeFileSync(join(dist, "pricing.html"), pricing);

// The policy pages (src/legal.ts): terms, privacy, refunds, shipping, about and contact.
const attr = (s) => s.replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;");
for (const p of LEGAL_PAGES) {
  const title = attr(`${p.title} · PublishPDF`);
  const html = shell
    .replace('<div id="root"></div>', `<div id="root">${render(p.path)}</div>`)
    .replace('<meta name="robots" content="noindex, nofollow" />', '<meta name="robots" content="index, follow" />')
    .replace("<title>PublishPDF</title>",
      `<title>${title}</title>\n    <meta name="description" content="${attr(p.description)}" />` +
      `\n    <link rel="canonical" href="https://publishpdf.ai${p.path}" />` +
      `\n    <meta property="og:title" content="${title}" />\n    <meta property="og:description" content="${attr(p.description)}" />`);
  if (!html.includes('class="lp lg"')) throw new Error(`prerender produced no markup for ${p.path}`);
  const file = join(dist, `${p.path}.html`);
  mkdirSync(dirname(file), { recursive: true });
  writeFileSync(file, html);
}
rmSync(join(root, "dist-ssr"), { recursive: true, force: true });
console.log(`prerendered landing page: ${(landing.length / 1024).toFixed(1)} KB, pricing page: ${(pricing.length / 1024).toFixed(1)} KB, ${LEGAL_PAGES.length} policy pages`);
