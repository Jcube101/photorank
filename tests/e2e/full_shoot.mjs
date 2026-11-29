// Headless-Chromium driver for tests/test_full_shoot_e2e.py and
// scripts/phone_parity.py: Full shoot, step B2a, on an emulated Android phone.
//
// Reads a spec as JSON on stdin and prints JSON. Every scenario starts on the
// Quick pick screen, switches to Full shoot and picks `files` (paths: each
// file's name is its own, its date the file's mtime, so the same path picked
// twice is the same photo, as on a phone); `more` are picked with "Add more".
//
//   scenario "run"      prepare, wait for the sets; report them, Debug, what is
//                       stored, and then reload and report what reopens
//   scenario "resume"   reload once `resumeAfter` photos are prepared, then pick
//                       the same files again and let it finish
//   scenario "lost"     the first pick's File objects can't be read (as after
//                       Android takes back access); pick again and finish
//   scenario "version"  finish, then "Simulate a shoot saved by an older
//                       version", reload and tap Start new
//   scenario "newshoot" finish, then New shoot (confirming)
//
// `slowMs` delays each decode, so a reload can land mid-run. `exportRecords`
// adds every stored photo record (the shrunk copy as base64) to the output.
// `requests` in the output lists every request the page made, so a test can
// check that nothing leaves the phone. Prints {"skip": reason} if Chromium is
// not installed.

import { createRequire } from "node:module";
import fs from "node:fs";

const require = createRequire(new URL("../../frontend/package.json", import.meta.url));
const { chromium, devices } = require("playwright");

const spec = JSON.parse(fs.readFileSync(0, "utf8"));
const scenario = spec.scenario ?? "run";

let browser;
try {
  browser = await chromium.launch();
} catch (err) {
  console.log(JSON.stringify({ skip: String(err.message).split("\n")[0] }));
  process.exit(0);
}

const context = await browser.newContext({ ...devices["Pixel 7"] });
await context.addInitScript(({ slowMs, lost }) => {
  window.__decodes = 0;
  const createBitmap = window.createImageBitmap;
  window.createImageBitmap = async function (...args) {
    window.__decodes += 1;
    if (slowMs) await new Promise((r) => setTimeout(r, slowMs));
    return createBitmap.apply(this, args);
  };
  if (!lost) return;
  // Only the File objects of the first pick are unreadable: a later pick of
  // the same photos reads normally, as on a phone.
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
  const isBad = (b) => bad.has(b) || (b instanceof File && !fresh.has(b));
  const slice = Blob.prototype.slice;
  Blob.prototype.slice = function (...args) {
    const part = slice.apply(this, args);
    if (isBad(this)) bad.add(part);
    return part;
  };
  const arrayBuffer = Blob.prototype.arrayBuffer;
  Blob.prototype.arrayBuffer = function () {
    if (!isBad(this)) return arrayBuffer.call(this);
    return Promise.reject(new DOMException(
      "The requested file could not be read, typically due to permission problems that have occurred after a reference to a file was acquired.",
      "NotReadableError",
    ));
  };
}, { slowMs: spec.slowMs ?? 0, lost: scenario === "lost" });

const page = await context.newPage();
const errors = [];
page.on("pageerror", (err) => errors.push(err.message));
page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
page.on("dialog", (d) => d.accept());
const requests = [];
page.on("request", (req) => {
  const u = new URL(req.url());
  requests.push({ method: req.method(), path: u.pathname, host: u.host });
});

const asFiles = (list) => list;
const text = async (sel) => ((await page.locator(sel).count()) ? (await page.locator(sel).first().textContent()).trim() : null);
const pickInputs = () => page.locator(".shoot-screen input[type=file]");

// Everything stored in IndexedDB, as plain data.
async function stored(withBytes) {
  return page.evaluate(async (withBytes) => {
    const db = await new Promise((res, rej) => {
      const r = indexedDB.open("photorank-shoot", 1);
      r.onsuccess = () => res(r.result);
      r.onerror = () => rej(r.error);
    });
    const all = (store) => new Promise((res, rej) => {
      const r = db.transaction(store).objectStore(store).getAll();
      r.onsuccess = () => res(r.result);
      r.onerror = () => rej(r.error);
    });
    const b64 = async (blob) => {
      const bytes = new Uint8Array(await blob.arrayBuffer());
      let s = "";
      for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
      return btoa(s);
    };
    const shoots = await all("shoot");
    const photos = [];
    for (const r of await all("photos")) {
      const { shrunk, thumb, ...rest } = r;
      photos.push({
        ...rest, keys: Object.keys(r).sort(), shrunk_size: shrunk.size, shrunk_type: shrunk.type,
        thumb_size: thumb?.size ?? null, shrunk_b64: withBytes ? await b64(shrunk) : null,
      });
    }
    const originals = (await all("originals")).length;
    db.close();
    return { shoots, photos, originals };
  }, withBytes);
}

async function readGrouped() {
  await page.waitForSelector(".shoot-sets", { timeout: spec.timeoutMs ?? 120_000 });
  await page.locator(".shoot-debug summary").click();
  await page.waitForFunction(() => document.querySelector(".shoot-debug dd") !== null);
  await page.waitForTimeout(300); // the fingerprint and storage figures arrive async
  return page.evaluate(() => ({
    title: document.querySelector(".shoot-title")?.textContent,
    sub: document.querySelector(".shoot-panel .hero-sub")?.textContent,
    sets: [...document.querySelectorAll(".shoot-set")].map((li) => ({
      name: li.querySelector(".shoot-set-name").textContent,
      count: li.querySelector(".shoot-set-count").textContent,
      chip: li.querySelector(".shoot-chip").textContent,
      photos: [...li.querySelectorAll(".shoot-thumbs > *")].map((e) => e.title),
      thumbs: [...li.querySelectorAll(".shoot-thumbs img")].map((i) => i.naturalWidth > 0),
    })),
    leftOut: [...document.querySelectorAll(".shoot-left-out li")].map((li) => li.textContent),
    debug: Object.fromEntries([...document.querySelectorAll(".shoot-debug .sd-lines > div")]
      .map((d) => [d.querySelector("dt").textContent, d.querySelector("dd").textContent])),
    details: [...document.querySelectorAll(".shoot-details .pd-body li, .shoot-details .pd-name")].map((e) => e.textContent),
    decodes: window.__decodes,
  }));
}

async function pickAndStart() {
  await page.goto(spec.url);
  await page.getByRole("button", { name: "Full shoot" }).click();
  await page.waitForSelector(".shoot-screen .drop-zone");
  await pickInputs().nth(0).setInputFiles(asFiles(spec.files));
  const afterFirst = await text(".selected-count");
  if (spec.more?.length) await pickInputs().nth(1).setInputFiles(asFiles(spec.more));
  const picked = { afterFirst, count: await text(".selected-count"), notice: await text(".shoot-notice"),
                   error: await text(".inline-error span:last-child") };
  const cta = page.locator(".upload-cta");
  picked.cta = (await cta.textContent()).trim();
  if (!(await cta.isDisabled())) await cta.click();
  return picked;
}

const out = { scenario };
out.picked = await pickAndStart();

if (scenario === "resume") {
  await page.waitForFunction((n) => {
    const t = document.querySelector(".shoot-title")?.textContent ?? "";
    const m = t.match(/^(\d+) of/);
    return m && Number(m[1]) >= n;
  }, spec.resumeAfter ?? 2, { timeout: 60_000 });
  await page.reload();
  await page.waitForSelector(".shoot-panel .upload-cta");
  out.prompt = { title: await text(".shoot-title"), sub: await text(".shoot-panel .hero-sub") };
  out.beforeRepick = await stored(false);
  await pickInputs().nth(0).setInputFiles(asFiles(spec.files));
} else if (scenario === "lost") {
  await page.waitForSelector(".shoot-panel .upload-cta:has-text('Select photos')", { timeout: 60_000 });
  out.prompt = { title: await text(".shoot-title"), sub: await text(".shoot-panel .hero-sub") };
  await page.evaluate(() => { window.__freshPick = true; });
  await pickInputs().nth(0).setInputFiles(asFiles(spec.files));
}

if (!out.picked.error) {
  out.grouped = await readGrouped();
  out.stored = await stored(Boolean(spec.exportRecords));
}

if (scenario === "run" && out.grouped) {
  await page.reload();
  out.reopened = await readGrouped();
  await page.getByRole("button", { name: "Quick pick" }).click();
  await page.waitForSelector(".upload-screen:not(.shoot-screen)");
  out.card = await text(".shoot-card");
} else if (scenario === "version" && out.grouped) {
  await page.getByRole("button", { name: "Simulate a shoot saved by an older version" }).click();
  await page.waitForSelector(".shoot-title:has-text('saved by')");
  out.version = { title: await text(".shoot-title"), button: await text(".shoot-panel .upload-cta") };
  await page.getByRole("button", { name: "Start new" }).click();
  await page.waitForSelector(".shoot-screen .drop-zone");
  out.after = await stored(false);
} else if (scenario === "newshoot" && out.grouped) {
  await page.getByRole("button", { name: "New shoot" }).click();
  await page.waitForSelector(".shoot-screen .drop-zone");
  out.after = await stored(false);
}

out.errors = errors;
out.requests = requests;
await browser.close();
console.log(JSON.stringify(out));
