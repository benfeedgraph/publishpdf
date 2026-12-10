// Look at the built site as the app shows it (Step 3 Review preview, JavaScript on, one Chrome).
//   node qa/v2/shoot.mjs <run-dir> [--mobile 1,4,9] [--site preview|published]
// For every PDF page: the web region holding it (from its anchor #pN to the next page's anchor),
// screenshotted at 1440 px (web/w1440-pNN.jpg) and, for the --mobile sample, at 390 px
// (web/w390-pNN.jpg). Writes <run-dir>/dom.json: per page the region's visible text in DOM order,
// its text boxes (for the overlap check), pictures, SVGs (charts), tables, headings, white boxes.
import { readFileSync, writeFileSync, mkdirSync, existsSync } from "node:fs";
import { joinSections } from "./section_regions.mjs";
import { chromium } from "/Users/diyavirmani/Desktop/pp/apply19-qa/browser/node_modules/playwright-core/index.mjs";

const args = process.argv.slice(2);
const dir = args[0];
const opt = (k, d) => { const i = args.indexOf(k); return i > 0 ? args[i + 1] : d; };
const siteKind = opt("--site", "preview");
const run = JSON.parse(readFileSync(`${dir}/run.json`, "utf8"));
const apiOrigin = new URL(run.api);
const facts = JSON.parse(readFileSync(`${dir}/pdf/facts.json`, "utf8"));
const nPages = facts.pages.length;
const mobile = new Set((opt("--mobile", "") || "").split(",").filter(Boolean).map(Number));
if (!mobile.size) for (let n = 1; n <= nPages; n += 6) mobile.add(n);
const root = siteKind === "published" ? run.published_root : run.preview_root;
const pages = (siteKind === "published" ? run.published_pages : run.preview_pages).filter((p) => p.file);
mkdirSync(`${dir}/web`, { recursive: true });
const mainSchema = existsSync(dir + "/schema.json") ? JSON.parse(readFileSync(dir + "/schema.json", "utf8")) : {};
const sectionOrder = new Map((mainSchema.sections || []).map((s, i) => [s.id, i]));
const owners = new Map();
for (const section of mainSchema.sections || []) for (const n of section.pages || []) {
  if (!owners.has(n)) owners.set(n, new Set());
  owners.get(n).add(section.id);
}
const shared = [...owners].filter(([, sections]) => sections.size > 1).map(([n]) => n);


// Runs in the page: everything the checks need about each PDF page's web region.
function extract(sharedPages = []) {
  const split = new Set(sharedPages);
  const ANCH = /^p(\d+)$/;
  const main = document.querySelector("main") || document.body;
  const SKIP = "script,style,noscript,template,nav,[data-nocheck],.to-top" + (split.size ? ",footer" : "");
  const near = (c) => { const m = c.match(/rgba?\(([^)]+)\)/); if (!m) return null; const v = m[1].split(",").map(Number); return { r: v[0], g: v[1], b: v[2], a: v.length > 3 ? v[3] : 1 }; };
  const white = (c) => c && c.a >= 0.9 && c.r >= 242 && c.g >= 242 && c.b >= 242;
  const effBg = (el) => { for (let e = el; e; e = e.parentElement) { const c = near(getComputedStyle(e).backgroundColor); if (c && c.a > 0.05) return c; } return { r: 255, g: 255, b: 255, a: 1 }; };
  const box = (r) => ({ x: Math.round(r.left), y: Math.round(r.top + scrollY), w: Math.round(r.width), h: Math.round(r.height) });
  const regions = new Map();   // page/section -> region
  const anchors = [];
  const blank = () => ({ text: [], chunkEls: [], nodes: [], hidden: [], rects: [], imgs: [], svgs: [], cuts: [], tables: [], headings: [], whiteBoxes: [], dupAnchor: false });
  // A chart or diagram placed as it is in the PDF (a vector cut or the PDF's picture) = a "cut":
  // an <img> or an inline <svg>. Its container is its <figure> (or itself), plus a <details> or
  // <table> right after it (the chart's values table may sit there). A cut may declare the PDF
  // area it shows with data-page / data-bbox (PDF points) on itself or an ancestor.
  // the part of an element actually shown: its box cut by every ancestor that clips its overflow
  // (a picture may be a larger image shifted inside a clipping frame)
  const shownRect = (el, r) => {
    let L = r.left, T = r.top, Rt = r.right, B = r.bottom;
    for (let a = el.parentElement; a && a !== document.body; a = a.parentElement) {
      const s = getComputedStyle(a);
      if (s.overflowX !== "visible" || s.overflowY !== "visible") {
        const q = a.getBoundingClientRect();
        L = Math.max(L, q.left); T = Math.max(T, q.top); Rt = Math.min(Rt, q.right); B = Math.min(B, q.bottom);
      }
    }
    return { left: L, top: T, width: Math.max(0, Rt - L), height: Math.max(0, B - T) };
  };
  const addCut = (R, el, kind, r0) => {
    const r = shownRect(el, r0);
    const cont = el.closest("figure") || el;
    const conts = [cont];
    const sib = cont.nextElementSibling;
    if (sib && sib.matches("details, table")) conts.push(sib);
    const tables = conts.flatMap((c) => c.matches("table") ? [c] : [...c.querySelectorAll("table")]);
    tables.forEach((t) => { t.dataset.v2harnessValues = "1"; });   // a chart's values table, not a page table
    const dec = el.closest("[data-bbox]");
    const bb = dec ? (dec.getAttribute("data-bbox").match(/-?\d+(?:\.\d+)?/g) || []).map(Number) : null;   // "x0 y0 x1 y1", "x0,y0,..." or "[x0, y0, ...]"
    R.cuts.push({ i: R.cuts.length, kind, box: box(r), src: kind === "img" ? (el.getAttribute("src") || "").split("/").pop() : null,
      declared: bb && bb.length === 4 && bb.every(Number.isFinite) ? { page: +(dec.getAttribute("data-page") || 0) || null, bbox: bb } : null,
      svgText: kind === "svg" ? [...el.querySelectorAll("text")].map((t) => t.textContent.trim()).filter(Boolean).join(" ").slice(0, 4000) : "",
      tableText: tables.map((t) => t.textContent.replace(/\s+/g, " ").trim()).join(" | ").slice(0, 6000),
      tableMultipliers: tables.flatMap(t => [...t.querySelectorAll("td")].map(cell => cell.textContent.trim())
        .filter(value => /^(?:\d+(?:\.\d+)?\s*)?[x×]$/i.test(value))),
      tableNumeric: tables.reduce((a, t) => a + [...t.querySelectorAll("td")].filter((c) => /\d/.test(c.textContent)).length, 0),
      inDetails: tables.some((t) => !!t.closest("details")),
      figText: conts.map((c) => c.textContent.replace(/\s+/g, " ").trim()).join(" ").slice(0, 6000),
      contAttrs: Object.fromEntries([...cont.attributes].filter((a) => a.name.startsWith("data-") || a.name === "class").map((a) => [a.name, a.value.slice(0, 120)])),
      _conts: conts });
  };
  // content before the first anchor (the web page's own title) belongs to the first page on it
  let pre = blank(), cur = pre, order = 0;
  const ownerOf = el => {
    const owner = el.closest("section[data-section][data-pages]");
    if (owner) return owner;
    // The renderer places the chapter's first page marker and its h1 immediately before the section.
    let next = el.closest("p.v2-pm,h1.web-sec-title")?.nextElementSibling;
    if (next?.matches("h1.web-sec-title")) next = next.nextElementSibling;
    return next?.matches("section[data-section][data-pages]") ? next : null;
  };
  const sectionOf = el => ownerOf(el)?.dataset.section || null;
  const keyFor = (n, section) => split.has(n) ? n + "/" + (section || "") : String(n);
  const reg = (n, el, anchor) => {
    const section = sectionOf(el), key = keyFor(n, section);
    if (regions.has(key)) {
      const R = regions.get(key);
      if (anchor) R.dupAnchor = ++R.anchorCount > 1;
      return R;
    }
    const R = (!split.has(n) && pre) || blank(); pre = null;
    Object.assign(R, {page:n, section, order:order++, anchorCount:anchor ? 1 : 0,
      anchorY:visible(el) ? Math.round(el.getBoundingClientRect().top + scrollY) : null,
      anchorTag:el.tagName, anchorInTable:!!el.closest("table")});
    regions.set(key, R); return R;
  };
  // Continuation markers identify the physical page without duplicating its one #pN link.
  const continuation = el => {
    if (!el.matches("section[data-section][data-pages],h1.web-sec-title,p.v2-pm,tbody[data-page]")) return null;
    const owner = ownerOf(el);
    if (!owner) return null;
    const pages = owner.getAttribute("data-pages").split(/\s+/).map(Number);
    let n = null;
    if (el === owner || el.matches("h1.web-sec-title")) n = pages[0];
    else if (el.matches('p.v2-pm[data-nocheck="page"]')) n = Number(/^\s*Page\s+(\d+)\b/.exec(el.textContent)?.[1]);
    else if (el.matches("tbody[data-page]")) n = Number(el.dataset.page);
    if (n && !pages.includes(n)) return -1;
    return split.has(n) ? n : null;
  };
  // shown to a reader: not display:none / hidden / transparent, and not the screen-reader-only
  // pattern (a 1 px box with its overflow clipped), which only assistive tech and crawlers read
  const srOnly = (el, s) => (el.offsetWidth <= 2 || el.offsetHeight <= 2) &&
    (s.overflow === "hidden" || s.overflowX === "hidden" || (s.clip && s.clip !== "auto") || /inset\(50%/.test(s.clipPath || ""));
  // a closed <details>' content (not its <summary>) is not shown, though Chrome still gives it boxes
  const closedDetails = (el) => { const d = el.closest("details:not([open])"); return !!d && !el.closest("summary"); };
  const visible = (el) => {
    const s = getComputedStyle(el);
    if (s.display === "none" || s.visibility === "hidden" || parseFloat(s.opacity || "1") <= 0.02) return false;
    if (el.tagName !== "DETAILS" && closedDetails(el)) return false;
    return !srOnly(el, s);
  };
  const tw = document.createTreeWalker(main, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, {
    acceptNode: (n) => {
      if (n.nodeType !== 1 || ANCH.test(n.id || "") || (n.matches("p.v2-pm") && continuation(n))) return NodeFilter.FILTER_ACCEPT;
      if (n.matches(SKIP)) return NodeFilter.FILTER_REJECT;
      if (visible(n)) return NodeFilter.FILTER_ACCEPT;
      const s = getComputedStyle(n);   // screen-reader-only text, a closed <details>: kept apart (in the HTML, not shown as text)
      if (s.display !== "none" && (srOnly(n, s) || closedDetails(n)) && n.textContent.trim()) cur.hidden.push(n.textContent.replace(/\s+/g, " ").trim());
      return NodeFilter.FILTER_REJECT;
    },
  });
  const later = {};   // table parts that belong to a page whose anchor sits inside the table
  const pageBg = effBg(main);
  const pageWhite = white(pageBg);
  let tid = 0;
  for (let node = tw.nextNode(); node; node = tw.nextNode()) {
    if (node.nodeType === 1) {
      const el = node;
      const m = el.id && el.id.match(ANCH);
      if (m) {
        const n = Number(m[1]);
        anchors.push(n);
        const owner = split.size ? ownerOf(el) : null;
        const outside = owner && !owner.dataset.pages.split(/\s+/).map(Number).includes(n);
        cur = outside ? blank() : reg(n, el, true);
        continue;
      }
      const sourcePage = split.size && continuation(el);
      if (sourcePage === -1) cur = blank();
      else if (sourcePage) cur = reg(sourcePage, el, false);
      if (split.has(cur.page) && sectionOf(el) !== cur.section) continue;
      const tag = el.tagName;
      const r = el.getBoundingClientRect();
      if (tag === "IMG" && r.width >= 40 && r.height >= 30) {
        cur.imgs.push({ src: (el.getAttribute("src") || "").split("/").pop(), alt: el.getAttribute("alt"), nw: el.naturalWidth, nh: el.naturalHeight,
          box: box(r), cls: [el.className, el.parentElement?.className, el.parentElement?.parentElement?.className].filter(Boolean).join(" ").slice(0, 120),
          chartCls: !!el.closest('[class*="chart"]'), el });
        addCut(cur, el, "img", r);
      } else if (tag === "svg" && r.width >= 60 && r.height >= 40 && !el.parentElement.closest("svg")) {
        addCut(cur, el, "svg", r);
      }
      if (tag === "svg" && r.width >= 120 && r.height >= 80) {
        const q = (s) => el.querySelectorAll(s).length;
        const fig = el.closest("figure");
        let tbl = fig ? fig.querySelector("table") : null;
        if (!tbl) { let s = el.nextElementSibling || el.parentElement?.nextElementSibling; for (let k = 0; s && k < 3 && !tbl; k++, s = s.nextElementSibling) tbl = s.matches("table") ? s : s.querySelector?.("table"); }
        const num = (t) => /\d/.test(t);
        let tinfo = null;
        if (tbl) {
          const rows = [...tbl.rows];
          const head = tbl.tHead ? tbl.tHead.rows.length : 0;
          const body = rows.slice(head);
          tinfo = { rows: body.length, cols: rows[0] ? rows[0].cells.length : 0,
            numeric: body.reduce((a, rw) => a + [...rw.cells].slice(1).filter((c) => num(c.textContent)).length, 0),
            text: tbl.textContent.replace(/\s+/g, " ").trim().slice(0, 3000) };
          tbl.dataset.v2harnessValues = "1";
        }
        cur.svgs.push({ box: box(r), title: el.querySelector("title")?.textContent?.trim() || "", desc: el.querySelector("desc")?.textContent?.trim() || "",
          role: el.getAttribute("role"), ariaHidden: el.getAttribute("aria-hidden"),
          marks: { rect: q("rect"), circle: q("circle"), path: q("path"), line: q("line"), poly: q("polyline,polygon"), text: q("text") },
          text: el.textContent.replace(/\s+/g, " ").trim().slice(0, 2000), table: tinfo,
          attrs: Object.fromEntries([...el.attributes].filter((a) => a.name.startsWith("data-")).map((a) => [a.name, a.value.slice(0, 200)])),
          figAttrs: fig ? Object.fromEntries([...fig.attributes].filter((a) => a.name.startsWith("data-") || a.name === "class").map((a) => [a.name, a.value.slice(0, 200)])) : null });
      } else if (tag === "TABLE") {
        // a table that runs over several PDF pages carries the later pages' anchors on its rows:
        // each page gets its own part of the table (rows from its anchor to the next one)
        const rows = [...el.rows];
        const head = el.tHead ? el.tHead.rows.length : 0;
        // a cell's words without page markers and other [data-nocheck] text
        const ctext = (c) => { let t = c.textContent; for (const e of c.querySelectorAll("[data-nocheck]")) t = t.replace(e.textContent, " "); return t.replace(/\s+/g, " ").trim(); };
        const hdr = (el.tHead && el.tHead.rows[0]) || rows.find((x) => x.cells.length && [...x.cells].every((c) => c.tagName === "TH"));
        const hdrText = hdr ? ctext(hdr) : null;
        // a row's page: an anchor on (or in) the row, else its <tbody data-page>, else the page before
        const parts = [{ page: null, rows: [] }];
        let curPage = null;
        for (const x of rows) {
          const a = (x.id && x.id.match(ANCH)) ? x : x.querySelector('[id^="p"]');
          const m = a && a.id.match(ANCH);
          const tb = x.parentElement && x.parentElement.matches("tbody[data-page]") ? +x.parentElement.getAttribute("data-page") : null;
          const pg = m ? +m[1] : (tb != null ? tb : curPage);
          if (pg !== curPage && parts[parts.length - 1].rows.length) parts.push({ page: pg, rows: [] });
          else if (pg !== curPage) parts[parts.length - 1].page = pg;
          curPage = pg;
          parts[parts.length - 1].rows.push(x);
        }
        parts.forEach((pt, i) => {
          const rb = pt.rows.map((x) => x.getBoundingClientRect());
          const u = rb.length ? { left: Math.min(...rb.map((b) => b.left)), top: Math.min(...rb.map((b) => b.top)), width: Math.max(...rb.map((b) => b.right)) - Math.min(...rb.map((b) => b.left)), height: Math.max(...rb.map((b) => b.bottom)) - Math.min(...rb.map((b) => b.top)) } : r;
          const rec = { box: box(u), rows: pt.rows.length, head: i === 0 ? head : 0, tbodies: el.tBodies.length, part: i, parts: parts.length,
            // the header counts as repeated when the part's first rows hold all its words (a one-row
            // header may come back as two rows: "As at 31st March, 2026" over "Number")
            headRepeated: i > 0 && !!hdrText && (() => {
              const tk = (t) => (t.toLowerCase().match(/[\p{L}\p{N}]+/gu) || []);
              const have = {}; for (const w of tk(pt.rows.slice(0, 4).filter((x) => x !== hdr).map(ctext).join(" "))) have[w] = (have[w] || 0) + 1;
              const need = {}; for (const w of tk(hdrText)) need[w] = (need[w] || 0) + 1;
              return Object.keys(need).length > 0 && Object.entries(need).every(([w, c]) => (have[w] || 0) >= c);
            })(),
            cols: Math.max(0, ...pt.rows.map((x) => x.cells.length)), caption: i === 0 ? (el.caption?.textContent?.trim() || "") : "",
            cells: pt.rows.slice(0, 400).map((x) => [...x.cells].map(ctext)), el };
          if (i === 0 && pt.page == null) cur.tables.push(rec);
          else (later[keyFor(pt.page, sectionOf(el))] ||= []).push(rec);
        });
      } else if (/^H[1-6]$/.test(tag)) {
        cur.headings.push({ level: +tag[1], text: el.textContent.replace(/\s+/g, " ").trim() });
      }
      if (!pageWhite && r.width >= 120 && r.height >= 60 && tag !== "IMG") {
        const c = near(getComputedStyle(el).backgroundColor);
        if (white(c) && !white(effBg(el.parentElement))) cur.whiteBoxes.push({ kind: "element", tag, cls: String(el.className).slice(0, 80), box: box(r) });
      }
    } else {
      if (split.has(cur.page) && sectionOf(node.parentElement) !== cur.section) continue;
      const t = node.textContent;
      if (!t.trim()) continue;
      if (node.parentElement.closest("[data-nocheck]")) continue;   // e.g. a page marker "Page 4" that is also the anchor
      // an SVG text layer drawn transparent (fill-opacity 0) over a picture: in the HTML, not shown as text
      if (node.parentElement.closest("svg")) {
        const fo = getComputedStyle(node.parentElement);
        if (parseFloat(fo.fillOpacity || "1") <= 0.02 || fo.fill === "none" || fo.fill === "transparent") { cur.hidden.push(t.replace(/\s+/g, " ").trim()); continue; }
      }
      const rg = document.createRange(); rg.selectNodeContents(node);
      const rs = [...rg.getClientRects()].filter((x) => x.width > 1 && x.height > 1);
      if (!rs.length) continue;
      const id = tid++;
      // the colour the text is drawn in (an SVG <text> by its fill), for the contrast check
      const pe = node.parentElement, ps = getComputedStyle(pe);
      const col = pe.closest("svg") ? ps.fill : ps.color;
      cur.nodes.push([id, t.replace(/\s+/g, " ").trim().slice(0, 300), col]);
      cur.text.push(t.replace(/\s+/g, " "));
      cur.chunkEls.push(node.parentElement);
      for (const x of rs) cur.rects.push({ id, ...box(x), t: t.trim().slice(0, 40) });
    }
  }
  for (const [key, parts] of Object.entries(later)) {
    const R = regions.get(key) || (!split.size && cur);
    if (R) R.tables.push(...parts);
  }
  // pictures with a white border on a non-white page = a white cut-out box
  const cv = document.createElement("canvas"); cv.width = cv.height = 48; const cx = cv.getContext("2d", { willReadFrequently: true });
  for (const R of regions.values()) {
    for (const im of R.imgs) {
      if (!pageWhite) {
        try {
          cx.clearRect(0, 0, 48, 48); cx.drawImage(im.el, 0, 0, 48, 48);
          const d = cx.getImageData(0, 0, 48, 48).data; let edge = 0, wh = 0;
          for (let y = 0; y < 48; y++) for (let x = 0; x < 48; x++) { if (x > 1 && x < 46 && y > 1 && y < 46) continue; const i = (y * 48 + x) * 4; edge++; if (d[i + 3] > 230 && d[i] > 240 && d[i + 1] > 240 && d[i + 2] > 240) wh++; }
          im.whiteEdge = Math.round((wh / edge) * 100) / 100;
          if (im.whiteEdge >= 0.85 && im.box.w >= 120 && im.box.h >= 60) R.whiteBoxes.push({ kind: "picture", src: im.src, box: im.box });
        } catch (e) { im.whiteEdge = null; }
      }
      delete im.el;
    }
    // a table in a cut's figure, or in a <details>, holds a chart's values: it counts for the chart, not as a page table
    for (const t of R.tables) { t.isValues = t.el.dataset.v2harnessValues === "1" || !!t.el.closest("details"); delete t.el; }
    // text overlapping text (different text nodes)
    const rs = R.rects.slice().sort((a, b) => a.y - b.y); const ov = [];
    for (let i = 0; i < rs.length && ov.length < 50; i++) for (let j = i + 1; j < rs.length && rs[j].y < rs[i].y + rs[i].h; j++) {
      const a = rs[i], b = rs[j]; if (a.id === b.id) continue;
      const w = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x), h = Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y);
      if (w >= 3 && h >= 3 && w * h >= 0.2 * Math.min(a.w * a.h, b.w * b.h)) ov.push([a.t, b.t, a.x, a.y]);
    }
    R.overlaps = ov;
    const xs = R.rects.concat(R.imgs.map((i) => i.box), R.svgs.map((s) => s.box), R.tables.map((t) => t.box));
    const ys = xs.map((b) => b.y).concat(R.anchorY == null ? [] : [R.anchorY]);
    R.top = ys.length ? Math.min(...ys) : 0; R.bottom = Math.max(R.top + 1, ...xs.map((b) => b.y + b.h));
    R.left = xs.length ? Math.max(0, Math.min(...xs.map((b) => b.x))) : 0; R.right = xs.length ? Math.max(...xs.map((b) => b.x + b.w)) : innerWidth;
    R.nRects = R.rects.length;
    R.textRects = R.rects.slice(0, 6000).map((x) => [x.id, x.x, x.y, x.w, x.h]); delete R.rects;
    // which cut's container (figure, values table) each text chunk sits in, -1 = outside every cut
    const keep = R.text.map((t, i) => [t.trim(), R.chunkEls[i]]).filter(([t]) => t);
    R.chunks = keep.map(([t]) => t);
    R.chunkCut = keep.map(([, e]) => { const c = R.cuts.find((c) => c._conts.some((k) => k.contains(e))); return c ? c.i : -1; });
    for (const c of R.cuts) delete c._conts;
    delete R.chunkEls;
    R.hidden = R.hidden.join(" ");
    R.text = R.text.join(" ").replace(/\s+/g, " ").trim();
  }
  return { title: document.title, pageBg, pageWhite, height: document.documentElement.scrollHeight, anchors, regions: [...regions.values()] };
}

async function loadAll(page) {
  await page.evaluate(async () => {
    document.querySelectorAll("img").forEach((i) => { i.loading = "eager"; i.decoding = "sync"; });
    for (let y = 0; y < document.documentElement.scrollHeight; y += 700) { window.scrollTo(0, y); await new Promise((r) => setTimeout(r, 30)); }
    await Promise.all([...document.images].map((i) => i.complete ? null : new Promise((r) => { i.onload = i.onerror = r; setTimeout(r, 5000); })));
    await document.fonts?.ready;
    window.scrollTo(0, 0);
  });
}

const b = await chromium.launch({ executablePath: "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  args: ["--disable-background-networking"] });
const out = { site: siteKind, root, width: 1440, pages: {}, htmlPages: [] };
async function pass(width, want) {
  const ctx = await b.newContext({ viewport: { width, height: 1000 }, deviceScaleFactor: 1 });
  await ctx.addCookies([{ name: "ppdf_session", value: run.token, url: run.api }]);
  if (["localhost", "127.0.0.1", "[::1]"].includes(apiOrigin.hostname)) {
    // A local report can link external fonts and tags. Keep local QA traffic on the local stack.
    await ctx.route("**/*", route => new URL(route.request().url()).origin === apiOrigin.origin
      ? route.continue() : route.abort());
  }
  if (siteKind === "published") {     // the published pages link their own origin, which is read via /sites/<slug>/ here
    for (const h of run.published_hosts || []) await ctx.route(`http://${h}/**`, async (rt) => {
      const u = new URL(rt.request().url()); const r = await ctx.request.get(`${run.api}${root}${u.pathname}${u.search}`);
      await rt.fulfill({ response: r });
    });
  }
  const page = await ctx.newPage();
  const seen = new Set(), captures = new Map();
  // the report's own pages first; the site root repeats the landing page
  const ordered = pages.filter((p) => p.path !== "").concat(pages.filter((p) => p.path === ""));
  for (const p of ordered) {
    if (!shared.length && want && [...want].every(n => seen.has(String(n)))) break;
    await page.goto(`${run.api}${root}/${p.path}`, { waitUntil: "load", timeout: 90000 }).catch(() => {});
    await loadAll(page);
    const info = await page.evaluate(extract, shared);
    // the site's fixed / sticky bars (header, back-to-top) would cover the top of each clipped region
    await page.evaluate(() => {
      const main = document.querySelector("main") || document.body;
      for (const el of document.querySelectorAll("body *")) {
        const cs = getComputedStyle(el), pos = cs.position;
        if ((pos === "fixed" || pos === "sticky") && (!main.contains(el) || el.matches("header, nav, [data-nocheck], .to-top"))) el.style.visibility = "hidden";
        // a sticky block in the content keeps its place in the flow when made static (no layout change);
        // a fixed background (parallax) would repeat on every tile of a full-page capture
        else if (pos === "sticky") el.style.position = "static";
        if (cs.backgroundAttachment.includes("fixed")) el.style.backgroundAttachment = "scroll";
      }
    });
    if (width === 1440) out.htmlPages.push({ path: p.path, title: info.title, pageBg: info.pageBg, pageWhite: info.pageWhite, height: info.height,
      anchors: info.anchors });
    for (const R of info.regions) {
      const sharedPage = shared.includes(R.page);
      const key = sharedPage ? R.page + "/" + R.section : String(R.page);
      if (seen.has(key) || (want && !want.has(R.page))) continue;
      seen.add(key);
      const nn = String(R.page).padStart(2, "0");
      const fragment = sharedPage ? "-part" + (sectionOrder.get(R.section) ?? seen.size) : "";
      const top = Math.max(0, R.top - 12), h = Math.min(Math.max(40, R.bottom - top + 12), 7000);
      const file = `web/w${width}-p${nn}${fragment}.jpg`;
      const x = Math.max(0, R.left - 16), w = Math.max(200, Math.min(width - x, R.right - R.left + 32));
      // (scrolled to the region first: from the page's top, Chrome's full-page capture of a region starting
      // in the first screen may repeat that screen down the shot — the hero under the words below it)
      await page.evaluate((t) => window.scrollTo(0, t), top);
      await page.screenshot({ path: `${dir}/${file}`, type: "jpeg", quality: 80, fullPage: true, clip: { x, y: top, width: w, height: h }, timeout: 120000 })
        .catch((e) => console.log("shot failed", R.page, String(e).slice(0, 100)));
      if (width === 1440) {
        for (const c of R.cuts) {
          if (c.declared || c.box.w < 40 || c.box.h < 30) continue;
          c.shot = `web/cut-p${nn}${fragment}-${c.i}.png`;
          await page.evaluate((t) => window.scrollTo(0, t), c.box.y);
          await page.screenshot({ path: `${dir}/${c.shot}`, fullPage: true, clip: { x: c.box.x, y: c.box.y, width: Math.min(c.box.w, width - c.box.x), height: Math.min(c.box.h, 4000) }, timeout: 60000 })
            .catch(() => { c.shot = null; });
        }
      }
      if (!captures.has(R.page)) captures.set(R.page, []);
      captures.get(R.page).push({...R, html:p.path, shot:file, clip:{x, y:top}, cut:R.bottom - top + 12 > 7000});
    }
  }
  for (const [number, parts] of captures) {
    parts.sort((a, b) => (sectionOrder.get(a.section) ?? 0) - (sectionOrder.get(b.section) ?? 0));
    const canonical = `web/w${width}-p${String(number).padStart(2, "0")}.jpg`;
    const R = await joinSections(page, parts, canonical, dir);
    if (width === 1440) out.pages[number] = R;
    else if (out.pages[number]) out.pages[number].mobile = {shot:R.shot, overlaps:R.overlaps, whiteBoxes:R.whiteBoxes};
  }
  await ctx.close();
}
await pass(1440, null);
await pass(390, mobile);
await b.close();
writeFileSync(`${dir}/dom.json`, JSON.stringify(out));
const got = Object.keys(out.pages).length;
console.log(`${run.pdf_name}: ${out.htmlPages.length} html pages, ${got}/${nPages} PDF pages found on the web, mobile ${[...mobile].filter((n) => out.pages[n]?.mobile).length}/${mobile.size}`);
