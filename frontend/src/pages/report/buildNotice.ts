import { useEffect, useRef } from "react";
import { api, type VersionDetail } from "../../api";

/** What the upload pop-ups remembered about a build (UploadFlow.tsx rememberBuild): enough to
 *  follow it from any page of the app, and whether a browser notification was asked for. */
export interface RememberedBuild {
  started: number; seconds: number | null; notify: boolean;
  tenantId?: string; reportId?: string; name?: string; href?: string;
  /** set once the "ready" notification was shown (by the watcher or the report page) */
  told?: boolean;
}

const KEY = (versionId: string) => `ppdf:build:${versionId}`;
const KEEP_MS = 2 * 24 * 3600 * 1000;           // a build remembered longer than this is forgotten
const FOLLOW_MS = 12 * 3600 * 1000;             // a build started longer ago isn't announced any more

export function readBuild(versionId: string): RememberedBuild | null {
  try {
    const raw = localStorage.getItem(KEY(versionId));
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

function markTold(versionId: string) {
  const b = readBuild(versionId);
  if (!b) return;
  try { localStorage.setItem(KEY(versionId), JSON.stringify({ ...b, told: true })); } catch { /* storage off */ }
}

/** The builds this browser started that still want a notification, newest first. */
function waiting(): [string, RememberedBuild][] {
  const out: [string, RememberedBuild][] = [];
  try {
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i);
      if (!k?.startsWith("ppdf:build:")) continue;
      const id = k.slice("ppdf:build:".length);
      const b = readBuild(id);
      if (!b) continue;
      if (Date.now() - b.started > KEEP_MS) { localStorage.removeItem(k); continue; }
      if (b.notify && !b.told && b.tenantId && b.reportId && Date.now() - b.started < FOLLOW_MS) out.push([id, b]);
    }
  } catch { /* storage off: nothing to follow */ }
  return out.sort((a, b) => b[1].started - a[1].started);
}

/** Whether the person isn't looking at this page right now: another tab, a minimised window, or
 *  another app in front (a visible but unfocused window counts: they're doing something else). */
const away = () => document.hidden || !document.hasFocus();

function show(versionId: string, title: string, v: Pick<VersionDetail, "status" | "open_blocking">, href?: string) {
  if (typeof Notification === "undefined" || Notification.permission !== "granted") return;
  const open = v.open_blocking;
  const body = v.status === "failed" ? "The build failed. Open the report to try again."
    : open > 0 ? `Your web page is ready. ${open} figure${open === 1 ? " needs" : "s need"} your decision.`
    : "Your web page is ready to review and publish.";
  try {
    const n = new Notification(title, { body, tag: `ppdf-build-${versionId}` });
    n.onclick = () => {
      window.focus();
      if (href && !location.pathname.startsWith(href)) location.assign(href);
      n.close();
    };
    markTold(versionId);
  } catch { /* some browsers only allow notifications from a service worker: the email still comes */ }
}

/** A browser notification when a build finishes while this report is open but the person is
 *  elsewhere (another tab or app). Also after Apply changes, when the browser allows notifications. */
export function useBuildDoneNotice(v: VersionDetail | undefined, name: string) {
  const was = useRef<{ id: string; status: string } | null>(null);
  useEffect(() => {
    if (!v) return;
    const before = was.current;
    was.current = { id: v.id, status: v.status };
    if (!before || before.id !== v.id || before.status !== "processing" || v.status === "processing") return;
    const asked = readBuild(v.id);
    if (asked && (!asked.notify || asked.told)) return;
    if (!away()) { if (asked) markTold(v.id); return; }   // they're looking at it: the page itself says so
    show(v.id, name, v);
  }, [v, name]);
}

/** Follows the builds this browser started (with a notification asked for) from any page of
 *  the app, and shows the notification when one finishes, unless that report is on screen. */
export function useBuildWatcher() {
  useEffect(() => {
    let stop = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    async function tick() {
      const allowed = typeof Notification !== "undefined" && Notification.permission === "granted";
      const list = allowed ? waiting() : [];
      for (const [id, b] of list.slice(0, 5)) {
        try {
          const v = await api<VersionDetail>(`/api/tenants/${b.tenantId}/reports/${b.reportId}/versions/${id}`);
          if (stop || v.status === "processing" || readBuild(id)?.told) continue;
          const onIt = !!b.href && location.pathname.startsWith(b.href) && !away();
          if (onIt) markTold(id);                // the report page says it is ready
          else show(id, b.name ?? "Your report", v, b.href);
        } catch { /* signed out, or the report was deleted: try again later */ }
      }
      if (!stop) timer = setTimeout(tick, list.length ? 8000 : 30000);
    }
    timer = setTimeout(tick, 3000);
    return () => { stop = true; if (timer) clearTimeout(timer); };
  }, []);
}
