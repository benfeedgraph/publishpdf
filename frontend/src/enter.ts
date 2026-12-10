import type { QueryClient } from "@tanstack/react-query";
import type { NavigateFunction } from "react-router-dom";
import { api, type Me } from "./api";
import { workspacePath as reportsPath } from "./paths";

/** Where a signed-in person should land. The public homepage stays at `/`. */
export function workspacePath(me: Me): string {
  if (!me.fully_authenticated) return "/mfa";
  const first = me.tenants[0];
  if (first) return reportsPath(first.slug);
  if (me.user.is_platform_admin) return "/admin/tenants";
  return "/";
}

/** Where the home page sends a visitor who is signed in, or null to show the home page. */
export function homeRedirect(me: Me | null | undefined): string | null {
  if (!me?.fully_authenticated) return null;
  const path = workspacePath(me);
  return path === "/" ? null : path;
}

/** Whether the app's first render at `pathname` is the prerendered landing page itself, so the
 *  app can take that HTML over in place: the home page, for a visitor not remembered as signed in. */
export function firstRenderIsLanding(pathname: string, remembered: Me | null | undefined): boolean {
  return pathname === "/" && !homeRedirect(remembered);
}

/** Whether the app's first render is a prerendered public page it can take over in place: the
 *  landing page (as firstRenderIsLanding says), or /pricing, which everyone sees as it is. */
export function firstRenderIsPrerendered(pathname: string, remembered: Me | null | undefined): boolean {
  return firstRenderIsLanding(pathname, remembered) || pathname === "/pricing";
}

/** `signedIn` is the sign-in response: it already says who is signed in, so no second call. */
export async function enterApp(qc: QueryClient, navigate: NavigateFunction, signedIn?: { me?: Me | null }) {
  const me = signedIn?.me ?? await api<Me>("/api/auth/me");
  qc.setQueryData(["me"], me);
  navigate(workspacePath(me), { replace: true });
}
