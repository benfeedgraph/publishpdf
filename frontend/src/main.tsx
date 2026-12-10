import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { ApiError } from "./api";
import App from "./App";
import { firstRenderIsPrerendered } from "./enter";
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
// The English home page (/en-us/) and /pricing arrive prerendered: attach to that HTML instead of redrawing it.
// Any other first render replaces the prerendered HTML (React never removes HTML it didn't
// attach to, so it would stay on screen with the app drawn below it).
if (root.hasChildNodes() && firstRenderIsPrerendered(window.location.pathname)) ReactDOM.hydrateRoot(root, app);
else ReactDOM.createRoot(root).render(app);
