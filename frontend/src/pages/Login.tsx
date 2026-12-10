import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState, type ClipboardEvent, type FormEvent, type KeyboardEvent } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { ApiError, post, type Me } from "../api";
import { useMe } from "../App";
import { enterApp, workspacePath } from "../enter";
import { Button, Spinner } from "../components/Spinner";

type Step = "email" | "code" | "profile";
type Mode = "signin" | "signup";

export default function Login() {
  // /login?new=1 (the website's "Start free trial" buttons) opens on Create an account.
  const [params] = useSearchParams();
  const [mode, setMode] = useState<Mode>(params.get("new") === "1" ? "signup" : "signin");
  const [step, setStep] = useState<Step>("email");
  const [email, setEmail] = useState("");
  const [first, setFirst] = useState("");
  const [last, setLast] = useState("");
  const [digits, setDigits] = useState<string[]>(Array(6).fill(""));
  const [devCode, setDevCode] = useState<string | null>(null);
  const [signupToken, setSignupToken] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [company, setCompany] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [noAccount, setNoAccount] = useState(false);
  const [demoError, setDemoError] = useState<string | null>(null);
  const [busy, setBusy] = useState<null | "code" | "demo" | "verify" | "signup">(null);
  const [resendIn, setResendIn] = useState(0);
  const boxes = useRef<(HTMLInputElement | null)[]>([]);
  const qc = useQueryClient();
  const navigate = useNavigate();
  // The name typed when creating an account; asked for later only when it wasn't.
  const typedName = mode === "signup" ? `${first.trim()} ${last.trim()}`.trim() : "";
  // Already signed in (e.g. "Start free trial" on the website): straight to the dashboard.
  const me = useMe().data;
  useEffect(() => {
    if (me?.fully_authenticated) navigate(workspacePath(me), { replace: true });
  }, [me, navigate]);

  useEffect(() => {
    if (resendIn <= 0) return;
    const t = setTimeout(() => setResendIn((n) => n - 1), 1000);
    return () => clearTimeout(t);
  }, [resendIn]);

  function switchMode(m: Mode) {
    setMode(m);
    setError(null);
    setNoAccount(false);
    setDemoError(null);
  }

  async function sendCode(e?: FormEvent) {
    e?.preventDefault();
    setBusy("code");
    setError(null);
    setNoAccount(false);
    setDemoError(null);
    try {
      const r = await post<{ dev_code?: string }>("/api/auth/code", { email, intent: mode });
      setDevCode(r.dev_code ?? null);
      setDigits(Array(6).fill(""));
      setStep("code");
      setResendIn(30);
      setTimeout(() => boxes.current[0]?.focus(), 50);
    } catch (err) {
      // Sign in with an email that has no account: no code was sent; offer to create one.
      if (err instanceof ApiError && err.status === 404 && mode === "signin") setNoAccount(true);
      else setError((err as Error).message);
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
        setName(typedName);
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

  const title = step === "code" ? "Check your email" : step === "profile" ? "Create your workspace" : mode === "signup" ? "Create an account" : "Sign in";

  return (
    <div className="signin">
      <div className="signin-blobs" aria-hidden><span className="b1" /><span className="b2" /></div>
      <div className="signin-wrap">
        <img className="signin-logo" src="/brand/publishpdf-logo-full-color.svg" alt="PublishPDF" width="157" height="34" />
        <main className="signin-card">
          <header className="signin-band">
            <span className="band-dot d1" aria-hidden />
            <span className="band-dot d2" aria-hidden />
            <h1>{title}</h1>
          </header>
          <div className="signin-body">
            {step === "email" && (
              <form onSubmit={sendCode}>
                {mode === "signup" && (
                  <div className="signin-row">
                    <input className="pill" required autoFocus autoComplete="given-name" value={first} onChange={(e) => setFirst(e.target.value)} placeholder="First name" aria-label="First name" />
                    <input className="pill" required autoComplete="family-name" value={last} onChange={(e) => setLast(e.target.value)} placeholder="Last name" aria-label="Last name" />
                  </div>
                )}
                <input className="pill" type="email" required autoFocus={mode === "signin"} autoComplete="email" value={email} onChange={(e) => { setEmail(e.target.value); setNoAccount(false); }} placeholder="Work email" aria-label="Work email" />
                {noAccount && <p className="error" role="alert">There's no PublishPDF account for this email.{" "}
                  <button type="button" className="link" onClick={() => switchMode("signup")}>Create an account</button></p>}
                {error && <p className="error" role="alert">{error}</p>}
                <Button className="primary lg" disabled={busy !== null} busy={busy === "code"} busyLabel="Sending your code">{mode === "signup" ? "Create account" : "Sign in"}</Button>
                <p className="signin-switch">
                  {mode === "signup"
                    ? <>Have an account? <button type="button" className="link" onClick={() => switchMode("signin")}>Sign in here</button></>
                    : <>New to PublishPDF? <button type="button" className="link" onClick={() => switchMode("signup")}>Create an account</button></>}
                </p>
              </form>
            )}

            {step === "email" && (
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

            {step === "code" && (
              <form onSubmit={(e) => { e.preventDefault(); verify(digits.join("")); }}>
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

            {step === "profile" && (
              <form onSubmit={signup}>
                <p className="muted">{typedName ? "You're new here. Add your company, and you'll be the admin of its workspace." : "You're new here. Tell us who you are, and you'll be the admin of your company's workspace."}</p>
                {!typedName && <input className="pill" required autoFocus value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" placeholder="Your name" aria-label="Your name" />}
                <input className="pill" required autoFocus={!!typedName} value={company} onChange={(e) => setCompany(e.target.value)} autoComplete="organization" placeholder="Company name" aria-label="Company name" />
                {error && <p className="error" role="alert">{error}</p>}
                <Button className="primary lg" disabled={busy !== null} busy={busy === "signup"} busyLabel="Creating your workspace">Create workspace</Button>
              </form>
            )}
          </div>
        </main>
      </div>
    </div>
  );
}
