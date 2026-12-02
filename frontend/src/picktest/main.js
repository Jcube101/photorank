// The pick test page (picktest.html; V2-PLAN §11.2, B2a). PR #36 prepares
// each pick at once, and on the owner's phone it then lost access to every
// photo of a 100-photo pick about 14 s after the pick, twice, on screen. PR
// #35 handled the picked files the same way and didn't. This page asks the
// phone directly:
//   - does it happen with Android's Photo Picker (the app's input), with the
//     Files chooser (one non-image type in `accept`), or both?
//   - does preparing at once cause it, or does waiting first avoid it?
//   - how many photos does one Files pick take, under what names?
//   - how long does copying the originals into the app's private storage
//     (OPFS) take on the phone?
// "Prepare" runs the app's own preparePhoto and wake lock, one photo at a
// time, as ShootScreen does, but keeps nothing: each result is dropped. A
// re-pick compares with the last test's pick by name and size (as the app
// does) and counts new dates. The results are text to copy: names only as a
// pattern and the first three, sizes only as a total.
//
// Nothing is sent: the page's CSP has connect-src 'none'. OPFS copies are
// named by number, and deleted when each test ends, or when the page next
// opens if a test was cut off.

import { preparePhoto, readableFiles } from "../lib/shootPrepare.js";
import { holdWakeLock } from "../lib/wakeLock.js";
import { browserLine, compareRepick, datesLine, mb, namePatterns, since } from "./report.js";
import "./picktest.css";

// The tests shorten these (tests/e2e/picktest.mjs).
const TIMING = { waitMs: 60_000, watchUntilMs: 60_000, probeMs: 5_000, ...(window.__picktestTiming ?? {}) };
const COPY_DIR = "picktest";

const $ = (id) => document.getElementById(id);
const CHOOSERS = {
  photos: { label: "Photo Picker", input: $("in-photos") },
  files: { label: "Files", input: $("in-files") },
  any: { label: "Files (any type)", input: $("in-any") },
};
const MODES = {
  prepare: "prepare at once",
  wait: `wait ${Math.round(TIMING.waitMs / 1000)} s, then prepare`,
  copy: "copy into the phone's storage, then delete",
};

const lines = [];
let header = "PhotoRank pick test";
let tests = 0;
let running = null;
let lastPick = null;
let repicking = false;
let stopRequested = false;
const wakers = new Set();

const count = (oks) => oks.filter(Boolean).length;
const errorName = (error) => (error && typeof error === "object" && error.name) || "error";

/** Waits `ms`, or less if the test is stopped. */
function pause(ms) {
  return new Promise((resolve) => {
    const done = () => {
      clearTimeout(timer);
      wakers.delete(done);
      resolve();
    };
    const timer = setTimeout(done, ms);
    wakers.add(done);
  });
}

function render() {
  $("results").textContent = [header, ...lines].join("\n");
  $("copy").disabled = lines.length === 0;
}

function setBusy(busy) {
  document.body.dataset.state = busy ? "running" : "idle";
  for (const id of ["pick-photos", "pick-files", "pick-any"]) $(id).disabled = busy;
  for (const r of document.querySelectorAll("input[name=mode]")) r.disabled = busy;
  $("stop").hidden = !busy;
  $("repick").hidden = busy || !lastPick;
  showNow();
}

function showNow() {
  const s = running;
  if (!s) {
    $("now").textContent = lastPick
      ? `Test ${lastPick.n} ended. Copy the results, or run the next test.`
      : "Choose what happens after the pick, then pick.";
    return;
  }
  const t = Math.round(s.at() / 1000);
  const what = s.phase === "waiting"
    ? `waiting, ${Math.max(0, Math.round((TIMING.waitMs - s.at()) / 1000))} s left`
    : `${s.phase} ${s.done} of ${s.total}`;
  $("now").textContent = `Test ${s.n} · ${s.label} · +${t} s · ${what}`;
}

async function describeBrowser() {
  let chrome;
  let android;
  try {
    const ua = navigator.userAgentData;
    const h = await ua?.getHighEntropyValues?.(["platformVersion", "fullVersionList"]);
    if (ua?.platform === "Android") android = h?.platformVersion;
    chrome = h?.fullVersionList?.find((b) => b.brand === "Google Chrome" || b.brand === "Chromium")?.version.split(".")[0];
  } catch {
    // The user agent string below is enough.
  }
  const standalone = window.matchMedia?.("(display-mode: standalone)").matches ?? false;
  return browserLine({ userAgent: navigator.userAgent, chrome, android, standalone });
}

/** A test cut off (closed mid-copy) leaves copies: delete them first. */
async function deleteLeftovers() {
  if (!navigator.storage?.getDirectory) return;
  try {
    const root = await navigator.storage.getDirectory();
    const dir = await root.getDirectoryHandle(COPY_DIR);
    let n = 0;
    for await (const name of dir.keys()) if (name) n += 1;
    await root.removeEntry(COPY_DIR, { recursive: true });
    lines.push(`Deleted ${n} ${n === 1 ? "copy" : "copies"} left by an earlier test.`);
  } catch {
    // None left.
  }
}

async function startTest(chooserId, files) {
  const t0 = performance.now();
  const pickedAt = Date.now();
  const mode = document.querySelector("input[name=mode]:checked").value;
  const chooser = CHOOSERS[chooserId];
  const n = ++tests;
  const at = () => performance.now() - t0;
  const log = (text) => {
    lines.push(`  ${since(at())} ${text}`);
    render();
  };
  const total = files.reduce((s, f) => s + f.size, 0);
  const notJpeg = files.filter((f) => f.type !== "image/jpeg").length;
  lines.push(`Test ${n} · ${chooser.label} · ${MODES[mode]}`);
  lines.push(`  picked ${files.length} · ${mb(total)}${notJpeg ? ` · ${notJpeg} not JPEG` : ""}`);
  lines.push(`  names: ${namePatterns(files.map((f) => f.name))} · first: ${files.slice(0, 3).map((f) => f.name).join(", ")}`);
  lines.push(`  ${datesLine(files.map((f) => f.lastModified), pickedAt)}`);
  render();
  lastPick = { n, chooser: chooserId, files, meta: files.map(({ name, size, lastModified }) => ({ name, size, lastModified })) };

  const state = { n, label: chooser.label, phase: "", done: 0, total: files.length, left: 0, at };
  running = state;
  stopRequested = false;
  setBusy(true);
  const ticker = setInterval(showNow, 500);
  const onVisibility = () => {
    if (document.visibilityState === "visible") {
      log("back on screen");
    } else {
      state.left += 1;
      log("left the screen");
    }
  };
  document.addEventListener("visibilitychange", onVisibility);
  const wake = holdWakeLock((s, error) => {
    if (s === "refused" || s === "unsupported") log(`screen wake lock ${s}${error ? ` (${errorName(error)})` : ""}`);
  });
  try {
    if (mode === "wait") {
      state.phase = "waiting";
      await pause(TIMING.waitMs);
    }
    if (stopRequested) {
      // Nothing more.
    } else if (mode === "copy") {
      await copyAll(files, log, state);
    } else {
      await prepareAll(files, log, state);
    }
  } catch (error) {
    log(`stopped by an error (${errorName(error)})`);
  } finally {
    wake.stop();
    clearInterval(ticker);
    document.removeEventListener("visibilitychange", onVisibility);
    log(`${stopRequested ? "stopped" : "ended"} · left the screen ${state.left} ${state.left === 1 ? "time" : "times"}`);
    running = null;
    setBusy(false);
  }
}

/**
 * As ShootScreen's loop: one photo at a time; a photo that can't be read
 * (NotReadableError) checks every picked photo and drops those it can't
 * read, then carries on with the rest.
 */
async function prepareAll(files, log, state) {
  state.phase = "prepared";
  log(`preparing ${files.length}`);
  const dropped = new Set();
  const c = { prepared: 0, too_large: 0, unprepared: 0 };
  let ms = 0;
  for (let i = 0; i < files.length; i += 1) {
    if (stopRequested) break;
    if (dropped.has(i)) continue;
    const result = await preparePhoto(files[i], `${i + 1}.jpg`);
    if (result.status === "lost") {
      const ok = await readableFiles(files);
      const pending = [];
      for (let j = i; j < files.length; j += 1) if (!dropped.has(j)) pending.push(j);
      const pendingOk = pending.filter((j) => ok[j] && j !== i).length;
      log(`photo ${i + 1} can't be read (NotReadableError) after ${c.prepared} prepared · readable now: ` +
          `${count(ok)} of ${files.length}; ${pendingOk} of ${pending.length} still to prepare`);
      for (const j of pending) if (!ok[j] || j === i) dropped.add(j);
      continue;
    }
    c[result.status] += 1;
    ms += result.ms;
    state.done = c.prepared;
  }
  const others = [
    c.too_large && `${c.too_large} too large`,
    c.unprepared && `${c.unprepared} couldn't be prepared`,
    dropped.size && `${dropped.size} couldn't be read`,
  ].filter(Boolean);
  const each = c.prepared ? ` · ${(ms / c.prepared / 1000).toFixed(1)} s a photo` : "";
  log(`prepared ${c.prepared} of ${files.length}${others.map((o) => ` · ${o}`).join("")}${each}`);
  log(`readable at the end: ${count(await readableFiles(files))} of ${files.length}`);
}

const ends = async (blob) => {
  const n = Math.min(16, blob.size);
  const [head, tail] = await Promise.all([blob.slice(0, n).arrayBuffer(), blob.slice(blob.size - n).arrayBuffer()]);
  return `${new Uint8Array(head)}|${new Uint8Array(tail)}`;
};

/**
 * Copies each original into OPFS, 2 at a time, as the proposed design would
 * (V2-PLAN §11.2): times it, checks each copy (same size, same first and last
 * 16 bytes), then watches whether the originals stay readable until the pick
 * is a minute old. The copies are always deleted.
 */
async function copyAll(files, log, state) {
  const need = files.reduce((s, f) => s + f.size, 0);
  if (!navigator.storage?.getDirectory) {
    log("not copied: this browser has no private file storage (OPFS)");
    return;
  }
  const { quota = 0, usage = 0 } = await navigator.storage.estimate();
  if (quota - usage < need * 1.05 + 50e6) {
    log(`not copied: needs ${mb(need)}, ${mb(Math.max(0, quota - usage))} free for PhotoRank`);
    return;
  }
  const root = await navigator.storage.getDirectory();
  try {
    const dir = await root.getDirectoryHandle(COPY_DIR, { create: true });
    state.phase = "copied";
    log(`copying ${files.length}, 2 at a time`);
    const t = performance.now();
    let next = 0;
    let copied = 0;
    let intact = 0;
    let bytes = 0;
    let failed = null;
    const copyOne = async (i) => {
      const handle = await dir.getFileHandle(String(i + 1), { create: true });
      await files[i].stream().pipeTo(await handle.createWritable());
      const copy = await handle.getFile();
      return copy.size === files[i].size && (await ends(copy)) === (await ends(files[i]));
    };
    const worker = async () => {
      while (next < files.length && !failed && !stopRequested) {
        const i = next;
        next += 1;
        try {
          if (await copyOne(i)) intact += 1;
          copied += 1;
          bytes += files[i].size;
          state.done = copied;
        } catch (error) {
          failed ??= { i, error };
        }
      }
    };
    await Promise.all([worker(), worker()]);
    const s = Math.max(0.001, (performance.now() - t) / 1000);
    if (failed) {
      log(`copy stopped at photo ${failed.i + 1} (${errorName(failed.error)}) · readable now: ` +
          `${count(await readableFiles(files))} of ${files.length}`);
    }
    log(`copied ${copied} of ${files.length} · ${mb(bytes)} in ${s.toFixed(1)} s · ${Math.round(bytes / 1e6 / s)} MB/s · ` +
        `${intact} of ${copied} intact`);
    state.phase = "originals readable";
    let last = null;
    while (!stopRequested && state.at() < TIMING.watchUntilMs) {
      const ok = count(await readableFiles(files));
      state.done = ok;
      if (ok !== last) log(`originals readable: ${ok} of ${files.length}`);
      last = ok;
      await pause(TIMING.probeMs);
    }
    log(`originals readable at the end: ${count(await readableFiles(files))} of ${files.length}`);
  } finally {
    let gone = true;
    await root.removeEntry(COPY_DIR, { recursive: true }).catch((error) => {
      gone = error?.name === "NotFoundError";
    });
    const after = await navigator.storage.estimate().catch(() => ({}));
    log(gone
      ? `copies deleted · PhotoRank now uses ${mb(after.usage ?? 0)} on this phone`
      : "couldn't delete the copies: open this page again to delete them");
  }
}

/** The same photos picked again: what matches the last test's pick, and what can be read now. */
async function onRepick(chooserId, files) {
  const before = lastPick;
  const r = compareRepick(before.meta, files);
  const [okNew, okOld] = await Promise.all([readableFiles(files), readableFiles(before.files)]);
  lines.push(`Re-pick after test ${before.n} · ${CHOOSERS[chooserId].label}`);
  lines.push(`  picked ${r.picked} · ${r.matched} match test ${before.n} by name and size, ${r.newDate} of them with a new date · ` +
             `${r.notBefore} not in test ${before.n}`);
  lines.push(`  readable now: ${count(okNew)} of ${files.length} just picked; ${count(okOld)} of ${before.files.length} from test ${before.n}`);
  render();
}

for (const [id, chooser] of Object.entries(CHOOSERS)) {
  $(`pick-${id}`).addEventListener("click", () => {
    repicking = false;
    chooser.input.click();
  });
  chooser.input.addEventListener("change", (e) => {
    const files = Array.from(e.target.files ?? []);
    e.target.value = "";
    const again = repicking;
    repicking = false;
    if (!files.length || running) return;
    if (again && lastPick) onRepick(id, files);
    else startTest(id, files);
  });
}
$("repick").addEventListener("click", () => {
  if (!lastPick || running) return;
  repicking = true;
  CHOOSERS[lastPick.chooser].input.click();
});
$("stop").addEventListener("click", () => {
  stopRequested = true;
  for (const wake of [...wakers]) wake();
});
$("copy").addEventListener("click", async () => {
  const button = $("copy");
  try {
    await navigator.clipboard.writeText($("results").textContent);
    button.textContent = "Copied";
  } catch {
    window.getSelection()?.selectAllChildren($("results"));
    button.textContent = "Selected: copy it";
  }
  setTimeout(() => {
    button.textContent = "Copy results";
  }, 2000);
});

(async () => {
  header = `PhotoRank pick test · ${new Date().toISOString().slice(0, 16).replace("T", " ")} UTC · ${await describeBrowser()}`;
  await deleteLeftovers();
  render();
  setBusy(false);
})();
