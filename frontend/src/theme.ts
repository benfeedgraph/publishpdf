/* Light and dark: the visitor's choice ("light", "dark", or "system" to follow the device),
 * remembered in this browser only, applied as <html data-theme="light|dark"> for the CSS
 * (theme-intelidex.css for the app, landing.css for the website).
 *
 * index.html sets data-theme with a tiny inline script before the first paint (so there is no
 * flash of the wrong theme); this module takes over from there, follows the device's setting
 * live while the choice is "system", and keeps other tabs in step.
 *
 * Nothing here touches window, document or localStorage when imported: the public pages are
 * prerendered with renderToString (entry-server.tsx), where none of them exist. */
import { useCallback, useSyncExternalStore } from "react";

export type ThemePref = "light" | "dark" | "system";
export type Theme = "light" | "dark";
export const THEME_KEY = "ppdf:theme";
const DARK_QUERY = "(prefers-color-scheme: dark)";

type State = { pref: ThemePref; theme: Theme; systemDark: boolean };
/** What the server renders, and what the first client render must match while hydrating. */
const SERVER_STATE: State = { pref: "system", theme: "light", systemDark: false };

const isPref = (v: unknown): v is ThemePref => v === "light" || v === "dark" || v === "system";
export const resolveTheme = (pref: ThemePref, systemDark: boolean): Theme =>
  pref === "system" ? (systemDark ? "dark" : "light") : pref;

/** The next choice for the one-button toggle. From "system" it always flips what is on screen,
 *  then pins the device's own look, then goes back to following the device. */
export function nextPref(pref: ThemePref, systemDark: boolean): ThemePref {
  const same: Theme = systemDark ? "dark" : "light";
  if (pref === "system") return same === "dark" ? "light" : "dark";
  return pref === same ? "system" : same;
}

const inBrowser = () => typeof window !== "undefined" && typeof document !== "undefined";

function readPref(): ThemePref {
  try {
    const v = window.localStorage.getItem(THEME_KEY);
    return isPref(v) ? v : "system";
  } catch {
    return "system"; // storage blocked (private mode, embedded frame)
  }
}
function writePref(pref: ThemePref) {
  try {
    if (pref === "system") window.localStorage.removeItem(THEME_KEY);
    else window.localStorage.setItem(THEME_KEY, pref);
  } catch { /* storage blocked: the choice lasts for this page only */ }
}
function media(): MediaQueryList | null {
  return typeof window.matchMedia === "function" ? window.matchMedia(DARK_QUERY) : null;
}

let state: State | null = null;
const listeners = new Set<() => void>();

function compute(pref: ThemePref): State {
  const systemDark = media()?.matches ?? false;
  return { pref, systemDark, theme: resolveTheme(pref, systemDark) };
}
function apply(s: State) {
  const root = document.documentElement;
  if (root.dataset.theme !== s.theme) root.dataset.theme = s.theme;
  root.style.colorScheme = s.theme;
}
function update(next: State) {
  const prev = state;
  state = next;
  apply(next);
  if (!prev || prev.pref !== next.pref || prev.theme !== next.theme || prev.systemDark !== next.systemDark) listeners.forEach((l) => l());
}

let started = false;
/** Apply the stored choice and start following the device and other tabs. Safe to call more
 *  than once; does nothing outside a browser. main.tsx calls it at startup. */
export function initTheme() {
  if (!inBrowser() || started) return;
  started = true;
  update(compute(readPref()));
  const mq = media();
  const onSystem = () => update(compute(state?.pref ?? readPref()));
  if (mq) {
    const legacy = mq as unknown as { addEventListener?: unknown; addListener: (l: () => void) => void };
    if (typeof legacy.addEventListener === "function") mq.addEventListener("change", onSystem);
    else legacy.addListener(onSystem); // Safari < 14
  }
  window.addEventListener("storage", (e) => { if (e.key === THEME_KEY || e.key === null) update(compute(readPref())); });
}

export function setThemePref(pref: ThemePref) {
  if (!inBrowser()) return;
  initTheme();
  writePref(pref);
  update(compute(pref));
}

function subscribe(listener: () => void) {
  initTheme();
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}
function getSnapshot(): State {
  if (!state) initTheme();
  return state ?? SERVER_STATE;
}
const getServerSnapshot = () => SERVER_STATE;

/** The visitor's choice, what is on screen, and a setter. Renders as "system"/"light" on the
 *  server and during hydration, then updates to the stored choice. */
export function useTheme() {
  const s = useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot);
  const setPref = useCallback((p: ThemePref) => setThemePref(p), []);
  return { pref: s.pref, theme: s.theme, systemDark: s.systemDark, setPref };
}
