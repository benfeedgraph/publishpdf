import { useEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { Link } from "react-router-dom";
import {
  IconCalendar, IconChart, IconCheckCircle, IconDesign, IconDocument, IconGlobe, IconList, IconLock, IconReports, IconShield, IconSparkle, IconUsers,
} from "../components/Icons";
import { PublicBar, PublicFoot } from "../components/PublicChrome";
import "../landing.css";

/* Every claim on this page is something the product does today. Figures in the stats strip
 * are measured results from our own test runs, and are labelled as such. Mock screens (the
 * chat answers, the crawler counts) are marked as examples.
 *
 * Written for anyone, not only for companies: everyday words, pictures of things people know (a
 * file, a phone, a search result, a chat), no file formats or crawler names.
 *
 * The story, top to bottom: give us any PDF, get a page with a link you can share → why a page
 * beats a PDF attachment → three steps → what people publish (reports are one use) → the two
 * looks → found on Google and in AI answers → see who reads it → for reports, every figure is
 * checked → the details. */

// ---------------------------------------------------------------- content

type Feature = { key: string; c: string; icon: ReactNode; title: string; body: string };
const FEATURES: Feature[] = [
  { key: "found", c: "#1F8CFF", icon: <IconSparkle size={18} />, title: "Found by search and AI", body: "Every word is real text, so Google and AI assistants like ChatGPT can read your page, quote it and link to it." },
  { key: "look", c: "#FF2D7E", icon: <IconReports size={18} />, title: "Looks like your PDF", body: "Photos, colours, charts and layout stay as you designed them, and the words can be selected and copied." },
  { key: "phone", c: "#22B07D", icon: <IconDocument size={18} />, title: "Easy to read on phones", body: "Pages fit small screens, so nobody has to pinch and zoom." },
  { key: "brand", c: "#F08A24", icon: <IconDesign size={18} />, title: "Your look", body: "Use your own colours, fonts and logo, or keep the ones in your PDF." },
  { key: "toc", c: "#7C5CFF", icon: <IconList size={18} />, title: "Easy to find your way", body: "The PDF's contents page becomes a menu you can click, and links in the PDF work." },
  { key: "reads", c: "#00A3A3", icon: <IconChart size={18} />, title: "See who reads it", body: "How many people opened each page, and which search engines and AI assistants visited." },
  { key: "team", c: "#1F8CFF", icon: <IconUsers size={18} />, title: "Work as a team", body: "Invite colleagues to check a page before it goes live, and go back to any earlier version in one click." },
  { key: "safe", c: "#22B07D", icon: <IconShield size={18} />, title: "Your PDF stays yours", body: "Your files stay private to your account, and the original PDF is always one click away." },
];

const FAQS: [string, string][] = [
  ["What kinds of PDF work?", "Almost any: brochures, catalogues, manuals, research papers, class notes, menus, newsletters and reports, from a single page to several hundred. The PDF needs real text, like one exported from Word, InDesign or Canva. A few scanned pages are fine, but a fully scanned PDF can't be converted yet."],
  ["How do I share the page?", "Every PDF you publish gets its own link. Send it in a message or an email, post it, or print it on a flyer: it opens in any browser, on phones too, with nothing to download."],
  ["Do I need my own website?", "No. The free trial gives you a link on our preview site. On a paid plan your pages can live on your own web address instead, such as docs.yourcompany.com."],
  ["Exact PDF look or web page: which should I pick?", "Exact PDF look shows every page just as it was printed, and long PDFs get a chapter menu. Web page turns it into a normal web page that fits any phone screen. You pick before anything is built."],
  ["Can I change a page after sharing it?", "Yes. Publish a new version and the link stays the same, so everyone who has it sees the update. Older versions are kept, and you can go back to one in a click."],
  ["Will Google and AI assistants find it?", "They can, if you let them. Your page is real text, so search engines and AI assistants like ChatGPT can read it and link to it. You choose who is allowed in Settings, and Analytics shows who visited. No one can promise a ranking or what an AI will say."],
  ["We publish financial reports. Can a number ever change?", "No. Numbers are copied from your PDF exactly as printed and checked nine different ways. If any number on the page doesn't match the PDF, the page can't go live. Anything unsure is shown to a person next to the PDF."],
  ["Does it use AI?", "A little, to help lay out design-heavy pages for the web. It never writes or changes your words or numbers. Before it runs, you see how many of your monthly pages it can use."],
  ["How long does it take?", "In our tests a 20-page PDF became a finished page in about 5 seconds, and a 404-page annual report in about 3 minutes."],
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

/** A CSS animation delay, for staggered pieces of an illustration. */
const d = (sec: number): CSSProperties => ({ ["--d" as string]: `${sec}s` });

/** Counts up to `to` the first time it scrolls into view. The server, and anyone who prefers
 * less motion, sees the final number. */
function CountUp({ to }: { to: number }) {
  const ref = useRef<HTMLElement>(null);
  const [n, setN] = useState(to);
  useEffect(() => {
    const el = ref.current;
    if (!el || reducedMotion() || !("IntersectionObserver" in window)) return;
    let raf = 0;
    const io = new IntersectionObserver(([e]) => {
      if (!e.isIntersecting) return;
      io.disconnect();
      const t0 = performance.now();
      const step = (t: number) => {
        const p = Math.min(1, (t - t0) / 1400);
        setN(Math.round(to * (1 - Math.pow(1 - p, 3))));
        if (p < 1) raf = requestAnimationFrame(step);
      };
      raf = requestAnimationFrame(step);
    }, { threshold: 0.4 });
    io.observe(el);
    return () => { io.disconnect(); cancelAnimationFrame(raf); };
  }, [to]);
  return <strong ref={ref}>{n.toLocaleString("en-US")}</strong>;
}

/** Heading with the brand's pink full stop. */
function H({ as: Tag = "h2", children, className }: { as?: "h1" | "h2"; children: ReactNode; className?: string }) {
  return <Tag className={className}>{children}<span className="dot">.</span></Tag>;
}

function Eyebrow({ children }: { children: ReactNode }) {
  return <p className="lp-eyebrow">{children}</p>;
}

// ---------------------------------------------------------------- hero: a PDF file becomes a live page on a phone
// A short story told in steps, then repeated: the PDF's pages fly into the phone, the page builds
// and goes live, a friend is sent the link, and people start reading. The server (and anyone who
// prefers less motion) sees the last step, the finished picture.

const HERO_STEPS = [900, 1300, 1400, 900, 1300, 900, 3600];   // ms per step: rest, fly, build, live, typing, sent, readers
const HERO_DONE = HERO_STEPS.length - 1;
const HERO_READS: [ReactNode, string, string][] = [
  [<IconDocument size={13} />, "Opened on a phone", "just now"],
  [<IconGlobe size={13} />, "Found on Google", "2 min ago"],
  [<IconSparkle size={13} />, "Read by ChatGPT", "5 min ago"],
];

function useHeroStep() {
  const ref = useRef<HTMLDivElement>(null);
  const [step, setStep] = useState(HERO_DONE);
  const [on, setOn] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (!el || reducedMotion() || !("IntersectionObserver" in window)) return;
    const io = new IntersectionObserver(([e]) => { setOn(e.isIntersecting); if (e.isIntersecting) setStep(0); }, { threshold: 0.3 });
    io.observe(el);
    return () => io.disconnect();
  }, []);
  useEffect(() => {
    if (!on) return;
    const t = setTimeout(() => setStep((x) => (x + 1) % HERO_STEPS.length), HERO_STEPS[step]);
    return () => clearTimeout(t);
  }, [on, step]);
  return [ref, step] as const;
}

function HeroPicture() {
  const [ref, step] = useHeroStep();
  const flags = [step === 1 && "fly", step < 2 && "nb", step < 3 && "nl", step < 4 && "nt", step < 5 && "nm", step < 6 && "nr"].filter(Boolean).join(" ");
  return (
    <div className={`eh ${flags}`} ref={ref} aria-hidden>
      <div className="eh-file">
        <div className="eh-doc"><span className="eh-badge">PDF</span><i className="h" /><i /><i /><i className="s" /><b /><i /><i className="s" /></div>
        <strong>Product guide.pdf</strong>
        <span>48 MB · download to view</span>
      </div>
      {[0, 1, 2].map((k) => <span key={k} className="eh-sheet" style={d(k * .16)}><i /><i /><b /><i /></span>)}
      <div className="eh-arrow"><svg viewBox="0 0 64 64"><path d="M8 32h44M38 18l14 14-14 14" /></svg><span>PublishPDF</span></div>
      <div className="eh-phone">
        <div className="eh-screen">
          <div className="eh-url"><IconLock size={11} /> northwind.com/guide</div>
          <div className="eh-body">
            <strong style={d(0)}>Trail Collection</strong>
            <p style={d(.12)}>Our lightest tent weighs 1.2 kg and packs down to 40 cm.</p>
            <b style={d(.24)} />
            <i style={d(.36)} /><i className="s" style={d(.44)} />
          </div>
          <div className="eh-skel"><i /><i /><b /><i /></div>
          <span className="eh-shine" />
        </div>
        <span className="eh-live"><span className="dot" /> Live · 1,248 views</span>
        <ul className="eh-reads">
          {HERO_READS.map(([icon, t, when], k) => (
            <li key={t} style={d(k * .55)}><span className="ic">{icon}</span><span><strong>{t}</strong><small>{when}</small></span></li>
          ))}
        </ul>
      </div>
      <p className="eh-msg"><span className="eh-dots"><i /><i /><i /></span><span className="eh-text">Here&apos;s our guide: <em>northwind.com/guide</em></span></p>
    </div>
  );
}

// ---------------------------------------------------------------- a page beats an attachment

const PDF_ISSUES = ["Has to be downloaded first", "Pinch and zoom on phones", "Hard for search and AI to read", "A new version means a new file", "No idea who opened it", "Too big for some inboxes"];
const PAGE_WINS = ["Opens at once in any browser", "Fits any phone screen", "Search and AI can read it", "Same link when you update it", "See who reads it", "The PDF still one click away"];

function PageVsPdf() {
  return (
    <div className="gap" data-reveal>
      <div className="gap-card bad">
        <p className="gap-label">Sharing a PDF file</p>
        <h3>An attachment people have to open</h3>
        <ul className="gap-issues">{PDF_ISSUES.map((t, k) => <li key={t} style={{ ["--k" as string]: k }}><span aria-hidden>×</span>{t}</li>)}</ul>
        <div className="gap-chat">
          <p className="gap-q">Can you send me the product guide?</p>
          <div className="gap-a bad dl">
            <span>Product-guide-final-v3.pdf · 48 MB</span>
            <span className="dl-bar" aria-hidden><i /></span>
            <span className="dl-t"><span className="dl-spin" aria-hidden /> Downloading… 2 min left</span>
          </div>
        </div>
      </div>

      <div className="gap-arrow" aria-hidden>
        <svg viewBox="0 0 64 64"><path d="M8 32h44M38 18l14 14-14 14" /></svg>
        <span>PublishPDF</span>
      </div>

      <div className="gap-card ok">
        <p className="gap-label">Sharing a PublishPDF page</p>
        <h3>A link that just opens</h3>
        <ul className="gap-issues">{PAGE_WINS.map((t, k) => <li key={t} style={{ ["--k" as string]: k }}><span aria-hidden>✓</span>{t}</li>)}</ul>
        <div className="gap-chat">
          <p className="gap-q">Can you send me the product guide?</p>
          <p className="gap-a ok">Here it is: <em>northwind.com/guide</em></p>
          <div className="unfurl" aria-hidden>
            <b />
            <span><strong>Northwind product guide</strong><small>northwind.com</small></span>
            <span className="unfurl-ok">Opened</span>
          </div>
        </div>
      </div>
      <p className="gap-note">Illustrative example with a fictional company.</p>
    </div>
  );
}

// ---------------------------------------------------------------- three steps, each a small looping scene

function ThreeSteps() {
  return (
    <ol className="steps3">
      <li className="step3" data-reveal>
        <div className="step3-pic" aria-hidden>
          <div className="pic-drop"><span className="pdf">PDF</span><span className="tx t1">Drop your PDF here</span><span className="tx t2">Uploaded ✓</span></div>
        </div>
        <span className="step3-n">1</span>
        <h3>Upload your PDF</h3>
        <p>Drag in any PDF with real text: a brochure, a guide, class notes or a report.</p>
      </li>
      <li className="step3" data-reveal>
        <div className="step3-pic" aria-hidden>
          <div className="pic-looks">
            <div><span className="page"><i /><b /><i /><i /></span>Exact PDF look</div>
            <div><span className="phone"><i /><b /><i /><i /></span>Web page</div>
          </div>
        </div>
        <span className="step3-n">2</span>
        <h3>Pick how it looks</h3>
        <p>Keep it looking exactly like the PDF, or turn it into a web page that fits any phone.</p>
      </li>
      <li className="step3" data-reveal>
        <div className="step3-pic" aria-hidden>
          <div className="pic-link"><IconGlobe size={14} /> northwind.com/guide <span className="b"><span className="c1">Copy link</span><span className="c2">Copied ✓</span></span></div>
          <svg className="pic-cursor" viewBox="0 0 24 24"><path d="M5 3l14 8-6 1.5L10 19z" /></svg>
        </div>
        <span className="step3-n">3</span>
        <h3>Share the link</h3>
        <p>Send it, post it or print it. It opens straight away in any browser, with nothing to download.</p>
      </li>
    </ol>
  );
}

// ---------------------------------------------------------------- what people publish: a live showcase
// Tabs on the left, the page on the right, changing every few seconds (paused on hover or click).

type UseCase = { key: string; c: string; icon: ReactNode; title: string; body: string; url: string; chip: string };
const USES: UseCase[] = [
  { key: "brochure", c: "#1F8CFF", icon: <IconDocument size={18} />, title: "Brochures and catalogues", url: "northwind.com/catalogue", chip: "Opened on 312 phones today",
    body: "Product ranges, price lists and lookbooks that customers open on their phones instead of downloading." },
  { key: "guide", c: "#7C5CFF", icon: <IconList size={18} />, title: "Guides and manuals", url: "help.northwind.com/tent-manual", chip: "Found on Google: “how to set up the tent”",
    body: "Long manuals and handbooks with a chapter menu, words you can search, and links that work." },
  { key: "notes", c: "#00A3A3", icon: <IconReports size={18} />, title: "Papers, theses and class notes", url: "riverside.edu/theses/urban-heat", chip: "Quoted in an AI answer",
    body: "Research papers, theses, class notes and ebooks that anyone can read, search and link to." },
  { key: "menu", c: "#F08A24", icon: <IconCalendar size={18} />, title: "Menus, flyers and programmes", url: "caferosa.in/menu", chip: "Scanned from the table's QR code",
    body: "Menus, event programmes and newsletters behind one link you can print, post or send." },
  { key: "report", c: "#FF2D7E", icon: <IconChart size={18} />, title: "Financial and investor reports", url: "investors.northwind.com/annual-report", chip: "Every number matches the PDF",
    body: "Results, annual reports and investor decks, with every number checked against the PDF before it goes live." },
  { key: "any", c: "#22B07D", icon: <IconGlobe size={18} />, title: "Anything you'd attach", url: "priya.design/portfolio", chip: "Shared as one link",
    body: "CVs, portfolios, invitations and forms: if you'd email it as a PDF, share it as a page instead." },
];

function UseCaseMock({ k }: { k: string }) {
  switch (k) {
    case "brochure": return (<>
      <div className="m-hero m-in"><small>New season</small><strong>Trail Collection</strong><span>Light gear for long walks</span></div>
      <div className="m-grid">{[["Trail tent", "₹14,990"], ["Day pack", "₹4,490"], ["Trek poles", "₹2,990"]].map(([n, p], i) => (
        <div key={n} className="m-prod m-in" style={d(.15 + i * .12)}><b /><span>{n}</span><em>{p}</em></div>))}</div>
    </>);
    case "guide": return (
      <div className="m-guide">
        <ul className="m-side">{["Getting started", "Setting up", "Care and cleaning", "Troubleshooting"].map((t, i) => <li key={t} className={i === 1 ? "on" : ""}>{i + 1}. {t}</li>)}</ul>
        <div className="m-main">
          <strong className="m-title m-in">2. Setting up your tent</strong>
          <ol>{["Lay the footprint flat", "Clip the poles together", "Pull each corner tight"].map((t, i) => <li key={t} className="m-in" style={d(.12 + i * .12)}>{t}</li>)}</ol>
          <p className="m-tip m-in" style={d(.5)}>Tip: pitch with the door away from the wind.</p>
        </div>
      </div>);
    case "notes": return (<>
      <small className="m-kick m-in">Thesis · Riverside University · 2026</small>
      <strong className="m-title m-in" style={d(.08)}>Urban heat in coastal cities</strong>
      <span className="m-by m-in" style={d(.16)}>Priya Sharma · Department of Geography</span>
      <span className="m-label">Abstract</span>
      <span className="m-lines m-in" style={d(.24)}><i /><i /><i className="s" /></span>
      <p className="m-quote m-in" style={d(.4)}>Shaded streets were up to 4 °C cooler at midday.</p>
      <span className="m-btn m-in" style={d(.55)}>Cite this page</span>
    </>);
    case "menu": return (
      <div className="m-menu">
        <strong className="m-cafe m-in">Café Rosa</strong>
        <small className="m-kick m-in" style={d(.08)}>Breakfast · served all day</small>
        <ul>{[["Masala omelette", "220"], ["Avocado toast", "260"], ["Banana pancakes", "240"], ["Filter coffee", "90"]].map(([n, p], i) => (
          <li key={n} className="m-in" style={d(.16 + i * .1)}><span>{n}</span><i /><em>₹{p}</em></li>))}</ul>
        <span className="m-btn m-in" style={d(.6)}>Today&apos;s special: mango lassi</span>
      </div>);
    case "report": return (<>
      <small className="m-kick m-in">Annual report 2025–26</small>
      <strong className="m-title m-in" style={d(.08)}>A year of steady growth</strong>
      <div className="m-kpis">{[["Revenue", "₹1,234 Cr"], ["Profit", "₹48.2 Cr"], ["Growth", "12.4%"]].map(([l, v], i) => (
        <div key={l} className="m-kpi m-in" style={d(.16 + i * .12)}><span>{l}</span><strong>{v}</strong><em>✓ matches the PDF</em></div>))}</div>
      <div className="m-bars">{[38, 52, 47, 66, 74, 88].map((h, i) => <b key={i} style={{ height: `${h}%`, ...d(.3 + i * .07) }} />)}</div>
    </>);
    default: return (<>
      <div className="m-pf m-in"><span className="m-avatar" /><span><strong className="m-title">Priya Sharma</strong><small className="m-kick">Product designer · Portfolio</small></span></div>
      <div className="m-grid">{["Travel app", "Café brand", "Library signs"].map((t, i) => (
        <div key={t} className="m-prod m-in" style={d(.15 + i * .12)}><b /><span>{t}</span></div>))}</div>
      <span className="m-btn m-in" style={d(.55)}>Download the PDF</span>
    </>);
  }
}

function UseCases() {
  const [i, setI] = useState(0);
  const [paused, setPaused] = useState(false);
  useEffect(() => {
    if (paused || reducedMotion()) return;
    const t = setTimeout(() => setI((x) => (x + 1) % USES.length), 5000);
    return () => clearTimeout(t);
  }, [i, paused]);
  const u = USES[i];
  return (
    <div className="uc" data-reveal onMouseEnter={() => setPaused(true)} onMouseLeave={() => setPaused(false)}>
      <div className="uc-tabs" role="tablist" aria-label="What people publish">
        {USES.map((s, k) => (
          <button key={s.key} type="button" role="tab" aria-selected={k === i} className={`uc-tab${k === i ? " on" : ""}`}
            style={{ ["--c" as string]: s.c }} onClick={() => { setI(k); setPaused(true); }}>
            <span className="lp-chip">{s.icon}</span>
            <strong>{s.title}</strong>
            <span className="uc-body">{s.body}</span>
            {k === i && !paused && <span className="uc-timer" />}
          </button>
        ))}
      </div>
      <div className="uc-stage" style={{ ["--c" as string]: u.c }} aria-hidden>
        <div className="uc-glow" />
        <div className="uc-win">
          <div className="uc-bar"><span className="uc-dots"><i /><i /><i /></span><span className="uc-url"><IconLock size={11} /><span key={u.url}>{u.url}</span></span></div>
          <div className="uc-page" key={u.key}><UseCaseMock k={u.key} /></div>
        </div>
        <span className="uc-chip" key={`chip-${u.key}`}><IconCheckCircle size={14} /> {u.chip}</span>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- found on Google and in AI answers
// Two looping scenes: a search is typed and the page comes up; a question is asked and the answer cites it.

function FoundBy() {
  return (
    <div className="found" data-reveal>
      <div className="found-card">
        <p className="found-label">In search results</p>
        <div className="found-search"><IconSparkle size={14} /> <span className="q">lightest trail tent</span><span className="caret" /></div>
        <div className="found-result">
          <small>northwind.com › guide</small>
          <strong>Trail Collection · Northwind Outdoor product guide</strong>
          <p>Our lightest tent weighs <mark>1.2 kg</mark> and packs down to 40 cm, small enough for a day pack…</p>
        </div>
        <div className="found-ghost" aria-hidden><i /><i className="s" /></div>
      </div>
      <div className="found-card">
        <p className="found-label">In AI answers</p>
        <div className="found-chat">
          <p className="gap-q">Which Northwind tent is the lightest?</p>
          <div className="found-ans">
            <span className="typing" aria-hidden><i /><i /><i /></span>
            <p className="gap-a ok">The Trail tent, at 1.2 kg. Source: <em>northwind.com/guide</em></p>
          </div>
        </div>
      </div>
      <p className="found-note">Illustrative example with a fictional company. No one can promise a ranking or what an AI will say.</p>
    </div>
  );
}

// ---------------------------------------------------------------- see who reads it, and decide who may

const VISITS: [string, number][] = [["Google", 412], ["ChatGPT", 268], ["Perplexity", 191], ["Claude", 147], ["Bing", 133]];
const POLICIES: [string, string][] = [
  ["Everyone", "Search engines and AI assistants can read your pages."],
  ["Search and AI answers, no AI training", "AI assistants can answer questions from your pages, but not train on them."],
  ["Search engines only", "Google, Bing and the like. No AI assistants."],
];

function Readers() {
  const max = Math.max(...VISITS.map((c) => c[1]));
  return (
    <div className="proof">
      <div className="proof-card" data-reveal>
        <div className="proof-head"><span className="proof-title">Product guide · last 30 days</span><span className="proof-live"><i /> live</span></div>
        <div className="reads-big"><CountUp to={1248} /><span>people opened it</span></div>
        <p className="reads-sub">Visits from search engines and AI assistants</p>
        <ul className="crawl">
          {VISITS.map(([who, v], k) => (
            <li key={who} style={{ ["--w" as string]: `${(v / max) * 100}%`, ["--k" as string]: k }}>
              <span className="crawl-bot">{who}</span><span className="crawl-bar"><i /></span><span className="crawl-n">{v}</span>
            </li>
          ))}
        </ul>
        <p className="proof-note">Example numbers. Your Analytics page shows the real ones, page by page.</p>
      </div>
      <div className="proof-card" data-reveal>
        <div className="proof-head"><span className="proof-title">Who may read your pages?</span></div>
        <div className="policy">
          {POLICIES.map(([t, d], k) => (
            <div key={t} className={`policy-opt${k === 0 ? " on" : ""}`}><span className="policy-radio" aria-hidden /><span><strong>{t}</strong><span>{d}</span></span></div>
          ))}
        </div>
        <p className="proof-note">One switch in Settings, for every page you publish.</p>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- the two looks, side by side

/** Drag to compare a PDF page with its web edition. */
function BeforeAfter() {
  const [pos, setPos] = useState(52);
  return (
    <div className="ba" style={{ ["--pos" as string]: `${pos}%` }}>
      <div className="ba-pane ba-pdf" aria-hidden>
        <div className="mock-page">
          <div className="mp-rule" />
          <div className="mp-head">Northwind Outdoor · Product Guide</div>
          <div className="mp-title">Trail Collection</div>
          <div className="mp-lines"><i /><i /><i /><i className="s" /></div>
          <div className="mp-bars">{[40, 55, 48, 70, 62, 84].map((h, i) => <b key={i} style={{ height: `${h}%` }} />)}</div>
          <div className="mp-lines"><i /><i className="s" /></div>
          <div className="mp-foot">Page 47</div>
        </div>
        <span className="ba-tag">PDF</span>
      </div>
      <div className="ba-pane ba-web" aria-hidden>
        <div className="mock-web">
          <div className="mw-bar"><span className="mw-dot" /><span className="mw-url">northwind.com/guide</span></div>
          <div className="mw-body">
            <div className="mw-side"><i /><i className="on" /><i /><i /></div>
            <div className="mw-main">
              <div className="mp-title">Trail Collection</div>
              <p className="mw-text">Our lightest tent weighs <mark>1.2 kg</mark> and packs down to <mark>40 cm</mark>.</p>
              <div className="mp-bars">{[40, 55, 48, 70, 62, 84].map((h, i) => <b key={i} style={{ height: `${h}%` }} />)}</div>
              <div className="mw-chips"><span>Words you can copy</span><span>One link</span><span>Fits a phone</span></div>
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

// ---------------------------------------------------------------- for reports: every number checked

const REPORT_CHECKS: [ReactNode, string, string][] = [
  [<IconDocument size={20} />, "Every number read twice", "Each figure is read from the PDF's text and again from a picture of the page. Both have to agree."],
  [<IconChart size={20} />, "Totals that add up", "Sums, percentages and the same figure in different tables are checked against each other."],
  [<IconUsers size={20} />, "A person for anything unsure", "If a check isn't sure, you see it next to the PDF before anything goes live."],
];

const MATCHES: [string, string][] = [["Revenue", "1,234.56"], ["Net profit", "48.20"], ["Growth", "12.4%"], ["Dividend per share", "3.50"]];

/** Each figure on the page is compared with the PDF, one after another. */
function MatchCheck() {
  return (
    <div className="match" data-reveal aria-hidden>
      <div className="match-head"><span>In the PDF</span><span /><span>On the page</span><span /></div>
      {MATCHES.map(([label, v], k) => (
        <div key={label} className="match-row" style={{ ["--k" as string]: k }}>
          <span className="match-v"><small>{label}</small>{v}</span>
          <span className="match-line"><i /></span>
          <span className="match-v"><small>{label}</small>{v}</span>
          <span className="match-ok">✓ Match</span>
        </div>
      ))}
    </div>
  );
}

// ---------------------------------------------------------------- features: a bento grid, each card with a small moving picture

function FeatureArt({ k }: { k: string }) {
  switch (k) {
    case "found": return (
      <div className="fa-found">
        <div className="fa-search"><IconSparkle size={12} /> how heavy is the trail tent?</div>
        <div className="fa-result"><small>northwind.com › guide</small><strong>Trail Collection · product guide</strong></div>
        <div className="fa-ai"><span className="fa-ai-tag">AI answer</span> 1.2 kg, from <em>northwind.com/guide</em></div>
      </div>);
    case "look": return (
      <div className="fa-page"><i className="h" /><i /><span className="fa-sel"><i /></span><i className="s" /><b /><span className="fa-copy">Copied</span></div>);
    case "phone": return (
      <div className="fa-phone"><div className="fa-scroll">
        <strong>Trail Collection</strong><i /><i /><i className="s" /><b /><i /><i className="s" /><strong>Care and cleaning</strong><i /><i /><b /><i className="s" />
        <strong>Trail Collection</strong><i /><i /><i className="s" /><b /><i /><i className="s" />
      </div></div>);
    case "brand": return (
      <div className="fa-brand">
        <div className="fa-swatches"><span /><span /><span /><span /></div>
        <div className="fa-card"><span className="fa-bar" /><i /><i className="s" /><span className="fa-btn">Read the guide</span></div>
      </div>);
    case "toc": return (
      <ul className="fa-toc"><span className="fa-hl" />{["Getting started", "Setting up", "Care and cleaning", "Troubleshooting"].map((t, i) => <li key={t}>{i + 1}. {t}</li>)}</ul>);
    case "reads": return (
      <div className="fa-reads"><div><CountUp to={1248} /><small>views this month</small></div>
        <div className="fa-bars">{[30, 46, 38, 60, 52, 74, 90].map((h, i) => <b key={i} style={{ height: `${h}%`, ...d(i * .08) }} />)}</div></div>);
    case "team": return (
      <div className="fa-team">
        <div className="fa-avatars"><span>AK</span><span>RM</span><span>JS</span><span className="add">+</span></div>
        <div className="fa-chips"><span className="ok">✓ Checked by Anika</span><span className="ver"><b>v3 live</b><i>v2</i><i>v1</i></span></div>
      </div>);
    default: return (
      <div className="fa-safe"><span className="fa-ring" /><span className="fa-ring r2" /><span className="fa-shield"><IconLock size={22} /></span><span className="fa-pdf">Original PDF ↓</span></div>);
  }
}

function FeatureBento() {
  return (
    <div className="bento">
      {FEATURES.map((f) => (
        <div className={`bento-card b-${f.key}`} key={f.key} style={{ ["--c" as string]: f.c }} data-reveal>
          <div className="bento-art" aria-hidden><FeatureArt k={f.key} /></div>
          <div className="bento-copy">
            <span className="lp-chip">{f.icon}</span>
            <h3>{f.title}</h3>
            <p>{f.body}</p>
          </div>
        </div>
      ))}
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
            <p className="lp-pill"><span className="pulse" aria-hidden /> PDF in. Link out.</p>
            <h1>Turn any PDF into a page you can <span className="nowrap"><span className="em">share</span><span className="dot">.</span></span></h1>
            <p className="lp-lead">Upload a PDF and get a web page with a link anyone can open: no download, easy to read on a phone, and easy to find on Google and in AI answers. Keep the exact PDF look or turn it into a web page.</p>
            <div className="lp-cta">
              <Link className="button primary lg" to="/login">Start free trial <span aria-hidden>→</span></Link>
              <a className="button secondary lg" href="#how">See how it works</a>
            </div>
            <p className="lp-meta"><span>7 days free</span><span>No card needed</span><span>Live in minutes</span></p>
          </div>
          <div className="lp-hero-art"><HeroPicture /></div>
        </section>

        <section className="lp-section" id="why">
          <div className="lp-head" data-reveal>
            <Eyebrow>Why a page</Eyebrow>
            <H>Stop sending files. Send a link</H>
            <p>A PDF attachment has to be downloaded, zoomed on a phone and sent again every time it changes. A page just opens, anywhere, and keeps the same link when you update it.</p>
          </div>
          <PageVsPdf />
        </section>

        <section className="lp-section lp-floor" id="how">
          <div className="lp-head" data-reveal>
            <Eyebrow>How it works</Eyebrow>
            <H>Three simple steps</H>
            <p>No design or tech skills needed. We turn your PDF into a page and keep it online for you.</p>
          </div>
          <ThreeSteps />
        </section>

        <section className="lp-section" id="use-cases">
          <div className="lp-head" data-reveal>
            <Eyebrow>Use cases</Eyebrow>
            <H>Any PDF you'd rather share as a page</H>
            <p>People publish brochures, guides, class notes, menus and reports. Whatever it is, it gets its own page and its own link.</p>
          </div>
          <UseCases />
        </section>

        <section className="lp-section lp-split lp-floor" id="styles">
          <div data-reveal>
            <Eyebrow>Two looks to choose from</Eyebrow>
            <H>Looks like your PDF. Works like a web page</H>
            <p className="lp-lead small"><strong>Exact PDF look</strong> shows every page just as it was printed. <strong>Web page</strong> turns it into a normal web page that fits any phone screen. Either way, your photos, colours and charts stay as designed. Drag the slider to compare.</p>
          </div>
          <div data-reveal><BeforeAfter /></div>
        </section>

        <section className="lp-section" id="ai-ready">
          <div className="lp-head" data-reveal>
            <Eyebrow>Easy to find</Eyebrow>
            <H>Found on Google and in AI answers</H>
            <p>Search engines and AI assistants struggle to read a PDF. Your page is real text, so they can read it, show it and link back to it.</p>
          </div>
          <FoundBy />
        </section>

        <section className="lp-section lp-floor" id="proof">
          <div className="lp-head" data-reveal>
            <Eyebrow>See who reads it</Eyebrow>
            <H>Know how many people read it</H>
            <p>Analytics shows how many people opened each page, and which search engines and AI assistants visited. You decide who is allowed in.</p>
          </div>
          <Readers />
        </section>

        <section className="lp-stats" data-reveal aria-label="Measured in our tests">
          <div><strong>~5 s</strong><span>for a 20-page PDF to become a page</span></div>
          <div><strong>~3 min</strong><span>for a 404-page annual report</span></div>
          <div><strong>0</strong><span>downloads: readers just open the link</span></div>
          <div><strong>7 days</strong><span>free to try, no card needed</span></div>
          <p className="lp-stats-note">Times measured in our own test runs.</p>
        </section>

        <section className="lp-section" id="accuracy">
          <div className="lp-head" data-reveal>
            <Eyebrow>For financial and investor reports</Eyebrow>
            <H>Every number, checked</H>
            <p>For results, annual reports and investor decks, each figure goes through nine automatic checks before the page goes live.</p>
          </div>
          <div className="acc">
            <div className="acc-list">
              {REPORT_CHECKS.map(([icon, title, body]) => (
                <div className="feature" key={title} data-reveal>
                  <span className="lp-chip">{icon}</span>
                  <div><h3>{title}</h3><p>{body}</p></div>
                </div>
              ))}
            </div>
            <div>
              <MatchCheck />
              <p className="lp-promise" data-reveal><IconCheckCircle size={18} /> If a number on the page doesn't match the PDF exactly, the page can't go live.</p>
            </div>
          </div>
        </section>

        <section className="lp-section lp-floor" id="features">
          <div className="lp-head" data-reveal><Eyebrow>Features</Eyebrow><H>Everything your page needs</H><p>Small things that make a big difference to the people reading it.</p></div>
          <FeatureBento />
        </section>

        <section className="lp-section" id="faq">
          <div className="lp-head" data-reveal><Eyebrow>FAQ</Eyebrow><H>Questions people ask</H></div>
          <div className="faq" data-reveal>
            {FAQS.map(([q, a], k) => (
              <details key={q} open={k === 0}><summary>{q}<span className="faq-x" aria-hidden /></summary><p>{a}</p></details>
            ))}
          </div>
        </section>

        <section className="lp-final" data-reveal>
          <Eyebrow>Start with your next PDF</Eyebrow>
          <H>Turn any PDF into a page you can share</H>
          <p>Upload a PDF and get a link in minutes. 7-day free trial, no card needed.</p>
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
