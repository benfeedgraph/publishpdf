import { useEffect, useRef } from "react";
import type { VersionDetail } from "../../api";

/** A browser notification when a build finishes while this report is open in a background tab
 *  (the email covers a closed one). Asked for in the upload's last pop-up; also shown after
 *  Apply changes when the browser already allows notifications. */
export function useBuildDoneNotice(v: VersionDetail | undefined, name: string) {
  const was = useRef<{ id: string; status: string } | null>(null);
  useEffect(() => {
    if (!v) return;
    const before = was.current;
    was.current = { id: v.id, status: v.status };
    if (!before || before.id !== v.id || before.status !== "processing" || v.status === "processing") return;
    if (typeof Notification === "undefined" || Notification.permission !== "granted") return;
    const asked = readBuild(v.id);
    if (asked && !asked.notify) return;
    if (!document.hidden) return;                 // they're looking at it: the page itself says so
    const open = v.open_blocking;
    const body = v.status === "failed" ? "The build failed. Open the report to try again."
      : open > 0 ? `Ready. ${open} figure${open === 1 ? " needs" : "s need"} your decision.`
      : "Ready to review and publish.";
    try {
      const n = new Notification(name, { body, tag: `ppdf-build-${v.id}` });
      n.onclick = () => { window.focus(); n.close(); };
    } catch { /* some browsers only allow notifications from a service worker: the email still comes */ }
  }, [v, name]);
}

/** What the upload pop-ups remembered about this build (UploadFlow.tsx rememberBuild). */
export function readBuild(versionId: string): { started: number; seconds: number | null; notify: boolean } | null {
  try {
    const raw = localStorage.getItem(`ppdf:build:${versionId}`);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}
