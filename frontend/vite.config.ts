import react from "@vitejs/plugin-react";
import { defineConfig, type Connect } from "vite";
import { PUBLIC_HOME } from "./src/paths";

// PUBLISHPDF_API lets a second dev stack (e.g. one on the local database) run beside the usual one.
const env = (globalThis as { process?: { env: Record<string, string | undefined> } }).process?.env ?? {};
const apiTarget = env.PUBLISHPDF_API ?? "http://127.0.0.1:8000";

// Mirror the public host's redirect for local builds and browser tests.
function redirectHome(server: { middlewares: Connect.Server }) {
  server.middlewares.use((req: Connect.IncomingMessage & { url?: string; method?: string }, res, next) => {
    const url = req.url ?? "";
    if (url.split("?")[0] !== "/" || (req.method !== "GET" && req.method !== "HEAD")) return next();
    res.writeHead(308, { Location: PUBLIC_HOME + url.slice(1) });
    res.end();
  });
}

export default defineConfig({
  plugins: [react(), { name: "public-home", configureServer: redirectHome, configurePreviewServer: redirectHome }],
  server: {
    port: 5173,
    proxy: {
      "/api": apiTarget,
      "/healthz": apiTarget,
      "/sites": apiTarget,
      "/robots.txt": { target: apiTarget, rewrite: () => "/platform/robots.txt" },
      "/sitemap.xml": { target: apiTarget, rewrite: () => "/platform/sitemap.xml" },
    },
  },
});
