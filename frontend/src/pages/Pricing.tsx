import { useEffect, useRef, useState, type CSSProperties, type PointerEvent } from "react";
import { Link } from "react-router-dom";
import { IconCheckCircle, IconShield } from "../components/Icons";
import { PublicBar, PublicFoot } from "../components/PublicChrome";
import "../landing.css";
import { pagesFor } from "../allowance";
import { PlanLimits } from "../components/PlanLimits";
import { reducedMotion, Tween, useReveal } from "../motion";
import { type Billing, inrPrice, PAGE_COSTS, periodPrice, planFor, PUBLIC_PLANS, TOP_UPS, TRIAL, usdPrice, YEAR_BILLED_MONTHS } from "../pricing";

/* The public pricing page (/pricing), prerendered like the landing page. Prices come from
 * ../pricing.ts; the server charges what its settings say, which match them. */

const FAQS: [string, string][] = [
  ["How are pages counted?", "Each plan comes with a number of pages a month. A typical page counts as one; a light, picture-led page counts for less and a page of dense tables for more. Every upload shows the most it can use before anything runs, and the figure checks never count."],
  ["Can I share the page with anyone?", "Yes. Every published PDF gets its own link that opens in any browser, on phones too, with nothing to download. On a paid plan it lives on your own domain; the trial publishes to a preview site."],
  ["What happens when the free trial ends?", `After ${TRIAL.days} days, or when you need more than the trial allows, PublishPDF asks you to choose a plan. Pages you published stay online; new uploads need a plan.`],
  ["Why are some pages blurred on the trial?", `The trial converts the first ${TRIAL.pages} pages of each PDF. Later pages are shown blurred on the web page and in the PDF, so you can see how the whole PDF would look. Any paid plan converts every page.`],
  ["Do unused pages carry over?", "A plan's monthly pages start again each month. Pages you add with a top-up don't expire and are used after the month's pages run out."],
  ["Do published pages stay online?", "Yes. Pages you published stay online, also after a trial ends, and the link stays the same when you publish a new version."],
  ["Is anything added at checkout?", "No. Prices are in US dollars, and customers in India pay the rupee price shown under each plan. The price shown is the price you pay: no tax or fee is added at checkout."],
  ["How does yearly billing work?", `A yearly plan is billed once a year at the price of ${YEAR_BILLED_MONTHS} months, so two months are free. You get the same pages each month as on the monthly plan.`],
  ["Can I cancel?", "Yes. Nothing renews without your say. Cancel any time and the plan runs until the end of the month or year you paid for."],
];

/** The billing switch: a pill that slides to the period chosen. Before the page runs in a browser
 * (and with reduced motion) the chosen button is simply filled. */
function BillingSwitch({ billing, onChange }: { billing: Billing; onChange: (b: Billing) => void }) {
  const ref = useRef<HTMLDivElement>(null);
  const [thumb, setThumb] = useState<CSSProperties | null>(null);
  useEffect(() => {
    const place = () => {
      const on = ref.current?.querySelector<HTMLElement>("button.on");
      if (on) setThumb({ width: on.offsetWidth, transform: `translateX(${on.offsetLeft - 4}px)` });
    };
    place();
    addEventListener("resize", place);
    return () => removeEventListener("resize", place);
  }, [billing]);
  return (
    <div ref={ref} className={`pr-billing${thumb ? " has-thumb" : ""}`} role="group" aria-label="Billing period">
      {thumb && <span className="pr-thumb" style={thumb} aria-hidden />}
      {(["monthly", "yearly"] as const).map((b) => (
        <button key={b} type="button" aria-pressed={billing === b} className={billing === b ? "on" : undefined} onClick={() => onChange(b)}>
          {b === "monthly" ? "Monthly" : "Yearly"}
          {b === "yearly" && <span className="pr-save">2 months free</span>}
        </button>
      ))}
    </div>
  );
}

/** "Which plan fits?": projects a month times pages each, and the plan whose pages cover them. */
function PlanFinder({ projects, pages, onProjects, onPages }: {
  projects: number; pages: number; onProjects: (n: number) => void; onPages: (n: number) => void;
}) {
  const need = projects * pages;
  const fit = planFor(need);
  const name = PUBLIC_PLANS.find((p) => p.key === fit.key)!.name;
  const share = fit.limit ? Math.max(4, Math.round((need / fit.limit) * 100)) : 100;
  return (
    <section className="pr-finder" aria-labelledby="pr-finder-h">
      <h2 id="pr-finder-h" className="pr-finder-h">Which plan fits?</h2>
      <label className="pr-slider">
        <span>Projects a month <output>{projects}</output></span>
        <input type="range" min={1} max={100} step={1} value={projects} onChange={(e) => onProjects(Number(e.target.value))}
          style={{ ["--p" as string]: `${((projects - 1) / 99) * 100}%` }} />
      </label>
      <label className="pr-slider">
        <span>Pages per project <output>{pages}</output></span>
        <input type="range" min={5} max={300} step={5} value={pages} onChange={(e) => onPages(Number(e.target.value))}
          style={{ ["--p" as string]: `${((pages - 5) / 295) * 100}%` }} />
      </label>
      <div className="pr-fit" aria-live="polite">
        <p><strong><Tween value={need} format={(n) => n.toLocaleString("en-US")} ms={400} /></strong> pages a month</p>
        <p className="pr-fit-plan">
          <span key={fit.key}>{name} fits</span>
          {fit.limit ? <small>{Math.round((need / fit.limit) * 100)}% of its {fit.limit.toLocaleString("en-US")} pages</small> : <small>An allowance set for you</small>}
        </p>
        <span className="pr-meter" aria-hidden><i style={{ width: `${Math.min(100, share)}%` }} /></span>
      </div>
    </section>
  );
}

/** Lights the card where the pointer is: a soft spotlight that follows it. */
const follow = (e: PointerEvent<HTMLElement>) => {
  if (reducedMotion()) return;
  const r = e.currentTarget.getBoundingClientRect();
  e.currentTarget.style.setProperty("--mx", `${e.clientX - r.left}px`);
  e.currentTarget.style.setProperty("--my", `${e.clientY - r.top}px`);
};

export default function Pricing() {
  useReveal();
  const [billing, setBilling] = useState<Billing>("monthly");
  const [projects, setProjects] = useState(10);
  const [pages, setPages] = useState(30);
  const fits = planFor(projects * pages).key;
  const per = billing === "yearly" ? "year" : "month";
  return (
    <div className="lp pr">
      <PublicBar />
      <main>
        <section className="lp-section pr-hero">
          <div className="lp-head">
            <p className="lp-kicker">Pricing</p>
            <h1>Simple plans, priced by the pages you publish<span className="dot">.</span></h1>
            <p>Start with a {TRIAL.days}-day free trial on your own PDFs. Every plan turns your PDFs into pages with a link you can share; pick the one with the pages you need each month.</p>
          </div>
        </section>

        <PlanFinder projects={projects} pages={pages} onProjects={setProjects} onPages={setPages} />
        <BillingSwitch billing={billing} onChange={setBilling} />

        <section className="pr-plans" aria-label="Plans">
          {PUBLIC_PLANS.map((p, i) => (
            <div key={p.key} className={`pr-plan${p.popular ? " popular" : ""}${fits === p.key ? " fits" : ""}`}
              style={{ ["--i" as string]: i }} onPointerMove={follow}>
              {p.popular && <span className="pr-badge">Most popular</span>}
              {fits === p.key && <span className="pr-fits-tag">Fits you</span>}
              <h2>{p.name}</h2>
              <p className="pr-blurb">{p.blurb}</p>
              <div className="pr-price">
                {p.usd === null ? <strong>Custom</strong> : p.usd === 0 ? <strong>Free</strong> : (
                  <><strong><Tween value={periodPrice(p.usd, billing)} format={usdPrice} /></strong><span key={per} className="pr-per">/ {per}</span></>
                )}
              </div>
              {p.usd && p.inr ? (<>
                {billing === "yearly" && <p className="pr-deal" key="deal">2 months free · save {usdPrice(p.usd * (12 - YEAR_BILLED_MONTHS))} a year</p>}
                <p className="pr-usd"><Tween value={periodPrice(p.inr, billing)} format={inrPrice} /> / {per} in India</p>
              </>) : <p className="pr-usd">{p.usd === 0 ? `For ${TRIAL.days} days, no card needed` : "Priced for your allowance"}</p>}
              <PlanLimits plan={p} kind="pr" animate />
              <ul>{p.features.map((f, k) => <li key={f} style={{ ["--k" as string]: k }}><IconCheckCircle size={16} />{f}</li>)}</ul>
              <Link className={`button ${p.popular || p.key === "free" ? "primary" : "secondary"} lg`} to="/login">{p.cta}</Link>
            </div>
          ))}
        </section>

        <section className="lp-section pr-trial" aria-labelledby="pr-trial-h">
          <div className="lp-head"><p className="lp-kicker">The free trial</p><h2 id="pr-trial-h">See your own PDF as a page first<span className="dot">.</span></h2></div>
          <ol className="pr-steps" data-reveal>
            <li><strong>{TRIAL.days} days, no card</strong><span>Sign up with your email and upload right away.</span></li>
            <li><strong>{TRIAL.dailyPdfs} projects a day, {TRIAL.pages} pages each</strong><span>The first {TRIAL.pages} pages are converted and checked. Later pages are shown blurred.</span></li>
            <li><strong>Upgrade when you're ready</strong><span>When the trial ends or you need more, choose a plan and every page is converted.</span></li>
          </ol>
        </section>

        <section className="lp-section pr-two" data-reveal>
          <div>
            <p className="lp-kicker">Top-ups</p>
            <h2>Add pages any month<span className="dot">.</span></h2>
            <p className="pr-note">Add pages on any paid plan. They don't expire and are used after your monthly pages.</p>
            <table className="pr-table">
              <thead><tr><th scope="col">Extra pages</th><th scope="col">Price</th><th scope="col">Per page</th></tr></thead>
              <tbody>{TOP_UPS.map(([c, r]) => (
                <tr key={c}><td>About {pagesFor(c).toLocaleString("en-IN")}</td><td>{inrPrice(r)}</td><td>₹{(r / pagesFor(c)).toFixed(2)}</td></tr>
              ))}</tbody>
            </table>
            <p className="pr-note">Topping up often? Pro works out at about ₹{(7999 / pagesFor(2000)).toFixed(2)} a page.</p>
          </div>
          <div>
            <p className="lp-kicker">How pages are counted</p>
            <h2>What a 30-page PDF uses<span className="dot">.</span></h2>
            <p className="pr-note">Measured on 23 real PDFs. Light pages count for less, dense tables for more. Every upload shows its own estimate before it runs.</p>
            <table className="pr-table">
              <thead><tr><th scope="col">Type of PDF (30 pages)</th><th scope="col">Pages used</th></tr></thead>
              <tbody>{PAGE_COSTS.map(([t, c]) => <tr key={t}><td>{t}</td><td>{c}</td></tr>)}</tbody>
            </table>
          </div>
        </section>

        <section className="lp-section" id="faq">
          <div className="lp-head"><p className="lp-kicker">FAQ</p><h2>Questions about plans<span className="dot">.</span></h2></div>
          <div className="faq" data-reveal>
            {FAQS.map(([q, a], k) => (
              <details key={q} open={k === 0}><summary>{q}<span className="faq-x" aria-hidden /></summary><p>{a}</p></details>
            ))}
          </div>
        </section>

        <section className="lp-final">
          <h2>Share your next PDF as a page<span className="dot">.</span></h2>
          <p><IconShield size={16} /> {TRIAL.days} days free. No card needed.</p>
          <div className="lp-cta center-cta">
            <Link className="button primary lg" to="/login">Start free trial <span aria-hidden>→</span></Link>
            <Link className="button secondary lg" to="/login">Sign in</Link>
          </div>
        </section>
      </main>
      <PublicFoot />
    </div>
  );
}
