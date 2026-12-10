// Prerender the public English homepage. Dashboard routes use the noindex app shell.
import { mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const dist = join(root, "dist");
const { render, PUBLIC_HOME } = await import(join(root, "dist-ssr", "entry-server.js"));

const shell = readFileSync(join(dist, "index.html"), "utf8");
writeFileSync(join(dist, "app.html"), shell);

const description = "PublishPDF turns report PDFs into fast, on-brand web pages: every figure checked against the PDF, readable on any screen, found by search and AI.";
const canonical = new URL(PUBLIC_HOME, "https://publishpdf.ai").href;
const landing = shell
  .replace('<html lang="en">', '<html lang="en-US">')
  .replace('<div id="root"></div>', `<div id="root">${render(PUBLIC_HOME)}</div>`)
  .replace('<meta name="robots" content="noindex, nofollow" />', '<meta name="robots" content="index, follow" />')
  .replace("<title>PublishPDF</title>",
    `<title>PublishPDF: report PDFs, rebuilt for the web</title>\n    <meta name="description" content="${description}" />` +
    `\n    <link rel="canonical" href="${canonical}" />\n    <link rel="alternate" hreflang="en-US" href="${canonical}" />` +
    `\n    <meta property="og:url" content="${canonical}" />\n    <meta property="og:locale" content="en_US" />` +
    `\n    <meta property="og:title" content="PublishPDF: report PDFs, rebuilt for the web" />\n    <meta property="og:description" content="${description}" />`);
if (!landing.includes('class="lp"')) throw new Error("prerender produced no landing markup");
const landingDirectory = join(dist, PUBLIC_HOME);
mkdirSync(landingDirectory, { recursive: true });
writeFileSync(join(landingDirectory, "index.html"), landing);
rmSync(join(root, "dist-ssr"), { recursive: true, force: true });
console.log(`prerendered landing page: ${(landing.length / 1024).toFixed(1)} KB`);
