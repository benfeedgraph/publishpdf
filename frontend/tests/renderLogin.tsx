/* Server-renders the /login page at a given address, for tests/signup-links.test.mjs (loaded
 * through Vite, which compiles the TSX). Nobody is signed in; no network. */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderToString } from "react-dom/server";
import { StaticRouter } from "react-router-dom/server";
import Login from "../src/pages/Login";

export function render(url: string): string {
  const client = new QueryClient({ defaultOptions: { queries: { enabled: false, retry: false } } });
  return renderToString(
    <QueryClientProvider client={client}>
      <StaticRouter location={url}>
        <Login />
      </StaticRouter>
    </QueryClientProvider>,
  );
}
