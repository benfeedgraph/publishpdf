import type { QueryClient } from "@tanstack/react-query";
import type { NavigateFunction } from "react-router-dom";
import { api, type Me } from "./api";
import { PUBLIC_HOME, workspacePath as reportsPath } from "./paths";

/** Where a signed-in person should land. */
export function workspacePath(me: Me): string {
  if (!me.fully_authenticated) return "/mfa";
  const first = me.tenants[0];
  if (first) return reportsPath(first.slug);
  if (me.user.is_platform_admin) return "/admin/tenants";
  return PUBLIC_HOME;
}

/** Where the home page sends a visitor who is signed in, or null to show the home page. */
export function homeRedirect(me: Me | null | undefined): string | null {
  if (!me?.fully_authenticated) return null;
  const path = workspacePath(me);
  return path === PUBLIC_HOME ? null : path;
}

/** Whether the app's first render at `pathname` is the prerendered landing page itself, so the
 *  app can take that HTML over in place: the home page, for a visitor not remembered as signed in. */
export function firstRenderIsLanding(pathname: string, remembered: Me | null | undefined): boolean {
  return (pathname === PUBLIC_HOME || pathname + "/" === PUBLIC_HOME) && !homeRedirect(remembered);
}

/** `signedIn` is the sign-in response: it already says who is signed in, so no second call. */
export async function enterApp(qc: QueryClient, navigate: NavigateFunction, signedIn?: { me?: Me | null }) {
  const me = signedIn?.me ?? await api<Me>("/api/auth/me");
  qc.setQueryData(["me"], me);
  navigate(workspacePath(me), { replace: true });
}
