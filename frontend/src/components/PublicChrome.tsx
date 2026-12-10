import { Link } from "react-router-dom";

/** The public pages' top bar (the landing page and /pricing). `onHome`: the section links are
 *  anchors on this page; elsewhere they lead back to the landing page's sections. */
export function PublicBar({ onHome = false }: { onHome?: boolean }) {
  const at = (id: string) => (onHome ? `#${id}` : `/#${id}`);
  return (
    <header className="lp-bar">
      <Link to="/" aria-label="PublishPDF home"><img src="/brand/publishpdf-logo-full-color.svg" alt="PublishPDF" width="148" height="32" /></Link>
      <nav className="lp-nav" aria-label="Page">
        <a href={at("how")}>How it works</a><a href={at("accuracy")}>Accuracy</a><a href={at("features")}>Features</a>
        <Link to="/pricing">Pricing</Link><a href={at("faq")}>FAQ</a>
      </nav>
      <div className="lp-bar-actions">
        <Link className="button secondary" to="/login">Sign in</Link>
        <Link className="button primary" to="/login">Start free trial</Link>
      </div>
    </header>
  );
}

export function PublicFoot() {
  return (
    <footer className="lp-foot">
      <img src="/brand/publishpdf-logo-full-color.svg" alt="PublishPDF" width="120" height="26" />
      <nav className="lp-foot-links" aria-label="Footer"><Link to="/">Home</Link><Link to="/pricing">Pricing</Link><Link to="/login">Sign in</Link></nav>
      <span>The PDF stays the official document. Your page links back to it.</span>
    </footer>
  );
}
