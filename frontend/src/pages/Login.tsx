import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState, type ClipboardEvent, type FormEvent, type KeyboardEvent } from "react";
import { useNavigate } from "react-router-dom";
import { post, type Me } from "../api";
import { useMe } from "../App";
import { enterApp, needsWorkspace, workspacePath } from "../enter";
import { forgetMe } from "../session";
import { Logo } from "../components/Brand";
import { IconCheckCircle } from "../components/Icons";
import { Button, Spinner } from "../components/Spinner";

type Step = "email" | "code" | "profile";

export default function Login() {
  const [step, setStep] = useState<Step>("email");
  const [email, setEmail] = useState("");
  const [digits, setDigits] = useState<string[]>(Array(6).fill(""));
  const [devCode, setDevCode] = useState<string | null>(null);
  const [signupToken, setSignupToken] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [company, setCompany] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [demoError, setDemoError] = useState<string | null>(null);
  const [busy, setBusy] = useState<null | "code" | "demo" | "verify" | "signup" | "signout">(null);
  const [resendIn, setResendIn] = useState(0);
  const boxes = useRef<(HTMLInputElement | null)[]>([]);
  const qc = useQueryClient();
  const navigate = useNavigate();
  // Already signed in (e.g. "Start free trial" on the website): straight to the dashboard.
  // Signed in but in no workspace (removed from a team, or the workspace was deleted): stay
  // here and make one; there is nowhere else to send them.
  const me = useMe().data;
  const orphan = needsWorkspace(me);
  useEffect(() => {
    if (me?.fully_authenticated && !orphan) navigate(workspacePath(me), { replace: true });
  }, [me, orphan, navigate]);

  useEffect(() => {
    if (resendIn <= 0) return;
    const t = setTimeout(() => setResendIn((n) => n - 1), 1000);
    return () => clearTimeout(t);
  }, [resendIn]);

  async function sendCode(e?: FormEvent) {
    e?.preventDefault();
    setBusy("code");
    setError(null);
    setDemoError(null);
    try {
      const r = await post<{ dev_code?: string }>("/api/auth/code", { email });
      setDevCode(r.dev_code ?? null);
      setDigits(Array(6).fill(""));
      setStep("code");
      setResendIn(30);
      setTimeout(() => boxes.current[0]?.focus(), 50);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function verify(code: string) {
    setBusy("verify");
    setError(null);
    try {
      const r = await post<{ status: string; signup_token?: string; me?: Me | null }>("/api/auth/code/verify", { email, code });
      if (r.status === "needs_profile") {
        setSignupToken(r.signup_token ?? null);
        setStep("profile");
      } else {
        await done(r);
      }
    } catch (err) {
      setError((err as Error).message);
      setDigits(Array(6).fill(""));
      boxes.current[0]?.focus();
    } finally {
      setBusy(null);
    }
  }

  async function signup(e: FormEvent) {
    e.preventDefault();
    setBusy("signup");
    setError(null);
    try {
      await done(await post<{ me?: Me | null }>("/api/auth/signup", { signup_token: signupToken, name, company }));
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function createWorkspace(e: FormEvent) {
    e.preventDefault();
    setBusy("signup");
    setError(null);
    try {
      await done(await post<{ me?: Me | null }>("/api/auth/workspace", { company, name: me?.user.name ? undefined : name }));
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function signOut() {
    setBusy("signout");
    try { await post("/api/auth/logout"); } catch { /* signed out here either way */ } finally { setBusy(null); }
    forgetMe();
    qc.setQueryData(["me"], null);
    setStep("email");
    setError(null);
  }

  async function done(signedIn?: { me?: Me | null }) {
    await enterApp(qc, navigate, signedIn);
  }

  async function useDemo() {
    setBusy("demo");
    setError(null);
    setDemoError(null);
    try {
      await done(await post<{ me?: Me | null }>("/api/auth/demo"));
    } catch (err) {
      setDemoError((err as Error).message);
    } finally {
      setBusy(null);
    }
  }

  function setDigit(i: number, v: string) {
    const d = v.replace(/\D/g, "");
    const next = [...digits];
    next[i] = d.slice(-1);
    setDigits(next);
    if (d && i < 5) boxes.current[i + 1]?.focus();
    if (next.every(Boolean)) verify(next.join(""));
  }
  function onKey(i: number, e: KeyboardEvent<HTMLInputElement>) {
    if (e.key === "Backspace" && !digits[i] && i > 0) boxes.current[i - 1]?.focus();
  }
  function onPaste(e: ClipboardEvent<HTMLInputElement>) {
    const d = e.clipboardData.getData("text").replace(/\D/g, "").slice(0, 6);
    if (d.length === 6) {
      e.preventDefault();
      setDigits(d.split(""));
      verify(d);
    }
  }

  return (
    <div className="auth">
      <aside className="auth-art">
        <div className="brand" role="img" aria-label="PublishPDF"><Logo size={22} /></div>
        <div>
          <h1>Turn any PDF into a page you can share<span className="dot">.</span></h1>
          <p>Upload a brochure, guide, paper or report and get a hosted web page with its own link: it opens on any phone with nothing to download, and search engines and AI can read it.</p>
          <ul>
            <li><span className="tick"><IconCheckCircle size={18} /></span><span><b>A link, not a file.</b> On a preview site straight away, or on your own domain.</span></li>
            <li><span className="tick"><IconCheckCircle size={18} /></span><span><b>Your look.</b> The exact PDF look, or a web page in your colours.</span></li>
            <li><span className="tick"><IconCheckCircle size={18} /></span><span><b>Numbers you can trust.</b> Every figure checked against the PDF, for reports that need it.</span></li>
          </ul>
        </div>
        <p className="small foot">The PDF stays the official document; your page links back to it.</p>
      </aside>
      <main className="auth-main">
        <div className="auth-card">
          {orphan && me && (
            <form onSubmit={createWorkspace}>
              <h1>Create your workspace</h1>
              <p className="muted">You're signed in as <strong style={{ color: "var(--text)" }}>{me.user.email}</strong>, but you aren't in a workspace any more. Create one and you'll be its admin, or ask your company's admin to invite you to theirs.</p>
              {!me.user.name && (
                <label className="field">
                  <span className="label">Your name</span>
                  <input required autoFocus value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" />
                </label>
              )}
              <label className="field">
                <span className="label">Company name</span>
                <input required autoFocus={!!me.user.name} value={company} onChange={(e) => setCompany(e.target.value)} autoComplete="organization" placeholder="e.g. Acme Industries Limited" />
              </label>
              {error && <p className="error" role="alert">{error}</p>}
              <Button className="primary lg" disabled={busy !== null} busy={busy === "signup"} busyLabel="Creating your workspace">Create workspace</Button>
              <div className="row" style={{ marginTop: 14 }}>
                <Button type="button" className="link" disabled={busy !== null} busy={busy === "signout"} busyLabel="Signing out" onClick={signOut}>Use a different email</Button>
              </div>
            </form>
          )}

          {!orphan && step === "email" && (
            <form onSubmit={sendCode}>
              <h1>Sign in or create an account</h1>
              <p className="muted">Enter your email and we'll send you a 6-digit code. No password needed.</p>
              <label className="field">
                <span className="label">Email</span>
                <input type="email" required autoFocus autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="you@example.com" />
              </label>
              {error && <p className="error" role="alert">{error}</p>}
              <Button className="primary lg" disabled={busy !== null} busy={busy === "code"} busyLabel="Sending your code">Continue</Button>
            </form>
          )}

          {!orphan && step === "email" && (
            <div className="auth-demo">
              <p className="auth-or">or</p>
              <button type="button" className="demo-card" disabled={busy !== null} onClick={useDemo}>
                <span className="demo-copy">
                  <span className="demo-kicker">Just exploring the tool?</span>
                  <span className="demo-action">{busy === "demo" ? <><Spinner decorative /> Signing in</> : "Use the demo account"}</span>
                </span>
                <span className="demo-email">demo@publishpdf.ai</span>
              </button>
              {demoError && <p className="error" role="alert">{demoError}</p>}
            </div>
          )}

          {!orphan && step === "code" && (
            <form onSubmit={(e) => { e.preventDefault(); verify(digits.join("")); }}>
              <h1>Check your email</h1>
              <p className="muted">We sent a 6-digit code to <strong style={{ color: "var(--text)" }}>{email}</strong>. It expires in 10 minutes.</p>
              <div className="code-inputs" role="group" aria-label="6-digit code">
                {digits.map((d, i) => (
                  <input key={i} ref={(el) => (boxes.current[i] = el)} inputMode="numeric" autoComplete={i === 0 ? "one-time-code" : "off"}
                    maxLength={1} value={d} aria-label={`Digit ${i + 1}`} onChange={(e) => setDigit(i, e.target.value)}
                    onKeyDown={(e) => onKey(i, e)} onPaste={onPaste} disabled={busy !== null} />
                ))}
              </div>
              {devCode && <p className="callout info small">Development mode (no email is sent). Your code is <strong className="mono">{devCode}</strong>{" "}
                <button type="button" className="link" disabled={busy !== null} onClick={() => { setDigits(devCode.split("")); verify(devCode); }}>Use it</button></p>}
              {error && <p className="error" role="alert">{error}</p>}
              <Button className="primary lg" disabled={busy !== null || digits.some((x) => !x)} busy={busy === "verify"} busyLabel="Checking your code">Verify</Button>
              <div className="row" style={{ marginTop: 14, justifyContent: "space-between" }}>
                <button type="button" className="link" onClick={() => { setStep("email"); setError(null); }}>Use a different email</button>
                <Button type="button" className="link" disabled={resendIn > 0 || busy !== null} busy={busy === "code"} busyLabel="Sending a new code" onClick={() => sendCode()}>
                  {resendIn > 0 ? `Resend in ${resendIn}s` : "Resend code"}
                </Button>
              </div>
            </form>
          )}

          {!orphan && step === "profile" && (
            <form onSubmit={signup}>
              <h1>Create your workspace</h1>
              <p className="muted">You're new here. Tell us who you are, and you'll be the admin of your company's workspace.</p>
              <label className="field">
                <span className="label">Your name</span>
                <input required autoFocus value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" />
              </label>
              <label className="field">
                <span className="label">Company name</span>
                <input required value={company} onChange={(e) => setCompany(e.target.value)} autoComplete="organization" placeholder="e.g. Acme Industries Limited" />
              </label>
              {error && <p className="error" role="alert">{error}</p>}
              <Button className="primary lg" disabled={busy !== null} busy={busy === "signup"} busyLabel="Creating your workspace">Create workspace</Button>
            </form>
          )}
        </div>
      </main>
    </div>
  );
}
