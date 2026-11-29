/* PhotoRank service worker — offline app shell only.
 *
 * Privacy rule (SPECS §7): the scoring API is NEVER cached. We bypass anything
 * on the job-joseph.com host and never touch non-GET requests, so /rank uploads
 * and responses never enter the cache. Only the static shell (HTML, hashed
 * JS/CSS, icons, fonts) is cached, which lets the upload screen open offline.
 */

// v2: v1 could have saved an API response as the offline shell (below).
const CACHE = "photorank-shell-v2";
const SHELL = [
  "/",
  "/index.html",
  "/manifest.webmanifest",
  "/icons/icon-192.png",
  "/icons/icon-512.png",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(CACHE)
      .then((c) => c.addAll(SHELL))
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))),
      )
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;

  // Never intercept uploads / non-GET — POST /rank must always hit the network.
  if (req.method !== "GET") return;

  // A request that asked not to be cached must see the network, never this
  // cache: the app's new-build check fetches "/" this way (src/lib/freshness.js),
  // and a cached shell would tell it the old build is still current.
  if (req.cache === "no-store") return;

  const url = new URL(req.url);

  // Never touch blob:/data: requests. Object URLs (image previews, the
  // "Save winner" download) belong to the document's blob store and are not
  // resolvable from the worker — intercepting them breaks the fetch, which is
  // why previews showed as placeholders and Save did nothing in the browser.
  if (url.protocol !== "http:" && url.protocol !== "https:") return;

  // Never cache the scoring API.
  if (url.hostname.endsWith("job-joseph.com")) return;

  // Never handle an API path, on any host, even when it is opened as a page
  // (typing /shoot/limits in the address bar): the network answers it, or
  // the browser says it is offline. It is never the app shell.
  if (isApiPath(url.pathname)) return;

  // Navigations: network-first, fall back to the cached shell when offline.
  if (req.mode === "navigate") {
    event.respondWith(
      fetch(req)
        .then((res) => {
          // Only a real page becomes the offline shell: never an error, a
          // redirect, or JSON.
          if (res.ok && (res.headers.get("content-type") ?? "").includes("text/html")) {
            const copy = res.clone();
            caches.open(CACHE).then((c) => c.put("/index.html", copy));
          }
          return res;
        })
        .catch(() =>
          caches.match("/index.html").then((r) => r || caches.match("/")),
        ),
    );
    return;
  }

  // Same-origin static assets: stale-while-revalidate.
  if (url.origin === self.location.origin) {
    event.respondWith(
      caches.match(req).then((cached) => {
        const network = fetch(req)
          .then((res) => {
            if (res && res.status === 200) {
              const copy = res.clone();
              caches.open(CACHE).then((c) => c.put(req, copy));
            }
            return res;
          })
          .catch(() => cached);
        return cached || network;
      }),
    );
    return;
  }

  // Cross-origin (Google Fonts): cache-first, opportunistic.
  event.respondWith(
    caches.match(req).then(
      (cached) =>
        cached ||
        fetch(req)
          .then((res) => {
            if (res && (res.status === 200 || res.type === "opaque")) {
              const copy = res.clone();
              caches.open(CACHE).then((c) => c.put(req, copy));
            }
            return res;
          })
          .catch(() => cached),
    ),
  );
});

// The API's routes (api/main.py, api/shoot.py, SPECS §6).
function isApiPath(path) {
  return path === "/rank" || path === "/health" || path === "/robots.txt" || path.startsWith("/shoot/");
}
