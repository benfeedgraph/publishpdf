/* Theme switch: "classic" is today's PublishPDF look (lavender / brand tokens) with the new
 * layouts; "folio" is the desk-and-sheet look. Layouts are shared. Dev toggle: ?theme=classic|folio
 * (saved in this browser). A small inline script in index.html applies the choice before paint. */
export type Theme = "classic" | "folio";
const KEY = "ppdf:theme";

export function readTheme(): Theme {
  if (typeof window === "undefined") return "classic";
  try {
    const q = new URLSearchParams(window.location.search).get("theme");
    if (q === "classic" || q === "folio") {
      try { window.localStorage.setItem(KEY, q); } catch { /* private mode */ }
      return q;
    }
    const stored = window.localStorage.getItem(KEY);
    if (stored === "classic" || stored === "folio") return stored;
  } catch { /* private mode or SSR */ }
  return "classic";
}

export function applyTheme(theme: Theme) {
  if (typeof document === "undefined") return;
  document.documentElement.dataset.theme = theme;
}

/** Call once on boot, and whenever ?theme= is used later in the visit. */
export function bootTheme() {
  applyTheme(readTheme());
}
