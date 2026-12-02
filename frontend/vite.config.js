import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The PWA ships from frontend/. The service worker and manifest live in
// public/ so they are copied to the build root unhashed — a service worker
// must be served from a stable path at the site root to control the scope.
export default defineConfig({
  plugins: [react()],
  server: {
    host: true,
    port: 5173,
  },
  build: {
    outDir: "dist",
    sourcemap: false,
    // Two pages: the app, and the pick test (picktest.html, reached from Full
    // shoot's Debug; remove it once the pick design is settled). The app's
    // entry stays "index", which lib/freshness.js looks for.
    rollupOptions: {
      input: {
        index: fileURLToPath(new URL("./index.html", import.meta.url)),
        picktest: fileURLToPath(new URL("./picktest.html", import.meta.url)),
      },
    },
  },
});
