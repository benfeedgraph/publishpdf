import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import {
  IconChart, IconCheckCircle, IconDesign, IconDocument, IconGlobe, IconList, IconReports, IconShield, IconSparkle, IconUpload, IconUsers,
} from "../components/Icons";
import { PublicBar, PublicFoot } from "../components/PublicChrome";
import "../landing.css";
import { STEP } from "../steps";

/* Every claim on this page is something the product does today. Figures in the stats strip
 * are measured results from our own test runs, and are labelled as such. Mock screens (the
 * chat answers, the crawler counts) are marked as examples.
 *
 * The story, top to bottom: your numbers are hidden in PDFs → AI can't read them well →
 * PublishPDF turns each PDF into a verified page AI can read → what AI gets → you can see AI
 * reading it → it still looks like your report → every figure is checked → the details. */

// ---------------------------------------------------------------- content

// How it works: the upload pop-ups and the steps of the app, named as the app names them (backend/app/steps.py).
const STEPS = [
  {
    key: "extract", title: STEP.verify.title, icon: <IconUpload size={20} />,
    lead: "Upload the PDF. Every figure is read and checked against the page before anything is built.",
    points: ["Text pages and scanned pages both supported", "Nine independent checks on every figure", "Only real disagreements reach a person"],
  },
  {
    key: "design", title: "Choose the look", icon: <IconDesign size={20} />,
    lead: "Before anything is built: a rebuilt web page or the exact PDF look, in your PDF's colours, your website's or your saved brand.",
    points: ["Exact PDF look keeps every page as printed", "Long reports get a chapter sidebar", "Built once, with the time it takes shown up front"],
  },
  {
    key: "review", title: STEP.review.title, icon: <IconCheckCircle size={20} />,
    lead: "See the web page side by side with the PDF. Flagged values show a crop of the PDF next to what was read.",
    points: ["Confirm many values at once in a side-by-side grid", "Every decision logged with name and time", "Colleagues can flag anything for an admin"],
  },
  {
    key: "publish", title: STEP.publish.title, icon: <IconGlobe size={20} />,
    lead: "Approve and it goes live on your own domain: one page per report, with the PDF one click away.",
    points: ["Your domain, with a preview host before going live", "Versions kept; roll back in one click", "Markdown, JSON and CSV downloads alongside"],
  },
];

const CHECKS: [string, string, string][] = [
  ["Source trace", "Finds each value at its recorded place in the PDF.", "A figure whose position doesn't hold that value"],
  ["Second PDF parser", "Re-reads every position with a different PDF engine.", "Text-layer quirks one engine misreads"],
  ["Visual re-read", "Renders the page and reads each figure again from the image.", "Hidden text saying 46.20 over a printed 48.20"],
  ["Arithmetic", "Totals add up; stated % changes match their figures.", "A total that isn't the sum of its rows"],
  ["Cross-table", "The same line and period agree in every table.", "Revenue shown differently in two tables"],
  ["Periods & units", "Each value's period and unit match its table.", "Crore and lakh mixed without a label"],
  ["Web page check", "Every number on the page exists in the data, character for character.", "Any number the page would show that the PDF doesn't"],
  ["Completeness", "Numbers on each PDF page vs numbers captured.", "A table that was only partly picked up"],
  ["Human review", "Low-confidence scans go to a person unless an independent re-read agrees.", "A smudged digit on a scanned page"],
];

const FEATURES: [ReactNode, string, string][] = [
  [<IconSparkle size={20} />, "Readable by AI and search", "Server-built HTML with every figure as text, schema.org data, a sitemap, llms.txt, and Markdown, JSON and CSV copies of each report."],
  [<IconReports size={20} />, "Looks like your PDF", "Photos, colours, charts and columns stay as designed. The words are real text on top, and running headers, page numbers and blank margins are trimmed."],
  [<IconDocument size={20} />, "Readable on phones", "On small screens each section re-flows into a single column: headings, paragraphs, tables, and the charts as crops with their labels."],
  [<IconDesign size={20} />, "On brand", "Match your website, a palette or your PDF; fonts, colours, header and spacing are yours to fine-tune."],
  [<IconList size={20} />, "Contents that work", "The PDF's contents page becomes a menu that jumps to each section; links printed in the PDF become working links."],
  [<IconChart size={20} />, "See who reads it", "Page views by people, and visits by each AI and search crawler, report by report."],
  [<IconUsers size={20} />, "Built for teams", "Admins and reviewers, an audit log of every action, version history with one-click rollback."],
  [<IconShield size={20} />, "Your data stays yours", "Each workspace is isolated, and the PDF always remains the official document linked from every page."],
];

const FAQS: [string, string][] = [
  ["Why can't AI read our PDF reports properly?", "A PDF stores positioned characters, not a document. Tables lose their rows and columns, units and periods get separated from their numbers, headers and page numbers run into the text, and scanned pages carry no text at all. Many crawlers skip large PDFs or read only part of them. A web page with every figure as real text, with its label, period and unit, has none of these problems."],
  ["Which AI crawlers can read our pages?", "You choose in Settings: allow every crawler; allow search and AI answers but block AI training crawlers (GPTBot, ClaudeBot, CCBot, Google-Extended and others); or block AI crawlers and allow regular search only. Analytics then shows which crawlers visited each report."],
  ["Can you guarantee an AI assistant will quote us?", "No one can promise what an AI says. What PublishPDF does is remove the reasons it can't: your figures are published as checked, structured text on your own domain, listed in your sitemap and llms.txt, with the source PDF linked from every page."],
  ["Can a number ever be changed or made up?", "No. Figures flow from the PDF by reference and are shown exactly as printed. If any number on the generated page isn't in the extracted data, character for character, the page can't be published."],
  ["What happens when a check disagrees?", "Only genuine disagreements reach a person. The review screen shows a crop of the PDF next to the value we read; you confirm, correct, or mark it as not a figure, one at a time or many at once."],
  ["Does it use AI?", "The figure pipeline is deterministic. An optional AI double-check can look at flagged figures only; it can confirm a value but never supplies one, and you see the estimated credits before it runs."],
  ["Will the page look like our report?", "Yes. The web edition keeps the report's own layout, photos and charts, with the text as real HTML on top. On phones it re-flows into one readable column."],
  ["How long does processing take?", "In our tests a 20-page FAQ document went from upload to a fully checked page in about 5 seconds, and a 404-page annual report in about 3 minutes."],
];

// ---------------------------------------------------------------- motion helpers

const reducedMotion = () => typeof window !== "undefined" && matchMedia("(prefers-reduced-motion: reduce)").matches;

/** Fade sections in as they scroll into view. Content is visible by default; the effect
 * only switches on once the sections exist (and never for reduced-motion users). Sections
 * also get `.in` when they enter, which starts their own animations. */
function useReveal() {
  useEffect(() => {
    const root = document.querySelector<HTMLElement>(".lp");
    if (!root || !("IntersectionObserver" in window)) return;
    const els = Array.from(root.querySelectorAll<HTMLElement>("[data-reveal]"));
    if (reducedMotion()) { els.forEach((e) => e.classList.add("in")); return; }
    const below = els.filter((e) => e.getBoundingClientRect().top > innerHeight * 0.9);   // what's already on screen stays put
    els.filter((e) => !below.includes(e)).forEach((e) => e.classList.add("in"));
    below.forEach((e) => e.classList.add("pending"));
    const io = new IntersectionObserver((entries) => entries.forEach((e) => {
      if (e.isIntersecting) { e.target.classList.remove("pending"); e.target.classList.add("in"); io.unobserve(e.target); }
    }), { threshold: 0.12 });
    below.forEach((e) => io.observe(e));
    return () => { io.disconnect(); below.forEach((e) => e.classList.remove("pending")); };
  }, []);
}

/** A step counter that runs while the element is on screen. Returns -1 before it starts
 * (and on the server), so the prerendered markup shows the finished state. */
function useTicker(count: number, ms: number) {
  const ref = useRef<HTMLDivElement>(null);
  const [i, setI] = useState(-1);
  useEffect(() => {
    const el = ref.current;
    if (!el || reducedMotion() || !("IntersectionObserver" in window)) return;
    let timer: ReturnType<typeof setInterval> | undefined;
    const io = new IntersectionObserver(([e]) => {
      clearInterval(timer);
      if (!e.isIntersecting) return;
      setI(0);
      timer = setInterval(() => setI((x) => (x + 1) % (count + 2)), ms);   // two beats on the finished state
    }, { threshold: 0.35 });
    io.observe(el);
    return () => { io.disconnect(); clearInterval(timer); };
  }, [count, ms]);
  return [ref, i] as const;
}

/** Heading with the brand's pink full stop. */
function H({ as: Tag = "h2", children, className }: { as?: "h1" | "h2"; children: ReactNode; className?: string }) {
  return <Tag className={className}>{children}<span className="dot">.</span></Tag>;
}

function Eyebrow({ children }: { children: ReactNode }) {
  return <p className="lp-eyebrow">{children}</p>;
}

// ---------------------------------------------------------------- hero: PDFs → PublishPDF → AI

const HERO_IN = [
  { name: "Annual report.pdf", sub: "404 pages" },
  { name: "Q2 results.pdf", sub: "38 pages" },
  { name: "Investor deck.pdf", sub: "scanned" },
];
const HERO_OUT = [
  { name: "ChatGPT", bot: "OAI-SearchBot" },
  { name: "Claude", bot: "Claude-SearchBot" },
  { name: "Perplexity", bot: "PerplexityBot" },
  { name: "Google", bot: "Googlebot" },
  { name: "Bing · Copilot", bot: "bingbot" },
];
const MARK_BARS: { w: number; h: number; tone?: string }[] = [
  { w: .60, h: .072 }, { w: .76, h: .072 }, { w: .90, h: .095, tone: "#1F8CFF" }, { w: 1, h: .072 }, { w: 1, h: .072 },
  { w: 1, h: .155, tone: "#FF2D7E" }, { w: 1, h: .072 }, { w: 1, h: .072 }, { w: 1, h: .095, tone: "#1F8CFF" }, { w: 1, h: .072 },
];

function MarkBars({ x, y, size }: { x: number; y: number; size: number }) {
  let top = y;
  return (
    <g>
      {MARK_BARS.map((b, k) => {
        const h = b.h * size;
        const r = <rect key={k} x={x} y={top} width={b.w * size} height={h} rx={h * .25} fill={b.tone ?? "currentColor"} />;
        top += h + .022 * size;
        return r;
      })}
    </g>
  );
}

function HeroFlow() {
  const inY = [96, 200, 304];
  const outY = [72, 136, 200, 264, 328];
  return (
    <div className="hf" aria-hidden>
      <svg viewBox="0 0 600 400" className="hf-svg">
        <defs>
          <linearGradient id="hf-out" x1="0" x2="1"><stop offset="0" stopColor="#1F8CFF" /><stop offset="1" stopColor="#4FF0FF" /></linearGradient>
          <radialGradient id="hf-hub-glow"><stop offset="0" stopColor="rgba(31,140,255,.45)" /><stop offset="1" stopColor="rgba(31,140,255,0)" /></radialGradient>
        </defs>

        {/* edges in: raw PDF data, stuck and grey */}
        {inY.map((y, k) => (
          <g key={`ei${k}`}>
            <path id={`hf-in-${k}`} className="hf-edge" d={`M168 ${y} C 214 ${y}, 214 200, 256 200`} />
            <path className="hf-edge-flow in" d={`M168 ${y} C 214 ${y}, 214 200, 256 200`} />
          </g>
        ))}
        {/* edges out: verified, structured, readable */}
        {outY.map((y, k) => (
          <g key={`eo${k}`}>
            <path id={`hf-out-${k}`} className="hf-edge" d={`M344 200 C 392 200, 392 ${y}, 440 ${y}`} />
            <path className="hf-edge-flow out" style={{ animationDelay: `${k * -0.3}s` }} d={`M344 200 C 392 200, 392 ${y}, 440 ${y}`} />
          </g>
        ))}

        {/* packets */}
        {inY.map((_, k) => (
          <circle key={`pi${k}`} className="hf-pk in" r="2.6">
            <animateMotion dur="2.2s" begin={`${k * .55}s`} repeatCount="indefinite" keyPoints="0;1" keyTimes="0;1" calcMode="spline" keySplines=".5 0 .5 1"><mpath href={`#hf-in-${k}`} /></animateMotion>
          </circle>
        ))}
        {outY.map((_, k) => (
          <circle key={`po${k}`} className="hf-pk out" r="3">
            <animateMotion dur="1.8s" begin={`${1.1 + k * .32}s`} repeatCount="indefinite" keyPoints="0;1" keyTimes="0;1" calcMode="spline" keySplines=".5 0 .5 1"><mpath href={`#hf-out-${k}`} /></animateMotion>
          </circle>
        ))}

        {/* input nodes */}
        {HERO_IN.map((n, k) => (
          <g key={n.name} className="hf-node in" transform={`translate(8 ${inY[k] - 25})`}>
            <rect width="160" height="50" rx="8" />
            <g transform="translate(12 13)" className="hf-pdf">
              <path d="M0 2a2 2 0 0 1 2-2h9l6 6v16a2 2 0 0 1-2 2H2a2 2 0 0 1-2-2z" />
              <text x="8.5" y="17" textAnchor="middle">PDF</text>
            </g>
            <text className="hf-name" x="40" y="22">{n.name}</text>
            <text className="hf-sub" x="40" y="37"><tspan className="q">{n.sub}</tspan><tspan className="bad"> · locked</tspan></text>
          </g>
        ))}

        {/* hub */}
        <circle cx="300" cy="200" r="90" fill="url(#hf-hub-glow)" className="hf-glow" />
        <circle cx="300" cy="200" r="54" className="hf-ring" />
        <circle cx="300" cy="200" r="54" className="hf-ring r2" />
        <rect x="256" y="156" width="88" height="88" rx="20" className="hf-hub" />
        <MarkBars x={276} y={174} size={48} />
        <text x="300" y="270" textAnchor="middle" className="hf-hub-k">PUBLISHPDF</text>
        <text x="300" y="286" textAnchor="middle" className="hf-hub-s">verify · structure · publish</text>

        {/* output nodes */}
        {HERO_OUT.map((n, k) => (
          <g key={n.name} className="hf-node out" transform={`translate(440 ${outY[k] - 22})`} style={{ ["--d" as string]: `${1.9 + k * .32}s` }}>
            <rect width="152" height="44" rx="8" />
            <circle cx="16" cy="22" r="4" className="hf-dot" />
            <text className="hf-name" x="30" y="19">{n.name}</text>
            <text className="hf-sub ok" x="30" y="33">{n.bot}</text>
          </g>
        ))}
      </svg>
    </div>
  );
}

// ---------------------------------------------------------------- the PDF gap

const SEEN_IN_PDF = [
  "Northwind Industries Annual Report 2025-26 47",
  "Revenue from operations 80,867 74,012 9.3 EBITDA",
  "25,208 22,981 9.7 (12.30) Particulars FY26 FY25",
  "Notes to accounts continued ......... ¶ 47 48",
  "[image] [image] [no text layer on page 112]",
];
const PDF_ISSUES = ["Table rows and columns run together", "Units and periods split from numbers", "Headers and page numbers mixed in", "Scanned pages carry no text at all"];
const SEEN_IN_PAGE: [string, string, string][] = [
  ["Revenue from operations", "₹ 80,867 cr", "FY2026 · p. 47"],
  ["EBITDA", "₹ 25,208 cr", "FY2026 · p. 47"],
  ["Revenue growth", "9.3%", "vs FY2025 · p. 47"],
  ["Net debt", "₹ (12.30) cr", "31 Mar 2026 · p. 52"],
];

function PdfGap() {
  return (
    <div className="gap" data-reveal>
      <div className="gap-card bad">
        <p className="gap-label">What AI reads in a PDF</p>
        <h3>Numbers without meaning</h3>
        <pre className="gap-term">{SEEN_IN_PDF.map((l, k) => <span key={k} style={{ ["--k" as string]: k }}>{l}</span>)}</pre>
        <ul className="gap-issues">{PDF_ISSUES.map((t) => <li key={t}><span aria-hidden>×</span>{t}</li>)}</ul>
        <div className="gap-chat">
          <p className="gap-q">What was Northwind's revenue in FY2026?</p>
          <p className="gap-a bad">I couldn't find a reliable figure. The annual report is a PDF and the revenue table didn't come through clearly.</p>
        </div>
      </div>

      <div className="gap-arrow" aria-hidden>
        <svg viewBox="0 0 64 64"><path d="M8 32h44M38 18l14 14-14 14" /></svg>
        <span>PublishPDF</span>
      </div>

      <div className="gap-card ok">
        <p className="gap-label">What AI reads on your PublishPDF page</p>
        <h3>Every figure, labelled and checked</h3>
        <div className="gap-rows">
          {SEEN_IN_PAGE.map(([k, v, m], i) => (
            <div key={k} className="gap-row" style={{ ["--k" as string]: i }}>
              <span className="gap-k">{k}</span><span className="gap-v">{v}</span><span className="gap-m">{m}</span>
              <span className="gap-ok"><IconCheckCircle size={14} /> verified</span>
            </div>
          ))}
        </div>
        <div className="gap-chips"><span>schema.org data</span><span>Markdown</span><span>figures.json</span><span>llms.txt</span></div>
        <div className="gap-chat">
          <p className="gap-q">What was Northwind's revenue in FY2026?</p>
          <p className="gap-a ok">₹80,867 crore, up 9.3% on FY2025, from Northwind's FY2026 annual report <em>(ir.northwind.com/fy2026, page 47)</em>.</p>
        </div>
      </div>
      <p className="gap-note">Illustrative example with a fictional company.</p>
    </div>
  );
}

// ---------------------------------------------------------------- workflow: PDF → AI-ready

const PIPE: { icon: ReactNode; t: string; s: string }[] = [
  { icon: <IconUpload size={18} />, t: "Upload", s: "Results, annual report or investor deck. Company, period, currency and unit are detected." },
  { icon: <IconDocument size={18} />, t: "Extract", s: "Text layer or OCR for scanned pages; tables kept as cells with their headers." },
  { icon: <IconShield size={18} />, t: "Verify", s: "Nine independent checks on every figure. Doubts go to a person, side by side with the PDF." },
  { icon: <IconDesign size={18} />, t: "Design", s: "Your colours, fonts and logo, taken from your website, a palette or the PDF." },
  { icon: <IconGlobe size={18} />, t: "Publish", s: "A page per report on your own domain, with the PDF linked and every version kept." },
  { icon: <IconSparkle size={18} />, t: "AI reads it", s: "Real HTML, structured data, sitemap and llms.txt, open to the crawlers you allow." },
];

function Pipeline() {
  const [ref, i] = useTicker(PIPE.length, 1300);
  const at = i < 0 ? PIPE.length : Math.min(i, PIPE.length);   // -1 → everything lit
  return (
    <div className="pipe" ref={ref} data-reveal style={{ ["--p" as string]: Math.min(at, PIPE.length - 1) / (PIPE.length - 1) }}>
      <div className="pipe-track" aria-hidden><span className="pipe-fill" /><span className="pipe-pk" /></div>
      <ol className="pipe-steps">
        {PIPE.map((s, k) => (
          <li key={s.t} className={`pipe-step${k <= at ? " on" : ""}${k === at ? " cur" : ""}${k === PIPE.length - 1 ? " last" : ""}`}>
            <span className="pipe-node">{s.icon}<span className="pipe-n">{String(k + 1).padStart(2, "0")}</span></span>
            <strong>{s.t}</strong>
            <span className="pipe-s">{s.s}</span>
          </li>
        ))}
      </ol>
    </div>
  );
}

// ---------------------------------------------------------------- what AI gets

const OUTPUTS: [string, string][] = [
  ["Web page", "Server-built HTML, every figure as text"],
  ["schema.org data", "JSON-LD for search and answer engines"],
  ["Markdown copy", "The whole report as clean text"],
  ["figures.json · CSV", "Each value with label, period, unit, page"],
  ["llms.txt", "A map of your reports written for AI"],
  ["sitemap.xml", "Every report listed for crawlers"],
  ["robots.txt", "Your choice of which AI crawlers may read"],
  ["Link to the PDF", "The official document, from every page"],
];

function AiOutputs() {
  const n = OUTPUTS.length;
  const rowH = 52;
  const h = n * rowH;
  return (
    <div className="fan" data-reveal>
      <div className="fan-core">
        <span className="fan-core-icon"><IconReports size={22} /></span>
        <strong>One verified report</strong>
        <span>Every figure traced to its page in the PDF</span>
        <ul>
          <li><IconCheckCircle size={14} /> 9 checks passed</li>
          <li><IconCheckCircle size={14} /> approved by your team</li>
        </ul>
      </div>
      <svg className="fan-svg" viewBox={`0 0 220 ${h}`} preserveAspectRatio="none" aria-hidden>
        {OUTPUTS.map((_, k) => {
          const y = k * rowH + rowH / 2;
          const d = `M0 ${h / 2} C 110 ${h / 2}, 110 ${y}, 220 ${y}`;
          return (
            <g key={k} style={{ ["--k" as string]: k }}>
              <path className="fan-edge" d={d} pathLength={1} />
              <path className="fan-flow" d={d} pathLength={1} />
            </g>
          );
        })}
      </svg>
      <ul className="fan-out" style={{ ["--row" as string]: `${rowH}px` }}>
        {OUTPUTS.map(([t, s], k) => (
          <li key={t} style={{ ["--k" as string]: k }}><span className="fan-dot" aria-hidden /><strong>{t}</strong><span>{s}</span></li>
        ))}
      </ul>
    </div>
  );
}

// ---------------------------------------------------------------- proof: AI reading you, and your rules

const CRAWLS: [string, string, number][] = [
  ["Googlebot", "Google search", 412],
  ["OAI-SearchBot", "ChatGPT search", 268],
  ["PerplexityBot", "Perplexity", 191],
  ["Claude-SearchBot", "Claude", 147],
  ["bingbot", "Bing · Copilot", 133],
  ["GPTBot", "OpenAI training", 96],
];
const POLICIES: [string, string][] = [
  ["Allow all crawlers", "Search engines and AI assistants can read and learn from your reports."],
  ["Search and AI answers only", "Blocks AI training crawlers but allows assistants answering questions."],
  ["Block AI crawlers", "Regular search engines only."],
];

function Proof() {
  const max = Math.max(...CRAWLS.map((c) => c[2]));
  return (
    <div className="proof">
      <div className="proof-card" data-reveal>
        <div className="proof-head"><span className="lp-mono">Analytics · FY2026 annual report</span><span className="proof-live"><i /> crawler visits, 30 days</span></div>
        <ul className="crawl">
          {CRAWLS.map(([bot, who, v], k) => (
            <li key={bot} style={{ ["--w" as string]: `${(v / max) * 100}%`, ["--k" as string]: k }}>
              <span className="crawl-bot">{bot}</span><span className="crawl-who">{who}</span>
              <span className="crawl-bar"><i /></span><span className="crawl-n">{v}</span>
            </li>
          ))}
        </ul>
        <p className="proof-note">Example numbers. Your Analytics page shows real visits, report by report.</p>
      </div>
      <div className="proof-card" data-reveal>
        <div className="proof-head"><span className="lp-mono">Settings · AI and search crawlers</span></div>
        <div className="policy">
          {POLICIES.map(([t, d], k) => (
            <div key={t} className={`policy-opt${k === 0 ? " on" : ""}`}><span className="policy-radio" aria-hidden /><span><strong>{t}</strong><span>{d}</span></span></div>
          ))}
        </div>
        <p className="proof-note">One setting writes the robots.txt for every report you publish.</p>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- kept from the previous page, restyled

/** Drag to compare a PDF page with its web edition. */
function BeforeAfter() {
  const [pos, setPos] = useState(52);
  return (
    <div className="ba" style={{ ["--pos" as string]: `${pos}%` }}>
      <div className="ba-pane ba-pdf" aria-hidden>
        <div className="mock-page">
          <div className="mp-rule" />
          <div className="mp-head">Northwind Industries · Annual Report</div>
          <div className="mp-title">Financial Highlights</div>
          <div className="mp-lines"><i /><i /><i /><i className="s" /></div>
          <div className="mp-bars">{[40, 55, 48, 70, 62, 84].map((h, i) => <b key={i} style={{ height: `${h}%` }} />)}</div>
          <div className="mp-lines"><i /><i className="s" /></div>
          <div className="mp-foot">Page 47</div>
        </div>
        <span className="ba-tag">PDF</span>
      </div>
      <div className="ba-pane ba-web" aria-hidden>
        <div className="mock-web">
          <div className="mw-bar"><span className="mw-dot" /><span className="mw-url">ir.northwind.com/fy2026/report</span></div>
          <div className="mw-body">
            <div className="mw-side"><i /><i className="on" /><i /><i /></div>
            <div className="mw-main">
              <div className="mp-title">Financial Highlights</div>
              <p className="mw-text">Revenue rose to <mark>₹ 80,867 cr</mark> while EBITDA reached <mark>₹ 25,208 cr</mark>.</p>
              <div className="mp-bars">{[40, 55, 48, 70, 62, 84].map((h, i) => <b key={i} style={{ height: `${h}%` }} />)}</div>
              <div className="mw-chips"><span>Selectable text</span><span>AI-readable</span><span>Phone-friendly</span></div>
            </div>
          </div>
        </div>
        <span className="ba-tag web">Web page</span>
      </div>
      <div className="ba-handle" aria-hidden><span>⟷</span></div>
      <input className="ba-range" type="range" min={6} max={94} value={pos} onChange={(e) => setPos(Number(e.target.value))}
        aria-label="Compare the PDF with the web page" />
    </div>
  );
}

function HowItWorks() {
  const [i, setI] = useState(0);
  const [paused, setPaused] = useState(false);
  useEffect(() => {
    if (paused || reducedMotion()) return;
    const t = setTimeout(() => setI((x) => (x + 1) % STEPS.length), 5200);
    return () => clearTimeout(t);
  }, [i, paused]);
  const s = STEPS[i];
  return (
    <div className="hiw" onMouseEnter={() => setPaused(true)} onMouseLeave={() => setPaused(false)}>
      <div className="hiw-tabs" role="tablist" aria-label="The four steps in the app">
        {STEPS.map((st, k) => (
          <button key={st.key} role="tab" aria-selected={k === i} className={`hiw-tab ${k === i ? "on" : ""} ${k < i ? "done" : ""}`} onClick={() => { setI(k); setPaused(true); }}>
            <span className="hiw-n">{String(k + 1).padStart(2, "0")}</span>
            <span className="hiw-t">{st.title}</span>
            {k === i && !paused && <span className="hiw-timer" />}
          </button>
        ))}
      </div>
      <div className="hiw-panel" role="tabpanel" key={s.key}>
        <div className="hiw-copy">
          <span className="lp-chip">{s.icon}</span>
          <h3>{s.title}</h3>
          <p>{s.lead}</p>
          <ul>{s.points.map((p) => <li key={p}><IconCheckCircle size={16} />{p}</li>)}</ul>
        </div>
        <div className={`hiw-art art-${s.key}`} aria-hidden>
          {s.key === "extract" && (<div className="art-scan"><div className="scan-page"><i /><i /><i /><i /><i /></div><div className="scan-beam" /><div className="scan-list">{["48.20", "1,234.56", "(12.30)", "12.4%"].map((v) => <span key={v}><IconCheckCircle size={14} /> {v}</span>)}</div></div>)}
          {s.key === "design" && (<div className="art-design">{["#1F8CFF", "#4FF0FF", "#FF2D7E", "#ECEEEF"].map((c) => <span key={c} style={{ background: c }} />)}<div className="art-card"><b /><i /><i /><em /></div></div>)}
          {s.key === "review" && (<div className="art-review">{[0, 1, 2, 3].map((k) => <div key={k} className={`rv ${k === 2 ? "flag" : ""}`}><i /><span>{k === 2 ? "check" : "confirmed"}</span></div>)}</div>)}
          {s.key === "publish" && (<div className="art-publish"><div className="pub-url"><IconGlobe size={14} /> ir.yourcompany.com</div><div className="pub-live"><span className="dot" /> Live</div><div className="pub-ver"><span>v3 · live</span><span>v2</span><span>v1</span></div></div>)}
        </div>
      </div>
    </div>
  );
}

function Checks() {
  const [open, setOpen] = useState(2);
  return (
    <div className="checks">
      {CHECKS.map(([name, what, catches], k) => (
        <button key={name} type="button" className={`check-card ${open === k ? "on" : ""}`} onClick={() => setOpen(k)} onMouseEnter={() => setOpen(k)} aria-expanded={open === k}>
          <span className="check-n">{String(k + 1).padStart(2, "0")}</span>
          <strong>{name}</strong>
          <span className="check-what">{what}</span>
          <span className="check-catch"><em>Catches</em> {catches}</span>
        </button>
      ))}
    </div>
  );
}

/** The same arithmetic as the platform's estimate, at its default rates. */
function CreditEstimator() {
  const [items, setItems] = useState(144);
  const batches = Math.ceil(items / 12);
  const tin = items * (258 + 8) + batches * 160;
  const tout = items * 18;
  const usd = tin * 0.30 / 1e6 + tout * 2.50 / 1e6;
  const credits = usd > 0 ? Math.ceil(usd / 0.01 - 1e-9) : 0;
  return (
    <div className="est">
      <label className="est-label" htmlFor="est-range">Flagged figures to double-check: <strong>{items}</strong></label>
      <input id="est-range" type="range" min={0} max={1000} step={4} value={items} onChange={(e) => setItems(Number(e.target.value))} />
      <div className="est-out">
        <div><span>{(tin + tout).toLocaleString("en-US")}</span><em>tokens</em></div>
        <div><span>${usd.toFixed(3)}</span><em>AI cost</em></div>
        <div className="hl"><span>{credits}</span><em>credits</em></div>
      </div>
      <p className="est-note">At the platform's default rates (1 credit = $0.01). Your admin sets the actual prices; every report shows its own estimate before anything runs.</p>
    </div>
  );
}

// ---------------------------------------------------------------- page

export default function Landing() {
  // The landing page never waits for the server: it's prerendered HTML, shown at once, to
  // everyone. A signed-in visitor gets "Open dashboard" in the top bar.
  useReveal();

  return (
    <div className="lp">
      <PublicBar onHome />

      <main>
        <section className="lp-hero">
          <div className="lp-hero-copy">
            <p className="lp-pill"><span className="pulse" aria-hidden /> Your numbers are hidden in PDFs</p>
            <h1>Make AI know <span className="em">your data</span><span className="dot">.</span></h1>
            <p className="lp-lead">Results, annual reports and investor decks hold your company's most important figures, in a format AI assistants and search engines read badly or not at all. PublishPDF turns each PDF into a verified web page on your own domain that AI can read, quote and link back to.</p>
            <div className="lp-cta">
              <Link className="button primary lg" to="/login">Start free trial <span aria-hidden>→</span></Link>
              <a className="button secondary lg" href="#how">See how it works</a>
            </div>
            <p className="lp-meta"><span>Every figure checked against the PDF</span><span>Your domain</span><span>Live in minutes</span></p>
          </div>
          <div className="lp-hero-art"><HeroFlow /></div>
        </section>

        <section className="lp-section" id="why">
          <div className="lp-head" data-reveal>
            <Eyebrow>The PDF gap</Eyebrow>
            <H>AI answers questions about your company. Without your numbers</H>
            <p>People now ask AI assistants for revenue, margins and guidance. When the answer lives in a PDF, AI guesses, quotes a third party, or says it can't find it.</p>
          </div>
          <PdfGap />
        </section>

        <section className="lp-section lp-floor" id="how">
          <div className="lp-head" data-reveal>
            <Eyebrow>How it works</Eyebrow>
            <H>From PDF to AI-ready, in one flow</H>
            <p>Upload once. PublishPDF reads, checks, designs and publishes, then keeps the page open to the crawlers you choose.</p>
          </div>
          <Pipeline />
        </section>

        <section className="lp-section" id="ai-ready">
          <div className="lp-head" data-reveal>
            <Eyebrow>What AI gets</Eyebrow>
            <H>One report in. Everything AI needs out</H>
            <p>Each published report comes with the formats crawlers and answer engines read best, all built from the same checked figures.</p>
          </div>
          <AiOutputs />
        </section>

        <section className="lp-section lp-floor" id="proof">
          <div className="lp-head" data-reveal>
            <Eyebrow>See it working</Eyebrow>
            <H>Watch AI read your reports. Decide who can</H>
            <p>Analytics counts every visit by AI and search crawlers, report by report. One setting chooses which crawlers are allowed in.</p>
          </div>
          <Proof />
        </section>

        <section className="lp-section lp-split">
          <div data-reveal>
            <Eyebrow>Still your report</Eyebrow>
            <H>Looks like your PDF. Reads like a web page</H>
            <p className="lp-lead small">Photos, colours, charts and columns stay as designed, with the words as real text on top. On phones each section re-flows into one readable column. Drag to compare.</p>
          </div>
          <div data-reveal><BeforeAfter /></div>
        </section>

        <section className="lp-stats" data-reveal aria-label="Measured in our tests">
          <div><strong>~5 s</strong><span>20-page report, upload to fully checked page</span></div>
          <div><strong>~3 min</strong><span>404-page annual report, end to end</span></div>
          <div><strong>40 / 40</strong><span>deliberately corrupted figures caught</span></div>
          <div><strong>0</strong><span>numbers re-typed: every figure shown as printed</span></div>
          <p className="lp-stats-note">Measured in our own test runs.</p>
        </section>

        <section className="lp-section" id="accuracy">
          <div className="lp-head" data-reveal>
            <Eyebrow>Zero-tolerance figures</Eyebrow>
            <H>AI repeats what it reads. So every number is checked</H>
            <p>A figure is published only when nothing blocks it: nine independent checks, and a person for anything they disagree on. Hover a check to see what it catches.</p>
          </div>
          <div data-reveal><Checks /></div>
        </section>

        <section className="lp-section lp-floor" id="steps">
          <div className="lp-head" data-reveal><Eyebrow>Inside the app</Eyebrow><H>Four steps, and you approve every one</H></div>
          <div data-reveal><HowItWorks /></div>
        </section>

        <section className="lp-section" id="features">
          <div className="lp-head" data-reveal><Eyebrow>Features</Eyebrow><H>Everything a report page needs</H></div>
          <div className="features">
            {FEATURES.map(([icon, title, body]) => (
              <div className="feature" key={title} data-reveal>
                <span className="lp-chip">{icon}</span>
                <h3>{title}</h3>
                <p>{body}</p>
              </div>
            ))}
          </div>
        </section>

        <section className="lp-section lp-split lp-floor" id="ai">
          <div data-reveal>
            <Eyebrow>Optional AI double-check</Eyebrow>
            <H>Clear flagged figures faster, and know the cost first</H>
            <p className="lp-lead small">The AI looks at a crop of the PDF for each flagged figure. It can only confirm the value we read, never type one. Try the estimate:</p>
          </div>
          <div data-reveal><CreditEstimator /></div>
        </section>

        <section className="lp-section" id="faq">
          <div className="lp-head" data-reveal><Eyebrow>FAQ</Eyebrow><H>Questions teams ask</H></div>
          <div className="faq" data-reveal>
            {FAQS.map(([q, a], k) => (
              <details key={q} open={k === 0}><summary>{q}<span className="faq-x" aria-hidden /></summary><p>{a}</p></details>
            ))}
          </div>
        </section>

        <section className="lp-final" data-reveal>
          <Eyebrow>Start with your next report</Eyebrow>
          <H>Make AI know your data</H>
          <p>Upload a PDF and see it as a verified, AI-readable page. 7-day free trial, no card needed.</p>
          <div className="lp-cta center-cta">
            <Link className="button primary lg" to="/login">Start free trial <span aria-hidden>→</span></Link>
            <Link className="button secondary lg" to="/pricing">See pricing</Link>
          </div>
        </section>
      </main>

      <PublicFoot />
    </div>
  );
}
