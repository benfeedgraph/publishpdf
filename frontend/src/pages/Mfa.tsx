import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Navigate, useNavigate } from "react-router-dom";
import { post } from "../api";
import { useMe } from "../App";
import { enterApp, workspacePath } from "../enter";
import { Button, Loading } from "../components/Spinner";
import { RecoveryCodes } from "../components/TwoFactorParts";

export default function Mfa() {
  const me = useMe();
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [enrol, setEnrol] = useState<{ otpauth_uri: string; qr_svg: string } | null>(null);
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [starting, setStarting] = useState(false);
  const [useRecovery, setUseRecovery] = useState(false);
  const [codes, setCodes] = useState<string[] | null>(null);

  if (me.isPending) return <div className="center"><Loading /></div>;
  if (!me.data) return <Navigate to="/login" replace />;
  // Just set up: the recovery codes are shown before going on (the session is already verified).
  if (codes) {
    return (
      <main className="auth-main" style={{ minHeight: "100dvh" }}>
        <div className="auth-card">
          <h1>Two-factor is on</h1>
          <RecoveryCodes codes={codes} doneLabel="I've saved them, continue" onDone={() => enterApp(qc, navigate)} />
        </div>
      </main>
    );
  }
  if (me.data.fully_authenticated) return <Navigate to={workspacePath(me.data)} replace />;
  const enrolled = me.data.mfa.enrolled;

  async function start() {
    setError(null);
    setStarting(true);
    try {
      setEnrol(await post("/api/auth/mfa/enroll"));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setStarting(false);
    }
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      if (enrolled) {
        await post("/api/auth/mfa/verify", { code });
        await enterApp(qc, navigate);
      } else {
        const r = await post<{ recovery_codes: string[] }>("/api/auth/mfa/confirm", { code });
        setCodes(r.recovery_codes);
      }
    } catch (err) {
      const msg = (err as Error).message;
      setError(msg);
      setCode("");
      if (msg.startsWith("Too many")) {
        qc.clear();
        navigate("/login", { replace: true });
      }
    } finally {
      setBusy(false);
    }
  }

  const secret = enrol ? new URL(enrol.otpauth_uri).searchParams.get("secret") : null;

  return (
    <main className="auth-main" style={{ minHeight: "100dvh" }}>
    <div className="auth-card">
      <h1>Two-factor authentication</h1>
      {!enrolled && !enrol && (
        <>
          <p>
            Your role can approve and publish financial reports, so your account needs a second sign-in step. You'll need
            an authenticator app (Google Authenticator, Microsoft Authenticator, 1Password, etc.).
          </p>
          <Button className="primary" busy={starting} busyLabel="Setting up" onClick={start}>Set up two-factor</Button>
        </>
      )}
      {!enrolled && enrol && (
        <>
          <p>Scan this code with your authenticator app, then enter the 6-digit code it shows.</p>
          <div className="qr" dangerouslySetInnerHTML={{ __html: enrol.qr_svg }} />
          <p className="muted small">
            Can't scan? Enter this key manually: <code>{secret}</code>
          </p>
        </>
      )}
      {(enrolled || enrol) && (
        <form onSubmit={submit}>
          {enrolled && useRecovery ? (
            <label className="field">
              <span className="label">Recovery code</span>
              <input
                key="recovery"
                autoComplete="off"
                autoCapitalize="none"
                spellCheck={false}
                placeholder="xxxxx-xxxxx"
                required
                value={code}
                onChange={(e) => setCode(e.target.value)}
                autoFocus
              />
            </label>
          ) : (
            <label className="field">
              <span className="label">6-digit code{enrolled ? " from your authenticator app" : ""}</span>
              <input
                key="app"
                inputMode="numeric"
                autoComplete="one-time-code"
                pattern="[0-9 ]{6,7}"
                required
                value={code}
                onChange={(e) => setCode(e.target.value)}
                autoFocus
              />
            </label>
          )}
          {error && <p className="error">{error}</p>}
          <Button className="primary" busy={busy} busyLabel="Checking your code">Continue</Button>
          {enrolled && (
            <p className="small muted" style={{ marginTop: 16 }}>
              {useRecovery ? (
                <Button className="link" type="button" onClick={() => { setUseRecovery(false); setCode(""); setError(null); }}>
                  Use the authenticator app instead
                </Button>
              ) : (
                <>
                  Lost your phone or deleted the app?{" "}
                  <Button className="link" type="button" onClick={() => { setUseRecovery(true); setCode(""); setError(null); }}>
                    Use a recovery code
                  </Button>
                </>
              )}
              <br />
              No recovery codes either? Ask PublishPDF support to reset two-factor for your account.
            </p>
          )}
        </form>
      )}
      {error && !enrolled && !enrol && <p className="error">{error}</p>}
    </div>
    </main>
  );
}
