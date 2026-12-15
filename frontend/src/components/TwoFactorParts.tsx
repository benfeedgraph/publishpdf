import { useState, type FormEvent } from "react";
import { post } from "../api";
import { Button } from "./Spinner";

/** The recovery codes, shown once (right after two-factor is turned on, or replaced). */
export function RecoveryCodes({ codes, onDone, doneLabel = "I've saved them" }:
  { codes: string[]; onDone: () => void; doneLabel?: string }) {
  const [copied, setCopied] = useState(false);
  const text = codes.join("\n");
  function download() {
    const url = URL.createObjectURL(new Blob([
      "PublishPDF two-factor recovery codes\n",
      "Each code works once, in place of a code from your authenticator app.\n\n",
      text, "\n",
    ], { type: "text/plain" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = "publishpdf-recovery-codes.txt";
    a.click();
    URL.revokeObjectURL(url);
  }
  return (
    <div className="stack" style={{ gap: 12 }}>
      <div>
        <p style={{ margin: 0 }}><strong>Save your recovery codes</strong></p>
        <p className="muted small" style={{ margin: "4px 0 0" }}>
          If you lose your phone or delete the authenticator app, enter one of these instead of the 6-digit code. Each code
          works once. Keep them somewhere safe, like your password manager. You won't see them again.
        </p>
      </div>
      <ul className="recovery-codes" aria-label="Recovery codes">
        {codes.map((c) => <li key={c}><code>{c}</code></li>)}
      </ul>
      <div className="btn-row">
        <Button className="secondary" type="button" onClick={async () => {
          try { await navigator.clipboard.writeText(text); setCopied(true); } catch { setCopied(false); }
        }}>{copied ? "Copied" : "Copy codes"}</Button>
        <Button className="secondary" type="button" onClick={download}>Download</Button>
        <Button className="primary" type="button" onClick={onDone}>{doneLabel}</Button>
      </div>
    </div>
  );
}

/** Confirm a two-factor change with a fresh code: from the app (or a recovery code), or one we
 *  email, for someone who no longer has the app. */
export function ConfirmChange({ email, intro, submitLabel, busyLabel, danger = false, onConfirm, onCancel }: {
  email: string;
  intro: string;
  submitLabel: string;
  busyLabel: string;
  danger?: boolean;
  onConfirm: (code: string, via: "app" | "email") => Promise<void>;
  onCancel: () => void;
}) {
  const [via, setVia] = useState<"app" | "email">("app");
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState<null | "send" | "confirm">(null);
  const [error, setError] = useState<string | null>(null);
  const [sent, setSent] = useState<string | null>(null);

  async function sendEmail() {
    setBusy("send");
    setError(null);
    try {
      const r = await post<{ message: string; dev_code?: string }>("/api/auth/mfa/email-code");
      setVia("email");
      setCode(r.dev_code ?? "");
      setSent(r.message);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy("confirm");
    setError(null);
    try {
      await onConfirm(code.trim(), via);
    } catch (err) {
      setError((err as Error).message);
      setCode("");
    } finally {
      setBusy(null);
    }
  }

  return (
    <form className="stack" style={{ gap: 10 }} onSubmit={submit}>
      <p className="small" style={{ margin: 0 }}>{intro}</p>
      {via === "app" ? (
        <>
          <label className="field" style={{ maxWidth: 320, marginBottom: 0 }}>
            <span className="label">Code from your authenticator app, or a recovery code</span>
            <input autoComplete="one-time-code" required value={code} onChange={(e) => setCode(e.target.value)} autoFocus />
          </label>
          <p className="small" style={{ margin: 0 }}>
            No longer have the app?{" "}
            <Button className="link" type="button" busy={busy === "send"} busyLabel="Sending a code" onClick={sendEmail}>
              Email a code to {email}
            </Button>
          </p>
        </>
      ) : (
        <>
          {sent && <p className="small muted" role="status" style={{ margin: 0 }}>{sent}</p>}
          <label className="field" style={{ maxWidth: 220, marginBottom: 0 }}>
            <span className="label">6-digit code from the email</span>
            <input inputMode="numeric" autoComplete="one-time-code" required value={code} onChange={(e) => setCode(e.target.value)} autoFocus />
          </label>
          <p className="small" style={{ margin: 0 }}>
            <Button className="link" type="button" busy={busy === "send"} busyLabel="Sending a code" onClick={sendEmail}>Send another code</Button>
            {" · "}
            <Button className="link" type="button" onClick={() => { setVia("app"); setCode(""); setSent(null); }}>Use the authenticator app instead</Button>
          </p>
        </>
      )}
      {error && <p className="error small" role="alert" style={{ margin: 0 }}>{error}</p>}
      <div className="btn-row">
        <Button className={danger ? "secondary danger" : "primary"} busy={busy === "confirm"} busyLabel={busyLabel}>{submitLabel}</Button>
        <Button className="secondary" type="button" onClick={onCancel}>Cancel</Button>
      </div>
    </form>
  );
}
