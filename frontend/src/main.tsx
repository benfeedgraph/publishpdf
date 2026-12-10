import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { ApiError } from "./api";
import App from "./App";
import { firstRenderIsLanding } from "./enter";
import { cachedMe } from "./session";
import { bootTheme } from "./theme";
import "./brand/brand-tokens.css";
import "./styles.css";
import "./theme-lavender.css";
import "./ux-b.css";
import "./billing.css";
import "./theme-folio.css";
import "./onboarding/onboarding.css";
import "./theme-classic.css";

bootTheme();

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: (count, err) => !(err instanceof ApiError && err.status < 500) && count < 2,
      refetchOnWindowFocus: false,
    },
  },
});

const app = (
  <React.StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <App />
      </BrowserRouter>
    </QueryClientProvider>
  </React.StrictMode>
);
const root = document.getElementById("root")!;
// The landing page arrives prerendered: attach to that HTML instead of redrawing it, but only
// when the first render is that same page. A visitor remembered as signed in is forwarded to
// their workspace on that first render, and React never removes prerendered HTML it didn't
// attach to, so the landing page would stay on screen with the dashboard drawn below it.
// A fresh render replaces the prerendered HTML instead.
if (root.hasChildNodes() && firstRenderIsLanding(window.location.pathname, cachedMe())) ReactDOM.hydrateRoot(root, app);
else ReactDOM.createRoot(root).render(app);
