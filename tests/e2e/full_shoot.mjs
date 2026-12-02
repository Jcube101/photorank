// Headless-Chromium driver for tests/test_full_shoot_e2e.py and
// scripts/phone_parity.py: Full shoot, step B2a, on an emulated Android phone.
//
// Reads a spec as JSON on stdin and prints JSON. Every scenario starts on the
// Quick pick screen, switches to Full shoot and picks `files` (paths: each
// file's name is its own, its date the file's mtime, so the same path picked
// twice is the same photo, as on a phone). Preparing starts on the pick.
//
//   scenario "run"      prepare, wait for the sets; then pick `more` (and each
//                       list in `batches`) with "Add more photos" and wait for
//                       the sets again, then `again`
//                       (photos already in the shoot); report the sets, Debug,
//                       what is stored, and then reload and report what reopens
//   scenario "kill"     crash the page's renderer (as Android closing the app)
//                       once `killAfter` photos are prepared, open the app
//                       again, then for each list in `repicks` pick those
//                       files (as new File objects with a new date, as
//                       Android's picker gives them), report what the screen
//                       says, tap "Add them" if `addNew` and it offers them,
//                       and "Continue preparing" if it offers it
//   scenario "lost"     the picked File objects can't be read (as after
//                       Android takes back access); pick again and continue
//   scenario "lostsome" only the photos named in `unreadable` can't be read:
//                       it carries on with the rest, then asks for those;
//                       pick `files` again and continue
//   scenario "lostnew"  as "lost", then New shoot, pick `files` (readable
//                       now), then `more` with "Add more photos"
//   scenario "hidden"   with the page's visibility and wake lock faked: drop
//                       the wake lock on screen, hide the page mid-run, show
//                       it again; report decodes and lock requests; it carries
//                       on by itself
//   scenario "hiddenlost" as "hidden", but Android takes back access to every
//                       picked file while the page is hidden: back on screen
//                       it asks for them; pick `repick`, tap "Add them" for
//                       any not in the shoot, and continue
//   scenario "version"  finish, then "Simulate a shoot saved by an older
//                       version", reload and tap Start new
//   scenario "newshoot" finish, then New shoot (confirming)
//
// `slowMs` delays each decode, so a reload can land mid-run. `exportRecords`
// adds every stored photo record (the shrunk copy as base64) to the output.
// `requests` in the output lists every request the page made, so a test can
// check that nothing leaves the phone. DEBUG_STEPS=1 logs each step of
// "kill" to stderr; SHOT_DIR=<dir> saves a screenshot of each screen the
// driver reads there. Prints {"skip": reason} if Chromium is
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
await context.addInitScript(({ slowMs, revoke, fake }) => {
  window.__decodes = 0;
  if (fake) {
    // The page's visibility and the screen wake lock, under the test's control.
    let state = "visible";
    Object.defineProperty(Document.prototype, "visibilityState", { configurable: true, get: () => state });
    Object.defineProperty(Document.prototype, "hidden", { configurable: true, get: () => state !== "visible" });
    window.__wake = { requests: 0, releases: 0 };
    let sentinel = null;
    const lock = () => {
      const t = new EventTarget();
      t.released = false;
      t.type = "screen";
      t.release = async () => {
        if (t.released) return;
        t.released = true;
        window.__wake.releases += 1;
        t.dispatchEvent(new Event("release"));
      };
      return t;
    };
    Object.defineProperty(navigator, "wakeLock", {
      configurable: true,
      value: {
        request: async () => {
          if (state !== "visible") throw new DOMException("The page is not visible.", "NotAllowedError");
          window.__wake.requests += 1;
          sentinel = lock();
          return sentinel;
        },
      },
    });
    window.__setVisibility = (v) => {
      state = v;
      if (v !== "visible") sentinel?.release(); // as the browser does
      document.dispatchEvent(new Event("visibilitychange"));
    };
    window.__dropWakeLock = () => sentinel?.release();
  }
  const createBitmap = window.createImageBitmap;
  window.createImageBitmap = async function (...args) {
    window.__decodes += 1;
    if (slowMs) await new Promise((r) => setTimeout(r, slowMs));
    return createBitmap.apply(this, args);
  };
  if (!revoke) return;
  // Android taking back access: File objects of the pick on screen can't be
  // read once revoked ("all", or by name); a pick made after
  // window.__freshPick is set reads normally, as on a phone.
  let revoked = revoke; // "all" | "none" | [names]
  window.__revoke = (r) => {
    revoked = r;
  };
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
  const isRevoked = (f) => revoked === "all" || (Array.isArray(revoked) && revoked.includes(f.name));
  const isBad = (b) => bad.has(b) || (b instanceof File && !fresh.has(b) && isRevoked(b));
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
}, {
  slowMs: spec.slowMs ?? 0,
  revoke: { lost: "all", lostnew: "all", lostsome: spec.unreadable ?? [], hiddenlost: "none" }[scenario] ?? null,
  fake: scenario.startsWith("hidden"),
});

const errors = [];
const requests = [];
function watch(p) {
  p.on("pageerror", (err) => errors.push(err.message));
  p.on("console", (m) => m.type() === "error" && errors.push(m.text()));
  p.on("dialog", (d) => d.accept());
  p.on("request", (req) => {
    const u = new URL(req.url());
    requests.push({ method: req.method(), path: u.pathname, host: u.host });
  });
  return p;
}
let page = watch(await context.newPage());

// Each path as a new File: same name and bytes, a new date (Android's picker).
const asNewFiles = (paths) => paths.map((p) => ({
  name: p.split("/").pop(), mimeType: p.toLowerCase().endsWith(".png") ? "image/png" : "image/jpeg",
  buffer: fs.readFileSync(p),
}));
const preparedSoFar = (n) => page.waitForFunction((n) => {
  const m = (document.querySelector(".shoot-title")?.textContent ?? "").match(/^(\d+) of/);
  return m && Number(m[1]) >= n;
}, n, { timeout: 60_000 });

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
  await shot("sets");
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
  return firstPick(spec.files);
}

// Pick `files` on the pick screen: preparing starts at once, unless the pick
// can't start a shoot (then it says why and stays).
async function firstPick(files) {
  const hints = await page.locator(".shoot-screen .drop-zone .drop-hint").allTextContents();
  const footnote = await text(".shoot-panel .footnote");
  await pickInputs().nth(0).setInputFiles(asFiles(files));
  await page.waitForFunction(() => document.querySelector(".inline-error") || !document.querySelector(".shoot-screen .drop-zone"));
  return { hints, footnote, notice: await text(".shoot-notice"), error: await text(".inline-error span:last-child"),
           eyebrow: await text(".shoot-panel .eyebrow") };
}

// On the sets screen: what it offers, then pick `files` with "Add more
// photos" and wait until they are prepared and grouped (or it says why not).
async function addMore(files) {
  await page.waitForSelector(".shoot-sets", { timeout: 120_000 });
  await page.waitForTimeout(300);
  await shot("before-add");
  const before = { title: await text(".shoot-title"), add: await text(".shoot-add"),
                   hint: await text(".shoot-add + .footnote"), inputs: await pickInputs().count() };
  await pickInputs().nth(0).setInputFiles(asFiles(files));
  await page.waitForFunction((title) => document.querySelector(".inline-error")
    || /already in this shoot\.$/.test(document.querySelector(".shoot-notice")?.textContent ?? "")
    || (document.querySelector(".shoot-sets") && document.querySelector(".shoot-title")?.textContent !== title),
  before.title, { timeout: 120_000 });
  return { before, title: await text(".shoot-title"), notice: await text(".shoot-notice"),
           error: await text(".inline-error span:last-child") };
}

const out = { scenario };
const step = (m) => process.env.DEBUG_STEPS && process.stderr.write(`[step] ${m}\n`);
out.picked = await pickAndStart();

let shots = 0;
const shot = async (name) => {
  if (process.env.SHOT_DIR) await page.screenshot({ path: `${process.env.SHOT_DIR}/${scenario}-${++shots}-${name}.png`, fullPage: true });
};
// The re-pick screen, as text.
const repickScreen = async () => (await shot("repick"), {
  eyebrow: await text(".shoot-panel .eyebrow"), title: await text(".shoot-title"),
  sub: await text(".shoot-panel .hero-sub"),
  summary: await page.locator(".shoot-repick > div").allTextContents(),
  cta: await text(".shoot-panel .upload-cta"),
  hint: await text(".shoot-panel .footnote"),
  links: await page.locator(".shoot-panel > .shoot-link").allTextContents(),
});
// After a re-pick: tap "Add them" if `add` and it is offered, then report.
const addOffered = async (shown, add) => {
  if (!add || !(await page.locator(".shoot-offer button").count())) return;
  await page.locator(".shoot-offer button").click();
  await page.waitForFunction(() => !document.querySelector(".shoot-offer"));
  shown.added = await repickScreen();
};
// After "Continue preparing": the sets, or the re-pick screen again.
const settled = () => page.waitForFunction(() => document.querySelector(".shoot-sets")
  || (document.querySelector(".shoot-panel .eyebrow")?.textContent === "Preparing paused"
      && !document.querySelector(".shoot-repick")), null, { timeout: 120_000 });

if (scenario === "kill") {
  await preparedSoFar(spec.killAfter ?? 2);
  step("crash");
  const cdp = await context.newCDPSession(page);
  const crashed = new Promise((resolve) => page.once("crash", resolve));
  cdp.send("Page.crash").catch(() => {}); // the renderer dies mid-photo; this never answers
  await crashed;
  step("crashed");
  page = watch(await context.newPage());
  step("new page");
  await page.goto(spec.url);
  step("opened");
  await page.waitForSelector(".shoot-panel .upload-cta");
  out.prompt = await repickScreen();
  out.beforeRepick = await stored(false);
  out.steps = [];
  for (const files of spec.repicks) {
    await pickInputs().nth(0).setInputFiles(asNewFiles(files));
    await page.waitForSelector(".shoot-repick");
    step("repicked");
    const shown = await repickScreen();
    await addOffered(shown, spec.addNew);
    shown.cta = await text(".shoot-panel .upload-cta");
    if (shown.cta?.startsWith("Continue preparing")) {
      await page.locator(".shoot-panel .upload-cta").click();
      await settled();
      step("settled");
      if (!(await page.locator(".shoot-sets").count())) shown.after = await repickScreen();
    }
    out.steps.push(shown);
  }
} else if (scenario === "lost") {
  await page.waitForSelector(".shoot-panel .upload-cta:has-text('Select photos')", { timeout: 60_000 });
  out.prompt = await repickScreen();
  await page.evaluate(() => { window.__freshPick = true; });
  await pickInputs().nth(0).setInputFiles(asFiles(spec.files));
  await page.waitForSelector(".shoot-repick");
  out.repicked = await repickScreen();
  await page.locator(".shoot-panel .upload-cta").click();
} else if (scenario === "lostsome") {
  // The first photo can't be read: it carries on with those it can still
  // read, then asks for the rest.
  await page.waitForSelector(".shoot-panel .upload-cta:has-text('Select photos')", { timeout: 60_000 });
  out.prompt = await repickScreen();
  await page.evaluate(() => { window.__freshPick = true; });
  await pickInputs().nth(0).setInputFiles(asFiles(spec.files));
  await page.waitForSelector(".shoot-repick");
  out.repicked = await repickScreen();
  await page.locator(".shoot-panel .upload-cta").click();
} else if (scenario === "lostnew") {
  // The owner's sequence (2026-12-02): access lost, New shoot, pick 2 parts.
  await page.waitForSelector(".shoot-panel .upload-cta:has-text('Select photos')", { timeout: 60_000 });
  out.prompt = await repickScreen();
  await page.getByRole("button", { name: "New shoot" }).click();
  await page.waitForSelector(".shoot-screen .drop-zone");
  out.cleared = await stored(false);
  await page.evaluate(() => { window.__freshPick = true; });
  out.picked2 = await firstPick(spec.files);
  out.added = await addMore(spec.more);
} else if (scenario.startsWith("hidden")) {
  await preparedSoFar(1);
  await page.evaluate(() => window.__dropWakeLock());
  await page.waitForTimeout(1500);
  out.dropped = await page.evaluate(() => ({ wake: { ...window.__wake } }));
  const atHide = await page.evaluate((revoke) => {
    window.__setVisibility("hidden");
    if (revoke) window.__revoke("all"); // Android takes back access while away
    return window.__decodes;
  }, scenario === "hiddenlost");
  await page.waitForTimeout(2000);
  out.hidden = await page.evaluate((atHide) => ({ atHide, after2s: window.__decodes, wake: { ...window.__wake },
                                                  title: document.querySelector(".shoot-title")?.textContent }), atHide);
  out.whileHidden = await stored(false);
  await page.evaluate(() => window.__setVisibility("visible"));
  if (scenario === "hiddenlost") {
    await page.waitForSelector(".shoot-panel .upload-cta:has-text('Select photos')", { timeout: 30_000 });
    out.prompt = await repickScreen();
    out.shown = await page.evaluate(() => ({ decodes: window.__decodes, wake: { ...window.__wake } }));
    await page.evaluate(() => { window.__freshPick = true; });
    await pickInputs().nth(0).setInputFiles(asNewFiles(spec.repick));
    await page.waitForSelector(".shoot-repick");
    out.repicked = await repickScreen();
    await addOffered(out.repicked, true);
    await page.locator(".shoot-panel .upload-cta").click();
  }
}

if (scenario === "run" && !out.picked.error) {
  if (spec.more?.length) out.added = await addMore(spec.more);
  for (const batch of spec.batches ?? []) out.added = await addMore(batch);
  if (spec.again?.length) out.again = await addMore(spec.again);
}

if (!out.picked.error) {
  out.grouped = await readGrouped();
  out.stored = await stored(Boolean(spec.exportRecords));
} else {
  out.stored = await stored(false);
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
