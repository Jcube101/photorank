// Headless-Chromium driver for tests/test_pwa_install.py.
//
// Reads {url, cookie: {name, value}, profileDir} as JSON on stdin. The page is
// served behind a gate that, like Cloudflare Access, answers any request
// without the cookie with a redirect to its login page. It opens the app as a
// signed-in user (the cookie set, as after the Access login) on the live host
// name, photorank.job-joseph.com, mapped to the test server, so the real sw.js
// takes its job-joseph.com path. Then it asks Chromium's installer what it
// sees (DevTools Page.getAppManifest / getInstallabilityErrors /
// getManifestIcons) and prints it as JSON. Prints {"skip": reason} if Chromium
// is not installed.

import { createRequire } from "node:module";
import fs from "node:fs";

const require = createRequire(new URL("../../frontend/package.json", import.meta.url));
const { chromium } = require("playwright");

const spec = JSON.parse(fs.readFileSync(0, "utf8"));
const origin = new URL(spec.url).origin;

let context;
try {
  // A persistent profile: Chromium never offers to install from an incognito one.
  context = await chromium.launchPersistentContext(spec.profileDir, {
    headless: true,
    channel: "chromium",
    args: [
      `--host-resolver-rules=MAP photorank.job-joseph.com 127.0.0.1`,
      `--unsafely-treat-insecure-origin-as-secure=${origin}`,
    ],
  });
} catch (err) {
  console.log(JSON.stringify({ skip: String(err.message).split("\n")[0] }));
  process.exit(0);
}

await context.addCookies([{ ...spec.cookie, url: spec.url, httpOnly: true }]);
const page = context.pages()[0] ?? (await context.newPage());
await page.goto(spec.url);
// Let the service worker install (it caches the shell, icons included).
await page.waitForFunction(() => navigator.serviceWorker?.controller || navigator.serviceWorker?.ready, null, { timeout: 10_000 }).catch(() => {});
await page.waitForTimeout(1000);

const cdp = await context.newCDPSession(page);
const manifest = await cdp.send("Page.getAppManifest");
const { installabilityErrors } = await cdp.send("Page.getInstallabilityErrors");
const icons = await cdp.send("Page.getManifestIcons").catch(() => ({}));

console.log(JSON.stringify({
  manifestUrl: manifest.url,
  manifestErrors: manifest.errors,
  manifestName: manifest.data ? JSON.parse(manifest.data).name ?? null : null,
  installabilityErrors: installabilityErrors.map((e) => e.errorId),
  primaryIcon: Boolean(icons.primaryIcon),
}));
await context.close();
