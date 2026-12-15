import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useMe } from "../App";
import { BUSINESS, LEGAL_PAGES } from "../legal";
import { dashboardPath } from "../enter";
import { PUBLIC_HOME } from "../paths";
import { IntelidexByline, Logo } from "./Brand";
import ThemeToggle from "./ThemeToggle";

/** The public pages' top bar (the landing page and /pricing). `onHome`: the section links are
 *  anchors on this page; elsewhere they lead back to the landing page's sections. */
export function PublicBar({ onHome = false }: { onHome?: boolean }) {
  const at = (id: string) => (onHome ? `#${id}` : `${PUBLIC_HOME}#${id}`);
  const me = useMe();
  // Signed-in buttons only after the first render, which must match the prerendered HTML.
  const [mounted, setMounted] = useState(false);
  useEffect(() => setMounted(true), []);
  const dashboard = mounted ? dashboardPath(me.data) : null;
  return (
    <header className="lp-bar">
      <Link to={PUBLIC_HOME} className="lp-logo" aria-label="PublishPDF home"><Logo size={19} /></Link>
      <nav className="lp-nav" aria-label="Page">
        <a href={at("how")}>How it works</a><a href={at("use-cases")}>Use cases</a>
        <a href={at("features")}>Features</a><Link to="/pricing">Pricing</Link><a href={at("faq")}>FAQ</a>
      </nav>
      <div className="lp-bar-actions">
        <ThemeToggle />
        {dashboard ? <Link className="button primary" to={dashboard}>Open dashboard</Link> : (
          <>
            <Link className="button ghost" to="/login">Sign in</Link>
            <Link className="button primary" to="/login">Start free trial</Link>
          </>
        )}
      </div>
    </header>
  );
}

export function PublicFoot() {
  return (
    <footer className="lp-foot">
      <div className="lp-foot-grid">
        <div className="lp-foot-brand">
          <Logo size={17} />
          <p>Turn any PDF into a page you can share: hosted, phone-friendly and readable by search and AI.</p>
        </div>
        <nav className="lp-foot-col" aria-label="Product">
          <span className="lp-mono">Product</span>
          <Link to={PUBLIC_HOME}>Home</Link><Link to="/pricing">Pricing</Link><Link to="/login">Sign in</Link>
        </nav>
        <nav className="lp-foot-col" aria-label="Learn">
          <span className="lp-mono">Learn</span>
          <a href={`${PUBLIC_HOME}#why`}>Why share a page, not a PDF</a><a href={`${PUBLIC_HOME}#how`}>How it works</a>
          <a href={`${PUBLIC_HOME}#use-cases`}>Use cases</a><a href={`${PUBLIC_HOME}#faq`}>FAQ</a>
        </nav>
        <nav className="lp-foot-col" aria-label="Intelidex products">
          <span className="lp-mono">Also from Intelidex</span>
          <a href="https://feedgraph.ai" rel="noopener">FeedGraph <span aria-hidden>↗</span></a>
          <span className="lp-foot-sub">Commerce data and performance platform</span>
        </nav>
        <nav className="lp-foot-col" aria-label="Legal">
          <span className="lp-mono">Legal and support</span>
          {LEGAL_PAGES.map((p) => <Link key={p.key} to={p.path}>{p.title}</Link>)}
        </nav>
      </div>
      <div className="lp-foot-bar">
        <span className="lp-mono">© {new Date().getFullYear()} {BUSINESS.legalName}</span>
        <span className="lp-foot-note">The PDF stays the official document. Your page links back to it.</span>
        <IntelidexByline />
      </div>
    </footer>
  );
}
