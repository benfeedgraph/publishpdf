/* The dashboard has one look: PublishPDF's original colours ("classic"). The early script in
 * index.html sets it before first paint; this keeps it set once the app has started. */
export function bootTheme() {
  if (typeof document === "undefined") return;
  document.documentElement.dataset.theme = "classic";
}
