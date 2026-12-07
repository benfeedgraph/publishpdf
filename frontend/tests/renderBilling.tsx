/* Server-renders the Usage and Billing pages with the answers their API calls would give, for
 * tests/billing.test.mjs (loaded through Vite, which compiles the TSX). No network. */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderToString } from "react-dom/server";
import { Route, Routes } from "react-router-dom";
import { StaticRouter } from "react-router-dom/server";
import { PayMethodChooser } from "../src/components/PayMethodChooser";
import Billing from "../src/pages/Billing";
import UsagePage from "../src/pages/UsagePage";

/** The "Choose how to pay" list on its own (it opens inside the Buy credits and Plans dialogs). */
export function renderChooser(): string {
  return renderToString(<PayMethodChooser value="razorpay" onChange={() => undefined} />);
}

export function render(url: string, data: Record<string, unknown>): string {
  const client = new QueryClient({ defaultOptions: { queries: { enabled: false, retry: false } } });
  for (const [key, value] of Object.entries(data)) client.setQueryData(JSON.parse(key), value);
  return renderToString(
    <QueryClientProvider client={client}>
      <StaticRouter location={url}>
        <Routes>
          <Route path="/t/:tenantId/usage" element={<UsagePage />} />
          <Route path="/t/:tenantId/billing" element={<Billing />} />
        </Routes>
      </StaticRouter>
    </QueryClientProvider>,
  );
}
