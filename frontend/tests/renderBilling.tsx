/* Server-renders the Usage and Billing pages with the answers their API calls would give, for
 * tests/billing.test.mjs (loaded through Vite, which compiles the TSX). No network. */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderToString } from "react-dom/server";
import { Route, Routes } from "react-router-dom";
import { StaticRouter } from "react-router-dom/server";
import Billing from "../src/pages/Billing";
import { ChangePlanCard, type PlanState } from "../src/pages/Credits";
import UsagePage from "../src/pages/UsagePage";

/** The plan cards on their own (Plans page, the plans and upgrade dialogs). */
export function renderPlans(plan: PlanState, isAdmin = true): string {
  const client = new QueryClient({ defaultOptions: { queries: { enabled: false, retry: false } } });
  return renderToString(<QueryClientProvider client={client}><ChangePlanCard tenantId="t" data={plan} isAdmin={isAdmin} /></QueryClientProvider>);
}

export function render(url: string, data: Record<string, unknown>): string {
  const client = new QueryClient({ defaultOptions: { queries: { enabled: false, retry: false } } });
  for (const [key, value] of Object.entries(data)) client.setQueryData(JSON.parse(key), value);
  return renderToString(
    <QueryClientProvider client={client}>
      <StaticRouter location={url}>
        <Routes>
          <Route path="/:ws/usage" element={<UsagePage />} />
          <Route path="/:ws/billing" element={<Billing />} />
        </Routes>
      </StaticRouter>
    </QueryClientProvider>,
  );
}
