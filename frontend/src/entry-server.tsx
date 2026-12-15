/* Build-time render of the public pages (the landing page, /pricing and the policy pages) to static HTML (see scripts/prerender.mjs).
 * The browser then hydrates the same markup, so the page is complete before any
 * JavaScript runs — instant for visitors, fully readable for crawlers. */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderToString } from "react-dom/server";
import { StaticRouter } from "react-router-dom/server";
import { legalPageAt } from "./legal";
import Landing from "./pages/Landing";
import Legal from "./pages/Legal";
import Pricing from "./pages/Pricing";

export { LEGAL_PAGES } from "./legal";
export { PUBLIC_HOME } from "./paths";

export function render(url: string): string {
  const legal = legalPageAt(url);
  const client = new QueryClient({ defaultOptions: { queries: { enabled: false } } });
  return renderToString(
    <QueryClientProvider client={client}>
      <StaticRouter location={url}>
        {legal ? <Legal page={legal.key} /> : url === "/pricing" ? <Pricing /> : <Landing />}
      </StaticRouter>
    </QueryClientProvider>,
  );
}
