import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import React, { useEffect } from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter, useLocation, useNavigationType } from "react-router-dom";
import { ApiError } from "./api";
import App from "./App";
import { firstRenderIsPrerendered } from "./enter";
import "./brand/brand-tokens.css";
import "./styles.css";
import "./ux-b.css";
import "./billing.css";
import "./theme-intelidex.css";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: (count, err) => !(err instanceof ApiError && err.status < 500) && count < 2,
      refetchOnWindowFocus: false,
    },
  },
});

/** A link to another page opens it at the top (or at its #section), like a full page load
 *  would: the browser keeps the scroll position across in-app navigation, so "Pricing" clicked
 *  far down the long home page opened /pricing at its bottom. Back and forward keep the
 *  browser's own scroll restoration, and a change of ?query alone (a tab, an item) stays put. */
function ScrollToTop() {
  const { pathname, hash } = useLocation();
  const how = useNavigationType();
  useEffect(() => {
    if (how === "POP") return;
    const target = hash ? document.getElementById(decodeURIComponent(hash.slice(1))) : null;
    if (target) target.scrollIntoView();
    else window.scrollTo(0, 0);
  }, [pathname]); // eslint-disable-line react-hooks/exhaustive-deps
  return null;
}

const app = (
  <React.StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <ScrollToTop />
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
