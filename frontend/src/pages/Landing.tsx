import { useEffect, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import {
  IconChart, IconCheckCircle, IconDesign, IconDocument, IconGlobe, IconList, IconReports, IconShield, IconSparkle, IconUsers,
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

const FEATURES: [ReactNode, string, string][] = [
  [<IconSparkle size={20} />, "Found by search and AI", "Every word is real text, so Google and AI assistants like ChatGPT can read your page, quote it and link to it."],
  [<IconReports size={20} />, "Looks like your PDF", "Photos, colours, charts and layout stay as you designed them, and the words can be selected and copied."],
  [<IconDocument size={20} />, "Easy to read on phones", "Pages fit small screens, so nobody has to pinch and zoom."],
  [<IconDesign size={20} />, "Your look", "Use your own colours, fonts and logo, or keep the ones in your PDF."],
  [<IconList size={20} />, "Easy to find your way", "The PDF's contents page becomes a menu you can click, and links in the PDF work."],
  [<IconChart size={20} />, "See who reads it", "How many people opened each page, and which search engines and AI assistants visited."],
  [<IconUsers size={20} />, "Work as a team", "Invite colleagues to check a page before it goes live, and go back to any earlier version in one click."],
  [<IconShield size={20} />, "Your PDF stays yours", "Your files stay private to your account, and the original PDF is always one click away."],
];

const FAQS: [string, string][] = [
  ["What kinds of PDF work?", "Almost any: brochures, catalogues, manuals, research papers, class notes, menus, newsletters and reports. Scanned pages work too, from a single page to several hundred."],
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

/** Heading with the brand's pink full stop. */
function H({ as: Tag = "h2", children, className }: { as?: "h1" | "h2"; children: ReactNode; className?: string }) {
  return <Tag className={className}>{children}<span className="dot">.</span></Tag>;
}

function Eyebrow({ children }: { children: ReactNode }) {
  return <p className="lp-eyebrow">{children}</p>;
}

// ---------------------------------------------------------------- hero: a PDF file becomes a page on a phone

function HeroPicture() {
  return (
    <div className="eh" aria-hidden>
      <div className="eh-file">
        <div className="eh-doc"><span className="eh-badge">PDF</span><i className="h" /><i /><i /><i className="s" /><b /><i /><i className="s" /></div>
        <strong>Product guide.pdf</strong>
        <span>48 MB · download to view</span>
      </div>
      <div className="eh-arrow"><svg viewBox="0 0 64 64"><path d="M8 32h44M38 18l14 14-14 14" /></svg><span>PublishPDF</span></div>
      <div className="eh-phone">
        <div className="eh-screen">
          <div className="eh-url"><IconGlobe size={12} /> northwind.com/guide</div>
          <div className="eh-body"><strong>Trail Collection</strong><p>Our lightest tent weighs 1.2 kg and packs down to 40 cm.</p><b /><i /><i className="s" /></div>
        </div>
      </div>
      <p className="eh-msg">Here&apos;s our product guide: <em>northwind.com/guide</em></p>
    </div>
  );
}

// ---------------------------------------------------------------- a page beats an attachment

const PDF_ISSUES = ["Has to be downloaded first", "Pinch and zoom on phones", "Hard for search and AI to read", "A new version means a new file", "No idea who opened it", "Too big for some inboxes"];
const PAGE_WINS = ["Opens at once in any browser", "Re-flows or fits on phones", "Real text search and AI can read", "Same link when you update it", "See who reads it", "The PDF still one click away"];

function PageVsPdf() {
  return (
    <div className="gap" data-reveal>
      <div className="gap-card bad">
        <p className="gap-label">Sharing a PDF file</p>
        <h3>An attachment people have to open</h3>
        <ul className="gap-issues">{PDF_ISSUES.map((t) => <li key={t}><span aria-hidden>×</span>{t}</li>)}</ul>
        <div className="gap-chat">
          <p className="gap-q">Can you send me the product guide?</p>
          <p className="gap-a bad">Product-guide-final-v3.pdf · 48 MB. Download to view.</p>
        </div>
      </div>

      <div className="gap-arrow" aria-hidden>
        <svg viewBox="0 0 64 64"><path d="M8 32h44M38 18l14 14-14 14" /></svg>
        <span>PublishPDF</span>
      </div>

      <div className="gap-card ok">
        <p className="gap-label">Sharing a PublishPDF page</p>
        <h3>A link that just opens</h3>
        <ul className="gap-issues">{PAGE_WINS.map((t) => <li key={t}><span aria-hidden>✓</span>{t}</li>)}</ul>
        <div className="gap-chat">
          <p className="gap-q">Can you send me the product guide?</p>
          <p className="gap-a ok">Here it is: <em>northwind.com/guide</em></p>
        </div>
      </div>
      <p className="gap-note">Illustrative example with a fictional company.</p>
    </div>
  );
}

// ---------------------------------------------------------------- three steps

function ThreeSteps() {
  return (
    <ol className="steps3">
      <li className="step3" data-reveal>
        <div className="step3-pic" aria-hidden><div className="pic-drop"><span className="pdf">PDF</span>Drop your PDF here</div></div>
        <span className="step3-n">1</span>
        <h3>Upload your PDF</h3>
        <p>Drag in any PDF: a brochure, a guide, class notes or a report. Scanned pages work too.</p>
      </li>
      <li className="step3" data-reveal>
        <div className="step3-pic" aria-hidden>
          <div className="pic-looks">
            <div><span className="page"><i /><b /><i /><i /></span>Exact PDF look</div>
            <div><span className="phone on"><i /><b /><i /><i /></span>Web page</div>
          </div>
        </div>
        <span className="step3-n">2</span>
        <h3>Pick how it looks</h3>
        <p>Keep it looking exactly like the PDF, or turn it into a web page that fits any phone.</p>
      </li>
      <li className="step3" data-reveal>
        <div className="step3-pic" aria-hidden><div className="pic-link"><IconGlobe size={14} /> northwind.com/guide <span className="b">Copy link</span></div></div>
        <span className="step3-n">3</span>
        <h3>Share the link</h3>
        <p>Send it, post it or print it. It opens straight away in any browser, with nothing to download.</p>
      </li>
    </ol>
  );
}

// ---------------------------------------------------------------- what people publish

const USES: [ReactNode, string, string][] = [
  [<IconDocument size={20} />, "Brochures and catalogues", "Product ranges, price lists and lookbooks that customers open on their phones instead of downloading."],
  [<IconList size={20} />, "Guides and manuals", "Long manuals and handbooks with a chapter menu, words you can search, and links that work."],
  [<IconReports size={20} />, "Papers, theses and ebooks", "Research papers, theses, class notes and ebooks that anyone can read, search and link to."],
  [<IconUsers size={20} />, "Menus, flyers and programmes", "Menus, event programmes and newsletters behind one link you can print, post or send."],
  [<IconChart size={20} />, "Financial and investor reports", "Results, annual reports and investor decks, with every number checked against the PDF before it goes live."],
  [<IconGlobe size={20} />, "Anything you'd attach", "If you'd email it as a PDF, share it as a page instead, with the PDF still a click away."],
];

// ---------------------------------------------------------------- found on Google and in AI answers

function FoundBy() {
  return (
    <div className="found" data-reveal>
      <div className="found-card">
        <p className="found-label">In search results</p>
        <div className="found-search"><IconSparkle size={14} /> lightest trail tent</div>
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
          <p className="gap-a ok">The Trail tent, at 1.2 kg. Source: <em>northwind.com/guide</em></p>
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
        <div className="reads-big"><strong>1,248</strong><span>people opened it</span></div>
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
            <h1>Turn any PDF into a page you can <span className="em">share</span><span className="dot">.</span></h1>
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
          <div className="features">
            {USES.map(([icon, title, body]) => (
              <div className="feature" key={title} data-reveal>
                <span className="lp-chip">{icon}</span>
                <h3>{title}</h3>
                <p>{body}</p>
              </div>
            ))}
          </div>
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
          <div className="features three">
            {REPORT_CHECKS.map(([icon, title, body]) => (
              <div className="feature" key={title} data-reveal>
                <span className="lp-chip">{icon}</span>
                <h3>{title}</h3>
                <p>{body}</p>
              </div>
            ))}
          </div>
          <p className="lp-promise" data-reveal><IconCheckCircle size={18} /> If a number on the page doesn't match the PDF exactly, the page can't go live.</p>
        </section>

        <section className="lp-section lp-floor" id="features">
          <div className="lp-head" data-reveal><Eyebrow>Features</Eyebrow><H>Everything your page needs</H></div>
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
