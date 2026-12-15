import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { PublicBar, PublicFoot } from "../components/PublicChrome";
import "../landing.css";
import { BUSINESS as B, COMPLAINT_REPLY, LEGAL_PAGES, legalPage, type LegalKey, REFUND_TERMS } from "../legal";
import { TRIAL, YEAR_BILLED_MONTHS } from "../pricing";

/* The policy pages (/legal/terms, /legal/privacy, /legal/refunds, /legal/shipping, /contact),
 * prerendered like /pricing. The company's details come from ../legal.ts. */

const Mail = ({ to = B.supportEmail }: { to?: string }) => <a href={`mailto:${to}`}>{to}</a>;
const to = (key: LegalKey) => <Link to={legalPage(key).path}>{legalPage(key).title}</Link>;

function Section({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return <section id={id} aria-labelledby={`${id}-h`}><h2 id={`${id}-h`}>{title}</h2>{children}</section>;
}

function Terms() {
  return (<>
    <p>These terms are an agreement between you and {B.legalName} ("{B.brand}", "we", "us"), the company that runs {B.brand} at {B.website}. By creating an account, starting a trial or paying for a plan you accept them. If you use {B.brand} for an organisation, you accept them for that organisation and confirm you may do so.</p>
    <Section id="service" title="1. The service">
      <p>{B.brand} turns PDF documents you upload into hosted web pages with their own link, on a preview site or on a domain you connect. It can check figures against the PDF, produce copies of the content (such as Markdown, JSON and CSV) and show how often pages are read. Features differ by plan, as the <Link to="/pricing">pricing page</Link> describes.</p>
    </Section>
    <Section id="account" title="2. Your account">
      <ul>
        <li>You must be at least 18 years old and able to enter a binding contract.</li>
        <li>Give a working email address and keep your sign-in, recovery codes and two-factor device safe. You are responsible for what is done in your account.</li>
        <li>A workspace's admins decide who belongs to it, what it publishes and which plan it pays for.</li>
        <li>Tell us at once at <Mail /> if you think someone has used your account without permission.</li>
      </ul>
    </Section>
    <Section id="plans" title="3. Free trial, plans and payment">
      <ul>
        <li><strong>Free trial.</strong> A new workspace may use {B.brand} free for {TRIAL.days} days, within the trial's limits, with no card needed.</li>
        <li><strong>Prices.</strong> Prices are shown on the <Link to="/pricing">pricing page</Link> in US dollars and, beneath each, in Indian rupees. Payments are currently taken in Indian rupees only, at the rupee price shown. The price shown is the price charged: nothing is added at checkout. Taxes in other countries are the customer's to account for.</li>
        <li><strong>Payment.</strong> Payments are taken by our payment partner, Razorpay, by card, UPI, net banking or another method Razorpay offers. We never see or store your full card number.</li>
        <li><strong>Billing periods.</strong> A monthly plan is paid one month at a time; a yearly plan is paid once a year at the price of {YEAR_BILLED_MONTHS} months. Nothing is charged automatically: to continue after a period ends you pay for the next one.</li>
        <li><strong>Allowance.</strong> Each plan includes a number of pages a month. Unused monthly pages do not carry over. Pages bought as a top-up do not expire and are used after the month's pages.</li>
        <li><strong>Price changes.</strong> We may change prices for future periods. A period you have already paid for keeps its price.</li>
        <li>Cancellation and refunds are covered by our {to("refunds")}.</li>
      </ul>
    </Section>
    <Section id="content" title="4. Your content">
      <p>You keep all rights to the PDFs and other material you upload ("your content"). You give us a licence to store, process, convert, host and display your content only as needed to provide {B.brand} to you and to the readers you publish to. You confirm that you own your content or have permission to publish it, and that publishing it does not break any law or anyone else's rights.</p>
      <p>The PDF stays the official document. {B.brand} converts it automatically and offers checks, but you are responsible for reviewing a page before you publish it.</p>
    </Section>
    <Section id="use" title="5. Acceptable use">
      <p>You must not use {B.brand} to publish or share material that:</p>
      <ul>
        <li>infringes copyright, trademarks or other rights, or that you have no right to publish;</li>
        <li>is unlawful, defamatory, obscene, hateful, or harmful to children;</li>
        <li>contains malware, phishing or deceptive content, or impersonates someone else;</li>
        <li>discloses other people's personal data without a lawful basis.</li>
      </ul>
      <p>You must also not attempt to break, overload, probe or get around the security or limits of the service, or resell it without our written agreement. We may remove content or suspend an account that breaks these rules, and will tell you why unless the law prevents us.</p>
    </Section>
    <Section id="report" title="6. Reporting content">
      <p>If a page published with {B.brand} infringes your copyright or other rights, or breaks the rules above, write to <Mail /> with the page's link, what you object to and, for a rights claim, what you own and how to reach you. We review every report within 2 business days, take down material that infringes or breaks these terms, and tell the workspace that published it. Accounts that infringe repeatedly are closed.</p>
    </Section>
    <Section id="ours" title="7. Our service and brand">
      <p>{B.brand}, its software, designs and brand belong to {B.legalName}. These terms give you the right to use the service; they do not transfer any ownership of it.</p>
    </Section>
    <Section id="availability" title="8. Availability and changes">
      <p>We work to keep {B.brand} available and your pages online, but we do not promise uninterrupted service. We may change or improve features. If we stop offering a paid feature you rely on, we will tell you in advance where we reasonably can.</p>
    </Section>
    <Section id="ending" title="9. Ending the agreement">
      <p>You may stop using {B.brand} and cancel your plan at any time. We may suspend or close an account that seriously or repeatedly breaks these terms, or where the law requires us to. When an account is closed, you may ask us at <Mail /> for an export of your content within 30 days, after which it may be deleted.</p>
    </Section>
    <Section id="liability" title="10. Disclaimers and liability">
      <p>{B.brand} is provided "as is". To the extent the law allows, we are not liable for indirect or consequential loss, loss of profits, revenue or data, or for errors in a page that you published without reviewing it. Our total liability for any claim relating to the service is limited to the amount you paid us in the 12 months before the claim. Nothing in these terms limits liability that cannot be limited by law.</p>
      <p>You agree to compensate us for claims made by others that arise from your content or from your breach of these terms.</p>
    </Section>
    <Section id="law" title="11. Governing law">
      <p>These terms are governed by the laws of India. The courts at {B.jurisdiction}, India have exclusive jurisdiction over any dispute about them.</p>
    </Section>
    <Section id="changes" title="12. Changes to these terms">
      <p>We may update these terms. We will show the date of the latest version on this page and, for important changes, tell account admins by email before they take effect. Continuing to use {B.brand} after that means you accept the new terms.</p>
    </Section>
    <Section id="contact" title="13. Complaints and contact">
      <p>Questions or complaints about {B.brand}, a payment or these terms: write to {B.grievanceOfficer.name} at <Mail to={B.grievanceOfficer.email} />. We reply within {COMPLAINT_REPLY}. Our full details are on the {to("contact")} page.</p>
    </Section>
  </>);
}

function Privacy() {
  return (<>
    <p>This policy explains how {B.legalName} ("{B.brand}", "we") handles personal data when you visit {B.website}, use the {B.brand} dashboard or read a page published with it. We process personal data in line with India's Information Technology Act, 2000 and its rules, and the Digital Personal Data Protection Act, 2023.</p>
    <Section id="collect" title="1. What we collect">
      <ul>
        <li><strong>Account data:</strong> your email address, name, workspace name and team membership, and security settings such as two-factor authentication.</li>
        <li><strong>Billing data:</strong> the billing name, email and address you enter, and records of what you bought. Payments are handled by Razorpay. We do not receive or store full card numbers, CVVs or bank passwords; for saved payment methods we keep only Razorpay's token reference and what is shown to you, such as the card network and last four digits or a UPI ID.</li>
        <li><strong>Your content:</strong> the PDFs you upload and the pages, images and copies made from them.</li>
        <li><strong>Usage and device data:</strong> sign-in times, IP address, browser type, pages visited and actions taken in the dashboard, kept in logs and in the workspace's audit log.</li>
        <li><strong>Reader data:</strong> when someone reads a published page we record visit counts and similar anonymous statistics for the workspace that published it.</li>
      </ul>
    </Section>
    <Section id="why" title="2. Why we use it">
      <ul>
        <li>to provide the service: convert, check, host and publish your documents;</li>
        <li>to create and secure your account, including sign-in links and two-factor authentication;</li>
        <li>to take payments, issue invoices and meet tax and accounting duties;</li>
        <li>to send service emails such as receipts, alerts and changes to these policies;</li>
        <li>to understand how the website is used and improve it;</li>
        <li>to prevent fraud and abuse and to comply with the law.</li>
      </ul>
      <p>We do not sell personal data, and we do not use the content of your documents for advertising.</p>
    </Section>
    <Section id="share" title="3. Who we share it with">
      <p>We share personal data only with service providers that help us run {B.brand}, under contracts that limit their use of it to that purpose:</p>
      <ul>
        <li><strong>Razorpay</strong>, to process payments, and, as payment regulations require, to prevent fraud and to answer lawful requests from banks, regulators and the authorities;</li>
        <li><strong>cloud hosting and storage providers</strong>, to run the service and store files;</li>
        <li><strong>AI service providers</strong>, to read and convert the documents you upload;</li>
        <li><strong>email delivery providers</strong>, to send sign-in links and service emails;</li>
        <li><strong>Google Analytics</strong>, to measure visits to our website.</li>
      </ul>
      <p>We may also disclose data when the law requires it, to protect our rights or users' safety, or as part of a merger or sale of the business. Some providers process data outside India; where they do, we rely on their contractual commitments to protect it.</p>
    </Section>
    <Section id="cookies" title="4. Cookies">
      <p>We use a cookie to keep you signed in, your browser's storage to remember display choices such as light or dark theme, and Google Analytics cookies to count visits. You can block cookies in your browser, but you will then not be able to sign in.</p>
    </Section>
    <Section id="keep" title="5. How long we keep it">
      <p>We keep account data and content while your account is open. After an account is closed we delete or anonymise its content within 90 days, except payment and transaction records, which we keep for 10 years as payment regulations and our payment partner require, and logs needed for security, kept for up to 1 year.</p>
    </Section>
    <Section id="security" title="6. Security">
      <p>Data is encrypted in transit, access is limited to staff who need it, and workspaces are kept separate from one another. You can protect your account with two-factor authentication. No system is perfectly secure; if a breach affects you, we will tell you and the authorities as the law requires.</p>
    </Section>
    <Section id="rights" title="7. Your rights">
      <p>You may ask to see the personal data we hold about you, correct it, have it deleted, or withdraw consent you gave, and you may nominate someone to act for you. Many details can be changed in the dashboard's settings; for anything else write to <Mail />. We reply within 30 days.</p>
    </Section>
    <Section id="grievance" title="8. Grievance Officer">
      <p>If you have a concern about how your data is handled, write to {B.grievanceOfficer.name}, who handles grievances, at <Mail to={B.grievanceOfficer.email} />, or by post at the address on our {to("contact")} page. We reply within {COMPLAINT_REPLY} and resolve complaints within 30 days. If you are not satisfied, you may complain to the Data Protection Board of India.</p>
    </Section>
    <Section id="children" title="9. Children">
      <p>{B.brand} is not meant for anyone under 18, and we do not knowingly collect their data.</p>
    </Section>
    <Section id="changes" title="10. Changes">
      <p>We will post any change to this policy on this page with a new date, and tell account admins by email about important changes.</p>
    </Section>
  </>);
}

function Refunds() {
  const { requestDays, processingDays } = REFUND_TERMS;
  return (<>
    <p>This policy explains how to cancel a {B.brand} plan and when we refund a payment. It applies to all payments made to {B.legalName} through {B.website}.</p>
    <Section id="trial" title="1. Free trial">
      <p>The {TRIAL.days}-day free trial needs no card and costs nothing, so there is nothing to cancel or refund. When it ends, nothing is charged unless you choose a plan.</p>
    </Section>
    <Section id="cancel" title="2. Cancelling a plan">
      <ul>
        <li>A workspace admin can cancel at any time from the dashboard's Billing page, or by writing to <Mail />.</li>
        <li>Plans are paid one period at a time and never renew automatically, so cancelling means no further payment is taken.</li>
        <li>The plan keeps working until the end of the month or year already paid for. Pages you published stay online after that.</li>
        <li>Paying for another period before the current one ends withdraws the cancellation.</li>
      </ul>
    </Section>
    <Section id="eligible" title="3. When we refund">
      <p>We refund a payment in full if you ask within {requestDays} days of it and:</p>
      <ul>
        <li>you were charged more than once for the same order;</li>
        <li>the payment went through but the plan or top-up was not added to your workspace, and we could not fix it within 2 working days;</li>
        <li>it is your workspace's first payment for a plan and the workspace has used no more than 10% of that plan's pages for the period; or</li>
        <li>it is for a top-up whose pages have not been used at all.</li>
      </ul>
      <p>We also refund in full if we end your plan early for reasons that are not your fault, and in any other case where the law requires it.</p>
    </Section>
    <Section id="not-eligible" title="4. When we don't refund">
      <ul>
        <li>a period already partly used, other than as above, including the rest of a yearly plan (we don't refund by the month);</li>
        <li>top-up pages that have been used, in part or in full;</li>
        <li>a request made more than {requestDays} days after the payment;</li>
        <li>an account suspended for breaking our <Link to={legalPage("terms").path}>Terms and Conditions</Link>.</li>
      </ul>
      <p>If a free-trial build fails on our side, the pages it used are given back to your allowance automatically; no money is involved.</p>
    </Section>
    <Section id="how" title="5. How to ask for a refund">
      <p>Write to <Mail /> from your account's email with your workspace name, the Razorpay payment ID shown on your receipt (it begins with "pay_"), and the reason. We reply within 2 working days.</p>
    </Section>
    <Section id="timing" title="6. How long a refund takes">
      <ul>
        <li>An approved refund is started within 2 working days, to the same card, UPI account or bank account you paid with.</li>
        <li>It reaches you within {processingDays} after that, depending on your bank. Card refunds can take until your next statement to show.</li>
        <li>If money left your account but the payment failed, Razorpay or your bank returns it automatically, usually within {processingDays}. If it doesn't arrive, write to us with the payment ID.</li>
      </ul>
    </Section>
    <Section id="disputes" title="7. Disputes">
      <p>Please contact us before raising a chargeback with your bank: we can usually sort out a problem faster. Our full details are on the {to("contact")} page.</p>
    </Section>
  </>);
}

function Shipping() {
  return (<>
    <p>{B.brand} is an online software service. We do not sell or ship physical goods, so no shipping charges apply and nothing is sent to a postal address.</p>
    <Section id="delivery" title="1. How we deliver">
      <ul>
        <li><strong>Free trial:</strong> available as soon as you sign in with the link we email you.</li>
        <li><strong>Plans and top-ups:</strong> added to your workspace as soon as Razorpay confirms the payment, normally within a few minutes. Razorpay emails you a payment receipt, and the payment shows in the Transaction history on the dashboard's Billing page.</li>
        <li><strong>Your published pages:</strong> delivered online at their own link once you publish them. How long a conversion takes depends on the document; the dashboard shows its progress.</li>
      </ul>
    </Section>
    <Section id="where" title="2. Where we deliver">
      <p>{B.brand} works in any modern web browser, anywhere it is lawful to use it. Pages you publish can be read worldwide.</p>
    </Section>
    <Section id="late" title="3. If something hasn't arrived">
      <p>If your plan or top-up does not appear within 24 hours of paying, or a sign-in email doesn't reach you, write to <Mail /> with your workspace name and the Razorpay payment ID. We fix it, or refund the payment under our {to("refunds")}.</p>
    </Section>
  </>);
}

function Contact() {
  return (<>
    <p>We're happy to help with your account, billing, refunds or anything else about {B.brand}.</p>
    <div className="lg-cards">
      <div className="lg-card">
        <span className="lp-mono">Support and billing</span>
        <p><Mail /></p>
        {B.phone && <p>{B.phone}</p>}
        <p className="lg-quiet">{B.hours}. We reply to email within 2 working days.</p>
      </div>
      <div className="lg-card">
        <span className="lp-mono">Registered office</span>
        <address>{B.legalName}{B.address.map((l) => <span key={l}><br />{l}</span>)}</address>
      </div>
      <div className="lg-card">
        <span className="lp-mono">Complaints and grievances</span>
        <p>{B.grievanceOfficer.name}</p>
        <p><Mail to={B.grievanceOfficer.email} /></p>
        <p className="lg-quiet">For complaints about the service, payments, refunds or your data. Answered within {COMPLAINT_REPLY}.</p>
      </div>
    </div>
    <Section id="complaints" title="How complaints are handled">
      <ol>
        <li>Email <Mail to={B.grievanceOfficer.email} /> with "Complaint" in the subject, your workspace name, and what went wrong (for a payment, the Razorpay payment ID from your receipt).</li>
        <li>We confirm we have it and reply with an answer or a plan to fix it within {COMPLAINT_REPLY}.</li>
        <li>If you're not satisfied with the answer, reply to say so: someone who wasn't involved reviews the complaint and answers within another {COMPLAINT_REPLY}.</li>
      </ol>
      <p>To report a page that infringes your rights, see "Reporting content" in our <Link to={legalPage("terms").path}>Terms and Conditions</Link>.</p>
    </Section>
    <Section id="faster" title="Getting a faster answer">
      <p>For a payment, include your workspace name and the Razorpay payment ID from your receipt (it begins with "pay_"). For a problem with a page, include its link. Refunds follow our {to("refunds")}.</p>
    </Section>
  </>);
}

function About() {
  return (<>
    <p>{B.brand} is an online service run by {B.legalName}, a private limited company registered in India, with its registered office in Pune, Maharashtra. {B.legalName} also makes <a href="https://feedgraph.ai" rel="noopener">FeedGraph</a>, a commerce data platform for online stores.</p>
    <Section id="what" title="What we do">
      <p>{B.brand} turns PDF documents, such as brochures, guides, reports and papers, into web pages with their own link. A page can be read on any phone without a download, found by search engines and AI assistants, and published on a preview site or a domain you connect. You upload a PDF, check the page {B.brand} makes from it, and publish it.</p>
    </Section>
    <Section id="who" title="Who it is for">
      <p>Businesses, institutions and individuals who publish documents and want them read online: marketing teams, publishers, schools and universities, and companies sharing reports with customers or investors.</p>
    </Section>
    <Section id="pricing" title="What it costs">
      <p>A new workspace can try {B.brand} free for {TRIAL.days} days, with no card needed. After that, plans are paid monthly or as one-time top-ups, at the prices on our <Link to="/pricing">pricing page</Link>. Payments are taken by Razorpay. Cancellation and refunds are covered by our {to("refunds")}, and how a plan is delivered by our {to("shipping")}.</p>
    </Section>
    <Section id="company" title="Company details">
      <ul>
        <li><strong>Legal name:</strong> {B.legalName}</li>
        <li><strong>Registered office:</strong> {B.address.join(", ")}</li>
        <li><strong>Email:</strong> <Mail /></li>
        {B.phone && <li><strong>Phone:</strong> {B.phone}</li>}
        <li><strong>Support hours:</strong> {B.hours}</li>
      </ul>
      <p>More ways to reach us are on the {to("contact")} page.</p>
    </Section>
  </>);
}

const BODIES: Record<LegalKey, () => JSX.Element> = { terms: Terms, privacy: Privacy, refunds: Refunds, shipping: Shipping, about: About, contact: Contact };

/** The small heading above each page's title. */
const KICKER: Partial<Record<LegalKey, string>> = { about: "Company", contact: "Contact" };

export default function Legal({ page }: { page: LegalKey }) {
  const meta = legalPage(page);
  const Body = BODIES[page];
  return (
    <div className="lp lg">
      <PublicBar />
      <main>
        <section className="lp-section lg-hero">
          <div className="lp-head">
            <p className="lp-kicker">{KICKER[page] ?? "Legal"}</p>
            <h1>{meta.title}<span className="dot">.</span></h1>
            {!KICKER[page] && <p>Last updated {B.updated}</p>}
          </div>
        </section>
        <div className="lg-wrap">
          <nav className="lg-nav" aria-label="Policies">
            {LEGAL_PAGES.map((p) => (
              <Link key={p.key} to={p.path} aria-current={p.key === page ? "page" : undefined}>{p.title}</Link>
            ))}
          </nav>
          <article className="lg-doc">
            <Body />
          </article>
        </div>
      </main>
      <PublicFoot />
    </div>
  );
}
