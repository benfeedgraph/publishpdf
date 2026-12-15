import type { QueryClient } from "@tanstack/react-query";
import type { NavigateFunction } from "react-router-dom";
import { api, type Me } from "./api";
import { PUBLIC_HOME, workspacePath as reportsPath } from "./paths";

/** Where a signed-in person with no workspace makes one (the sign-in page's last step). */
export const CREATE_WORKSPACE = "/login";

/** Where a signed-in person should land. */
export function workspacePath(me: Me): string {
  if (!me.fully_authenticated) return "/mfa";
  const first = me.tenants[0];
  if (first) return reportsPath(first.slug);
  if (me.user.is_platform_admin) return "/admin/tenants";
  return CREATE_WORKSPACE;
}

/** Signed in, but belongs to no workspace (removed from a team, or the workspace was
 *  deleted): the sign-in page asks them to create one instead of sending them anywhere. */
export function needsWorkspace(me: Me | null | undefined): boolean {
  return !!me?.fully_authenticated && workspacePath(me) === CREATE_WORKSPACE;
}

/** Where the public pages' "Open dashboard" button leads a visitor who is signed in, or null
 *  for everyone else (they see Sign in). The website itself never forwards anyone: a signed-in
 *  visitor who goes back, or follows the logo, to the home page sees the home page. */
export function dashboardPath(me: Me | null | undefined): string | null {
  if (!me?.fully_authenticated) return null;
  return workspacePath(me);
}

/** Whether the app's first render is a prerendered public page it can take over in place: the
 *  English home page and /pricing, which everyone sees as they are (the top bar's signed-in buttons
 *  are drawn only after that first render, so it matches the prerendered HTML). */
export function firstRenderIsPrerendered(pathname: string): boolean {
  const home = pathname.endsWith("/") ? pathname : `${pathname}/`;
  return home === PUBLIC_HOME || pathname === "/pricing";
}

/** Where this browser notes its last sign-in: the guided tour is offered again after each one
 *  until it's finished or skipped (components/GettingStarted.tsx). */
export const TOUR_SIGNED_IN = "ppdf:tour:signed-in";

/** `signedIn` is the sign-in response: it already says who is signed in, so no second call. */
export async function enterApp(qc: QueryClient, navigate: NavigateFunction, signedIn?: { me?: Me | null }) {
  try { localStorage.setItem(TOUR_SIGNED_IN, String(Date.now())); } catch { /* the tour just waits */ }
  const me = signedIn?.me ?? await api<Me>("/api/auth/me");
  qc.setQueryData(["me"], me);
  navigate(workspacePath(me), { replace: true });
}
