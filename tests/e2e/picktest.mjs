// Headless-Chromium driver for tests/test_picktest_e2e.py: the pick test page
// (frontend/picktest.html) on an emulated Android phone.
//
// Reads a spec as JSON on stdin and prints JSON:
//   url        the site's root
//   steps      each one of
//                {pick: "photos"|"files"|"any", mode: "prepare"|"wait"|"copy", files: [paths]}
//                  choose the mode, tap the pick button, pick `files` in the
//                  file chooser it opens, wait for the test to end
//                {repick: [paths]}  tap "Pick the same photos again" and pick
//                  these as new File objects (same name and bytes, a new date,
//                  as Android's picker gives them), readable even if access
//                  to the earlier pick was taken back
//   timing     window.__picktestTiming (shorter waits)
//   revokeAfterDecodes  Android takes back access to every photo picked so far
//              once this many decodes have started (as on the owner's phone)
//   revokeAfterStreams  the same, once this many files have been streamed (copy)
//   quota      what navigator.storage.estimate() says is the quota
//   leftover   copies a cut-off test left in OPFS before the page opens
//   fromApp    open the app, Full shoot, Debug, and tap "Pick test"
//
// The output has the results text, the inputs' accept attributes, which
// input each button opened, every request the test page made, reads during a
// wait, what is left in OPFS, and any page errors. Prints {"skip": reason} if
// Chromium is not installed.

import { createRequire } from "node:module";
import fs from "node:fs";

const require = createRequire(new URL("../../frontend/package.json", import.meta.url));
const { chromium, devices } = require("playwright");

const spec = JSON.parse(fs.readFileSync(0, "utf8"));

let browser;
try {
  browser = await chromium.launch();
} catch (err) {
  console.log(JSON.stringify({ skip: String(err.message).split("\n")[0] }));
  process.exit(0);
}

const context = await browser.newContext({ ...devices["Pixel 7"] });
await context.addInitScript(({ timing, revokeAfterDecodes, revokeAfterStreams, quota }) => {
  if (timing) window.__picktestTiming = timing;
  window.__reads = 0;
  window.__decodes = 0;
  if (quota !== null && quota !== undefined) {
    navigator.storage.estimate = async () => ({ quota, usage: 0 });
  }
  // Android taking back access: File objects picked before the revoke can't
  // be read; files picked after window.__freshPick is set read normally.
  let revoked = false;
  const fresh = new WeakSet();
  const bad = new WeakSet();
  const files = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "files");
  Object.defineProperty(HTMLInputElement.prototype, "files", {
    ...files,
    get() {
      const list = files.get.call(this);
      if (window.__freshPick && list) for (const f of list) fresh.add(f);
      return list;
    },
  });
  const isBad = (b) => bad.has(b) || (revoked && b instanceof File && !fresh.has(b));
  const lost = () => new DOMException(
    "The requested file could not be read, typically due to permission problems that have occurred after a reference to a file was acquired.",
    "NotReadableError",
  );
  const createBitmap = window.createImageBitmap;
  window.createImageBitmap = async function (...args) {
    window.__reads += 1;
    window.__decodes += 1;
    if (revokeAfterDecodes && window.__decodes > revokeAfterDecodes) revoked = true;
    if (isBad(args[0])) throw lost();
    return createBitmap.apply(this, args);
  };
  const slice = Blob.prototype.slice;
  Blob.prototype.slice = function (...args) {
    const part = slice.apply(this, args);
    if (isBad(this)) bad.add(part);
    return part;
  };
  const arrayBuffer = Blob.prototype.arrayBuffer;
  Blob.prototype.arrayBuffer = function () {
    window.__reads += 1;
    return isBad(this) ? Promise.reject(lost()) : arrayBuffer.call(this);
  };
  let streams = 0;
  const stream = Blob.prototype.stream;
  Blob.prototype.stream = function () {
    window.__reads += 1;
    if (this instanceof File) {
      streams += 1;
      if (revokeAfterStreams && streams > revokeAfterStreams) revoked = true;
    }
    if (!isBad(this)) return stream.call(this);
    return new ReadableStream({ start(c) { c.error(lost()); } });
  };
}, {
  timing: spec.timing ?? null,
  revokeAfterDecodes: spec.revokeAfterDecodes ?? 0,
  revokeAfterStreams: spec.revokeAfterStreams ?? 0,
  quota: spec.quota ?? null,
});

const errors = [];
let requests = [];
const page = await context.newPage();
page.on("pageerror", (err) => errors.push(err.message));
page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
page.on("request", (req) => {
  const u = new URL(req.url());
  requests.push({ method: req.method(), path: u.pathname, host: u.host });
});

const pageUrl = new URL("picktest.html", spec.url).href;
const ready = () => page.waitForFunction(() => document.body.dataset.state === "idle");
const results = () => page.locator("#results").textContent();
const ended = (n) => page.waitForFunction(
  (n) => (document.getElementById("results").textContent.match(/ (ended|stopped) · left the screen/g) ?? []).length >= n
    && document.body.dataset.state === "idle",
  n, { timeout: 120_000 },
);
const asNewFiles = (paths) => paths.map((p) => ({ name: p.split("/").pop(), mimeType: "image/jpeg", buffer: fs.readFileSync(p) }));
const opfs = () => page.evaluate(async () => {
  const out = [];
  const walk = async (dir, prefix) => {
    for await (const [name, h] of dir.entries()) {
      out.push(prefix + name);
      if (h.kind === "directory") await walk(h, `${prefix}${name}/`);
    }
  };
  await walk(await navigator.storage.getDirectory(), "");
  return out;
});

const out = { opened: [], readsDuringWait: [] };
if (spec.fromApp) {
  await page.goto(spec.url);
  await page.getByRole("button", { name: "Full shoot" }).click();
  await page.locator(".shoot-debug summary").click();
  const link = page.getByRole("link", { name: "Pick test" });
  out.linkHref = await link.getAttribute("href");
  requests = [];
  await link.click();
  await page.waitForURL(/picktest\.html$/);
} else {
  if (spec.leftover) {
    await page.goto(pageUrl);
    await ready();
    await page.evaluate(async (n) => {
      const dir = await (await navigator.storage.getDirectory()).getDirectoryHandle("picktest", { create: true });
      for (let i = 1; i <= n; i += 1) {
        const w = await (await dir.getFileHandle(String(i), { create: true })).createWritable();
        await w.write(new Uint8Array(1000));
        await w.close();
      }
    }, spec.leftover);
    out.leftoverBefore = await opfs();
  }
  requests = [];
  await page.goto(pageUrl);
}
await ready();
out.accepts = await page.evaluate(() => Object.fromEntries(
  [...document.querySelectorAll("input[type=file]")].map((i) => [i.id, i.getAttribute("accept")]),
));
out.csp = await page.evaluate(() => document.querySelector('meta[http-equiv="Content-Security-Policy"]')?.content ?? null);

let tests = 0;
for (const step of spec.steps ?? []) {
  if (step.pick) {
    await page.locator(`input[name=mode][value=${step.mode}]`).check();
    const [chooser] = await Promise.all([page.waitForEvent("filechooser"), page.locator(`#pick-${step.pick}`).click()]);
    out.opened.push(await chooser.element().getAttribute("id"));
    const before = await page.evaluate(() => window.__reads);
    await chooser.setFiles(step.files);
    tests += 1;
    if (step.mode === "wait") {
      await page.waitForTimeout(Math.round((spec.timing?.waitMs ?? 60_000) * 0.6));
      out.readsDuringWait.push((await page.evaluate(() => window.__reads)) - before);
    }
    await ended(tests);
  } else if (step.repick) {
    const repicks = ((await results()).match(/Re-pick after test/g) ?? []).length;
    await page.evaluate(() => {
      window.__freshPick = true;
    });
    const [chooser] = await Promise.all([page.waitForEvent("filechooser"), page.locator("#repick").click()]);
    out.opened.push(await chooser.element().getAttribute("id"));
    await chooser.setFiles(asNewFiles(step.repick));
    await page.waitForFunction(
      (n) => (document.getElementById("results").textContent.match(/Re-pick after test/g) ?? []).length > n,
      repicks,
    );
    await page.waitForTimeout(100);
  }
}

out.text = await results();
out.now = await page.locator("#now").textContent();
out.requests = requests;
out.opfs = await opfs();
out.errors = errors;
await browser.close();
console.log(JSON.stringify(out));
