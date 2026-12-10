import { Link } from "react-router-dom";
import { IconCheckCircle, IconShield } from "../components/Icons";
import { PublicBar, PublicFoot } from "../components/PublicChrome";
import "../landing.css";
import { CREDIT_COSTS, inrPrice, PUBLIC_PLANS, TOP_UPS, TRIAL } from "../pricing";

/* The public pricing page (/pricing), prerendered like the landing page. Prices come from
 * ../pricing.ts; the server charges what its settings say, which match them. */

const FAQS: [string, string][] = [
  ["What is a credit?", "1 credit is $0.01 of AI model use. Building a page and all nine figure checks are free; credits are used only when a report is built with AI. Every upload shows the most it can use before anything runs."],
  ["What happens when the free trial ends?", `After ${TRIAL.days} days, or when you need more than the trial allows, PublishPDF asks you to choose a plan. Pages you published stay online; new uploads need a plan.`],
  ["Why are some pages blurred on the trial?", `The trial converts the first ${TRIAL.pages} pages of each PDF. Later pages are shown blurred on the web page and in the PDF, so you can see how the full report would look. Any paid plan converts every page.`],
  ["Do unused credits carry over?", "A plan's monthly credits start again each month. Top-up credits don't expire and are used after the month's credits run out."],
  ["Is GST included?", "Indian prices are shown before GST; 18% GST is added at checkout, with a GST invoice. International prices are in US dollars."],
  ["Can I cancel?", "Yes. Plans are monthly and nothing renews without your say. Cancel any time and the plan runs until the end of the month you paid for."],
];

export default function Pricing() {
  return (
    <div className="lp pr">
      <PublicBar />
      <main>
        <section className="lp-section pr-hero">
          <div className="lp-head">
            <p className="lp-kicker">Pricing</p>
            <h1>Simple monthly plans, priced by the AI you use<span className="dot">.</span></h1>
            <p>Start with a {TRIAL.days}-day free trial on your own reports. Building pages and all nine figure checks are free on every plan; credits pay only for AI.</p>
          </div>
        </section>

        <section className="pr-plans" aria-label="Plans">
          {PUBLIC_PLANS.map((p) => (
            <div key={p.key} className={`pr-plan${p.popular ? " popular" : ""}`}>
              {p.popular && <span className="pr-badge">Most popular</span>}
              <h2>{p.name}</h2>
              <p className="pr-blurb">{p.blurb}</p>
              <div className="pr-price">
                {p.inr === null ? <strong>Custom</strong> : p.inr === 0 ? <strong>Free</strong> : (
                  <><strong>{inrPrice(p.inr)}</strong><span>/ month + GST</span></>
                )}
              </div>
              <p className="pr-usd">{p.usd ? `$${p.usd} / month for international customers` : p.inr === 0 ? `For ${TRIAL.days} days, no card needed` : "Priced for your allowance"}</p>
              <p className="pr-credits"><strong>{p.credits}</strong><span>{p.buys}</span></p>
              <ul>{p.features.map((f) => <li key={f}><IconCheckCircle size={16} />{f}</li>)}</ul>
              <Link className={`button ${p.popular || p.key === "free" ? "primary" : "secondary"} lg`} to="/login">{p.cta}</Link>
            </div>
          ))}
        </section>

        <section className="lp-section pr-trial" aria-labelledby="pr-trial-h">
          <div className="lp-head"><p className="lp-kicker">The free trial</p><h2 id="pr-trial-h">See your own report as a web page first<span className="dot">.</span></h2></div>
          <ol className="pr-steps">
            <li><strong>{TRIAL.days} days, no card</strong><span>Sign up with your email and upload right away.</span></li>
            <li><strong>{TRIAL.dailyPdfs} PDFs a day, {TRIAL.pages} pages each</strong><span>The first {TRIAL.pages} pages are converted and checked. Later pages are shown blurred.</span></li>
            <li><strong>Upgrade when you're ready</strong><span>When the trial ends or you need more, choose a plan and every page is converted.</span></li>
          </ol>
        </section>

        <section className="lp-section pr-two">
          <div>
            <p className="lp-kicker">Top-ups</p>
            <h2>Need more this month?<span className="dot">.</span></h2>
            <p className="pr-note">Add credits on any paid plan. They don't expire and are used after your monthly credits.</p>
            <table className="pr-table">
              <thead><tr><th scope="col">Credits</th><th scope="col">Price (+ GST)</th><th scope="col">Per credit</th></tr></thead>
              <tbody>{TOP_UPS.map(([c, r]) => (
                <tr key={c}><td>{c.toLocaleString("en-IN")}</td><td>{inrPrice(r)}</td><td>₹{(r / c).toFixed(2)}</td></tr>
              ))}</tbody>
            </table>
            <p className="pr-note">Topping up often? Pro costs ₹4.00 a credit.</p>
          </div>
          <div>
            <p className="lp-kicker">What a credit buys</p>
            <h2>Credits for a 30-page PDF<span className="dot">.</span></h2>
            <p className="pr-note">Measured on 23 real reports. Every upload shows its own estimate before it runs.</p>
            <table className="pr-table">
              <thead><tr><th scope="col">Type of PDF (30 pages)</th><th scope="col">Credits</th></tr></thead>
              <tbody>{CREDIT_COSTS.map(([t, c]) => <tr key={t}><td>{t}</td><td>{c}</td></tr>)}</tbody>
            </table>
          </div>
        </section>

        <section className="lp-section" id="faq">
          <div className="lp-head"><p className="lp-kicker">FAQ</p><h2>Questions about plans<span className="dot">.</span></h2></div>
          <div className="faq">
            {FAQS.map(([q, a], k) => (
              <details key={q} open={k === 0}><summary>{q}<span className="faq-x" aria-hidden /></summary><p>{a}</p></details>
            ))}
          </div>
        </section>

        <section className="lp-final">
          <h2>Try it on your next report<span className="dot">.</span></h2>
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
