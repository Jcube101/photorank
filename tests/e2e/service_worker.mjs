// Headless-Chromium driver for tests/test_service_worker_e2e.py.
//
// Reads {url} as JSON on stdin: the built app, served on 127.0.0.1, where the
// service worker is active (it steps aside on job-joseph.com). Once the worker
// controls the page it opens an API path as a page (/shoot/limits), online and
// offline, and reports what showed and what the worker saved as the offline
// shell. Prints {"skip": reason} if Chromium is not installed.

import { createRequire } from "node:module";
import fs from "node:fs";

const require = createRequire(new URL("../../frontend/package.json", import.meta.url));
const { chromium } = require("playwright");

const spec = JSON.parse(fs.readFileSync(0, "utf8"));

let browser;
try {
  browser = await chromium.launch();
} catch (err) {
  console.log(JSON.stringify({ skip: String(err.message).split("\n")[0] }));
  process.exit(0);
}
const context = await browser.newContext();
const page = await context.newPage();
const controlled = () => page.waitForFunction(() => navigator.serviceWorker?.controller != null,
  null, { timeout: 20_000 });

await page.goto(spec.url);
await page.evaluate(() => navigator.serviceWorker.ready);
await controlled().catch(async () => { await page.reload(); await controlled(); });

const shows = async () => ({
  shell: (await page.locator("#root").count()) > 0,
  text: (await page.evaluate(() => document.body?.innerText ?? "")).slice(0, 200),
});

await page.goto(spec.url + "shoot/limits");
const online = await shows();

await page.goto(spec.url);
await controlled();
const cachedShell = await page.evaluate(async () => {
  for (const name of await caches.keys()) {
    const res = await (await caches.open(name)).match("/index.html");
    if (res) return { cache: name, type: res.headers.get("content-type"), html: (await res.text()).includes('id="root"') };
  }
  return null;
});

await context.setOffline(true);
let offlineApi;
try {
  await page.goto(spec.url + "shoot/limits");
  offlineApi = await shows();
} catch (err) {
  offlineApi = { error: String(err.message).split("\n")[0] };
}
// A new tab: the last one is on the browser's error page.
const tab = await context.newPage();
let offlineApp;
try {
  await tab.goto(spec.url);
  offlineApp = { shell: (await tab.locator("#root").count()) > 0 };
} catch (err) {
  offlineApp = { error: String(err.message).split("\n")[0] };
}

await browser.close();
console.log(JSON.stringify({ online, cachedShell, offlineApi, offlineApp }));
