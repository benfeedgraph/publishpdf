/* Build-time render of the public pages (the landing page and /pricing) to static HTML (see scripts/prerender.mjs).
 * The browser then hydrates the same markup, so the page is complete before any
 * JavaScript runs — instant for visitors, fully readable for crawlers. */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderToString } from "react-dom/server";
import { StaticRouter } from "react-router-dom/server";
import Landing from "./pages/Landing";
import Pricing from "./pages/Pricing";

export { PUBLIC_HOME } from "./paths";

export function render(url: string): string {
  const client = new QueryClient({ defaultOptions: { queries: { enabled: false } } });
  return renderToString(
    <QueryClientProvider client={client}>
      <StaticRouter location={url}>
        {url === "/pricing" ? <Pricing /> : <Landing />}
      </StaticRouter>
    </QueryClientProvider>,
  );
}
