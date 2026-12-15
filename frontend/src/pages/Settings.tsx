import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, post, put, useTenantRole } from "../api";
import { useMe } from "../App";
import { Button } from "../components/Spinner";
import { ConfirmChange, RecoveryCodes } from "../components/TwoFactorParts";
import { useTenantId, useWorkspaceSlug } from "../workspace";
import { workspacePath } from "../paths";

interface S { disclaimer: string | null; effective_disclaimer: string | null; robots_policy: string; llm_assist_enabled: boolean }

const ROBOTS: [string, string, string][] = [
  ["allow_all", "Allow all crawlers (recommended)", "Search engines and AI assistants can read and learn from your reports."],
  ["search_and_answer", "Search and AI answers only", "Blocks AI training crawlers (GPTBot, ClaudeBot, CCBot, Google-Extended…) but allows search and assistants answering questions."],
  ["block_ai", "Block AI crawlers", "Only regular search engines. AI assistants won't read your pages directly."],
];

export default function Settings() {
  const tenantId = useTenantId();
  const ws = useWorkspaceSlug();
  const me = useMe().data;
  const { isAdmin } = useTenantRole(me, tenantId);
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["settings", tenantId], queryFn: () => api<S>(`/api/tenants/${tenantId}/settings`) });
  const [disc, setDisc] = useState("");
  const [robots, setRobots] = useState("allow_all");
  const [llm, setLlm] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  useEffect(() => { if (q.data) { setDisc(q.data.disclaimer ?? ""); setRobots(q.data.robots_policy); setLlm(q.data.llm_assist_enabled); } }, [q.data]);
  const save = useMutation({
    mutationFn: () => put(`/api/tenants/${tenantId}/settings`, { disclaimer: disc, robots_policy: robots, llm_assist_enabled: llm }),
    onSuccess: () => { setMsg("Saved."); qc.invalidateQueries({ queryKey: ["settings", tenantId] }); },
    onError: (e: Error) => setMsg(e.message),
  });
  if (q.isError) return <p className="error">{q.error.message}</p>;
  if (!q.data) return <><h1>Settings</h1><div className="sk sk-block" /></>;
  function submit(e: FormEvent) { e.preventDefault(); save.mutate(); }
  return (
    <>
      <h1>Settings</h1>
      <form className="stack" onSubmit={submit}>
        <div className="card">
          <h2>Disclaimer</h2>
          <p className="muted small">Shown on every published page, stating that the PDF filing is the official document. Plain text; blank lines make paragraphs, **bold** and [links](https://…) are allowed.</p>
          <textarea rows={5} value={disc} disabled={!isAdmin} onChange={(e) => setDisc(e.target.value)} aria-label="Disclaimer" />
          {!disc && <p className="small muted">No disclaimer set. Pages show only “The PDF filing is the official document.”</p>}
        </div>
        <div className="card">
          <h2>AI and search crawlers</h2>
          {ROBOTS.map(([k, l, d]) => (
            <label key={k} className="radio"><input type="radio" name="robots" checked={robots === k} disabled={!isAdmin} onChange={() => setRobots(k)} /> <span><strong>{l}</strong><br /><span className="muted small">{d}</span></span></label>
          ))}
          <p className="muted small">Preview addresses are always blocked from indexing, whatever you choose here.</p>
        </div>
        <div className="card">
          <h2>AI and your pages</h2>
          <p className="muted small" style={{ marginTop: 0 }}>
            You choose how much AI each PDF uses when you upload it: AI just for layout, or AI throughout, each with the most of
            your monthly pages it can use shown first. Your plan, its limits, added pages and their history are on{" "}
            <Link to={workspacePath(ws, "usage")}>Usage</Link>; payments and billing details are on{" "}
            <Link to={workspacePath(ws, "billing")}>Billing</Link>.
          </p>
        </div>
        {isAdmin && <div><Button className="primary" busy={save.isPending} busyLabel="Saving settings">Save settings</Button> {msg && <span className="small" role="status">{msg}</span>}</div>}
      </form>
      <TwoFactor />
    </>
  );
}

function TwoFactor() {
  const me = useMe();
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [enrol, setEnrol] = useState<{ otpauth_uri: string; qr_svg: string } | null>(null);
  const [code, setCode] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState<null | "enrol" | "confirm">(null);
  const [codes, setCodes] = useState<string[] | null>(null);
  const [change, setChange] = useState<null | "disable" | "codes">(null);
  if (!me.data) return null;
  const on = me.data.mfa.enrolled;
  const left = me.data.mfa.recovery_codes_left ?? 0;
  const email = me.data.user.email;
  const refresh = () => qc.invalidateQueries({ queryKey: ["me"] });

  async function confirmChange(c: string, via: "app" | "email") {
    try {
      if (change === "disable") {
        await post("/api/auth/mfa/disable", { code: c, via });
        setMsg("Two-factor is off. You'll sign in with the code we email you.");
      } else {
        const r = await post<{ recovery_codes: string[] }>("/api/auth/mfa/recovery-codes", { code: c, via });
        setCodes(r.recovery_codes);
        setMsg(null);
      }
      setChange(null);
      await refresh();
    } catch (e) {
      if ((e as Error).message.startsWith("Too many incorrect")) {     // the session was signed out
        qc.clear();
        navigate("/login", { replace: true });
      }
      throw e;
    }
  }

  return (
    <div className="card" style={{ marginTop: 16 }}>
      <h2>Two-factor sign-in (optional)</h2>
      {codes ? <RecoveryCodes codes={codes} onDone={() => { setCodes(null); setMsg("Two-factor is on."); }} /> : on ? (
        <>
          <p className="ok-text">On. You'll be asked for a code from your authenticator app each time you sign in.</p>
          <p className={`small ${left === 0 ? "error" : "muted"}`}>
            {left === 0
              ? "You have no recovery codes. Get some now, so you can still sign in if you lose your phone."
              : `${left} recovery code${left === 1 ? "" : "s"} left, for signing in without your phone.`}
          </p>
          {change ? (
            <ConfirmChange
              key={change}
              email={email}
              intro={change === "disable"
                ? "To turn off two-factor, confirm it's you. You'll then sign in with the code we email you only."
                : "To get new recovery codes, confirm it's you. Your old recovery codes will stop working."}
              submitLabel={change === "disable" ? "Turn off two-factor" : "Get new codes"}
              busyLabel={change === "disable" ? "Turning off two-factor" : "Making new codes"}
              danger={change === "disable"}
              onConfirm={confirmChange}
              onCancel={() => setChange(null)}
            />
          ) : (
            <div className="btn-row">
              <Button className="secondary" onClick={() => { setMsg(null); setChange("codes"); }}>
                {left === 0 ? "Get recovery codes" : "Get new recovery codes"}
              </Button>
              <Button className="secondary danger" onClick={() => { setMsg(null); setChange("disable"); }}>Turn off two-factor</Button>
            </div>
          )}
        </>
      ) : (
        <>
          <p className="muted small">Add a second step with an authenticator app (Google Authenticator, 1Password…) on top of the email code.</p>
          {!enrol && <Button className="secondary" busy={busy === "enrol"} busyLabel="Setting up" onClick={async () => { setBusy("enrol"); setMsg(null); try { setEnrol(await post("/api/auth/mfa/enroll")); } catch (e) { setMsg((e as Error).message); } finally { setBusy(null); } }}>Set up two-factor</Button>}
          {enrol && (
            <form className="stack" onSubmit={async (e) => {
              e.preventDefault();
              setBusy("confirm");
              try {
                const r = await post<{ recovery_codes: string[] }>("/api/auth/mfa/confirm", { code });
                setEnrol(null);
                setCode("");
                setMsg(null);
                setCodes(r.recovery_codes);
                await refresh();
              }
              catch (err) { setMsg((err as Error).message); }
              finally { setBusy(null); }
            }}>
              <div className="qr" dangerouslySetInnerHTML={{ __html: enrol.qr_svg }} />
              <label className="field" style={{ maxWidth: 220 }}><span className="label">6-digit code from the app</span><input inputMode="numeric" required value={code} onChange={(e) => setCode(e.target.value)} /></label>
              <div><Button className="primary" busy={busy === "confirm"} busyLabel="Turning on two-factor">Turn on</Button></div>
            </form>
          )}
        </>
      )}
      {msg && <p className="small" role="status">{msg}</p>}
    </div>
  );
}
