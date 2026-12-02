// Full shoot's state on the phone, as plain data (docs/V2-PLAN.md §9.5): no
// browser APIs, so it runs under Node (tests/test_shoot_logic.py).
//
// The shoot record, stored as "current" in IndexedDB (lib/shootStore.js):
//   format_version    FORMAT_VERSION when saved; any other value is never read (§9.8)
//   grouping_version  lib/group.js's GROUPING_VERSION when grouped
//   shoot_id          32 random hex characters
//   created_at        when the first photos were picked (ms): the 7-day clock (§9.5)
//   status            "preparing" | "grouped" ("preparing" again while a later pick is prepared)
//   files             one entry per picked photo, in pick order:
//                     {name, size, lastModified, type, upload_name, status}
//                     status: "pending" | "prepared" | "too_large" | "unprepared" | "not_jpeg"
//                     (B2a's entries also carry a `key`; nothing reads it)
//   details           what failed, per photo: {name, type, size, failures: [{stage, error}]}
//   notes             what failed, not tied to a photo (wake lock, persist): [{stage, error}]
//   grouping          lib/group.js groupPhotos() without its per-pair records, or null
//   stats             prepare timings and decoders, for the Debug section; also
//                     picks [photos each pick added], repicks [{picked, matched,
//                     new_dates, other, added}], stops [{prepared, last_seen,
//                     discarded}] and access_lost, one per access check
//                     [{prepared, cause, focus_lost, picks: [{age_s, readable, of}]}]
//                     (PR #34's shoots also carry paused, a count; nothing reads
//                     it; shoots before PR #36 have no picks, and repicks no added)
// Each prepared photo's shrunk copy, thumbnail and fingerprints are a record
// in the "photos" store, keyed by upload_name.

import { GROUPING_VERSION } from "./group.js";
import { uploadNames } from "./uploadNames.js";

export const FORMAT_VERSION = 1;

/** A new shoot ID: 32 lowercase hex characters (V2-PLAN §10.1). */
export function newShootId(cryptoImpl = globalThis.crypto) {
  return cryptoImpl.randomUUID().replaceAll("-", "");
}

/**
 * The identity of a picked photo across picks and re-picks: (name, size).
 * Not its date: Android's photo picker can give the same photo a different
 * lastModified on every pick, so a re-pick after a kill matched nothing
 * (LEARNINGS 2026-11-30). Works on a File and on a stored entry alike.
 */
export function fileKey(f) {
  return `${f.name}\u0000${f.size}`;
}

/** Full shoot takes JPEG only (V2-PLAN §9.11). */
export function isJpeg(f) {
  // By type when there is one; by extension only when the picker gives none.
  return f.type === "image/jpeg" || (!f.type && /\.jpe?g$/i.test(f.name));
}

/**
 * Add a pick to the list, skipping files already in it.
 * @returns {{files, added: number, duplicates: number, notJpeg: number}}
 *   New entries get their upload names; existing ones keep theirs.
 */
export function addPicks(files, picked) {
  const seen = new Set(files.map(fileKey));
  const added = [];
  let duplicates = 0;
  for (const f of picked) {
    const key = fileKey(f);
    if (seen.has(key)) {
      duplicates += 1;
      continue;
    }
    seen.add(key);
    added.push({
      name: f.name, size: f.size, lastModified: f.lastModified, type: f.type || "",
      status: isJpeg(f) ? "pending" : "not_jpeg",
    });
  }
  const all = [...files, ...added];
  // uploadNames works in order, so names already given never change.
  const names = uploadNames(all.map((f) => f.name));
  return {
    files: all.map((f, i) => ({ ...f, upload_name: f.upload_name ?? names[i] })),
    added: added.length,
    duplicates,
    notJpeg: added.filter((f) => f.status === "not_jpeg").length,
  };
}

/** A shoot about to be prepared. */
export function newShoot(files, now, id = newShootId()) {
  return {
    format_version: FORMAT_VERSION,
    grouping_version: GROUPING_VERSION,
    shoot_id: id,
    created_at: now,
    status: "preparing",
    files,
    details: [],
    notes: [],
    grouping: null,
    stats: {
      prepare_ms: [], decoders: {}, segments: {}, checked: 0, passed: 0, largest_original: 0,
      picks: [], repicks: [], stops: [], access_lost: [],
    },
  };
}

/** null if this build can read the stored shoot; else "older" or "newer". */
export function versionProblem(shoot) {
  if (shoot.format_version === FORMAT_VERSION && shoot.grouping_version === GROUPING_VERSION) return null;
  const v = Number(shoot.format_version);
  if (Number.isFinite(v) && v > FORMAT_VERSION) return "newer";
  return "older";
}

/** The message for versionProblem() (V2-PLAN §9.5, the owner's wording). */
export function versionMessage(problem) {
  return `This shoot was saved by ${problem === "newer" ? "a newer" : "an older"} version`;
}

export function isExpired(shoot, now, retentionMs) {
  return now - shoot.created_at >= retentionMs;
}

export function counts(shoot) {
  const by = (s) => shoot.files.filter((f) => f.status === s).length;
  const jpegs = shoot.files.filter((f) => f.status !== "not_jpeg").length;
  return {
    total: shoot.files.length, jpegs, prepared: by("prepared"), pending: by("pending"),
    leftOut: shoot.files.length - by("prepared") - by("pending"),
  };
}

/**
 * Match a re-pick to the shoot (after a kill, or when Android took back
 * access), by fileKey(): (name, size).
 * @returns {{handles: Map<string, File>, picked: number, matched: number, pending: number,
 *   prepared: number, other: number, others: File[], newDates: number}}
 *   `handles` maps upload names to the new files. Of the photos matched,
 *   `pending` are still to prepare and `prepared` are done; `newDates` came
 *   back with a different lastModified (kept for the Debug section). `other`
 *   counts picked files that aren't in this shoot, and `others` are those
 *   files, each once, so the screen can offer to add them (the owner,
 *   2026-12-03).
 */
export function matchRepick(shoot, picked) {
  const byKey = new Map(shoot.files.map((f) => [fileKey(f), f]));
  const handles = new Map();
  let pending = 0;
  let prepared = 0;
  let other = 0;
  let newDates = 0;
  const others = new Map();
  for (const file of picked) {
    const entry = byKey.get(fileKey(file));
    if (!entry) {
      other += 1;
      if (!others.has(fileKey(file))) others.set(fileKey(file), file);
      continue;
    }
    if (!handles.has(entry.upload_name)) {
      handles.set(entry.upload_name, file);
      if (entry.status === "pending") pending += 1;
      if (entry.status === "prepared") prepared += 1;
      if (file.lastModified !== entry.lastModified) newDates += 1;
    }
  }
  return { handles, picked: picked.length, matched: handles.size, pending, prepared, other, others: [...others.values()], newDates };
}

/**
 * Where a paused run stands, given which photos have a file to read now.
 * @param {(uploadName: string) => boolean} hasFile
 * @returns {{jpegs: number, prepared: number, ready: number, missing: number}}
 *   `ready`: still to prepare, and picked again; `missing`: still to prepare,
 *   not picked again.
 */
export function resumeState(shoot, hasFile) {
  const pending = shoot.files.filter((f) => f.status === "pending");
  const ready = pending.filter((f) => hasFile(f.upload_name)).length;
  const c = counts(shoot);
  return { jpegs: c.jpegs, prepared: c.prepared, ready, missing: pending.length - ready };
}

/**
 * What Debug keeps from each access check (V2-PLAN §9.8): why the run
 * checked, and how many of the photos still to prepare could still be read,
 * by pick.
 * @param {object} a
 * @param {number} a.prepared  photos prepared when it checked
 * @param {"left"|"read"} a.cause  "left": the app went off screen while
 *   preparing (checked on its return); "read": a photo couldn't be read
 * @param {boolean} a.focusLost  the window lost focus during the run (a
 *   notification shade or a screenshot may take focus without hiding the page)
 * @param {Array<{pick: number, pickedAt: number, readable: boolean}>} a.probes
 *   one per photo still to prepare that had a file
 * @param {number} a.now
 * @returns {{prepared, cause, focus_lost, picks: Array<{age_s, readable, of}>}}
 *   picks oldest first; no names, no file details.
 */
export function accessRecord({ prepared, cause, focusLost, probes, now }) {
  const byPick = new Map();
  for (const p of probes) {
    const g = byPick.get(p.pick) ?? { pick: p.pick, age_s: Math.max(0, Math.round((now - p.pickedAt) / 1000)), readable: 0, of: 0 };
    g.of += 1;
    if (p.readable) g.readable += 1;
    byPick.set(p.pick, g);
  }
  const picks = [...byPick.values()].sort((a, b) => a.pick - b.pick).map(({ age_s, readable, of }) => ({ age_s, readable, of }));
  return { prepared, cause, focus_lost: Boolean(focusLost), picks };
}

/** One accessRecord() as Debug's text: "after 0 prepared, on screen; readable: 0 of 100 picked 45 s before, ..." */
export function accessSummary(r) {
  const ago = (s) => (s >= 120 ? `${Math.round(s / 60)} min` : `${s} s`);
  const where = r.cause === "left" ? "off screen" : `on screen${r.focus_lost ? " (focus lost first)" : ""}`;
  const picks = r.picks.length ? r.picks.map((p) => `${p.readable} of ${p.of} picked ${ago(p.age_s)} before`).join(", ") : "none to check";
  return `after ${r.prepared} prepared, ${where}; ${r.cause === "left" ? "on return, " : ""}readable: ${picks}`;
}

/** The room a shoot needs on the phone, in bytes (V2-PLAN §9.5). */
export function storageNeed(files, perPhoto, originalsReserved) {
  const jpegs = files.filter((f) => f.status !== "not_jpeg");
  const largest = Math.max(0, ...jpegs.map((f) => f.size));
  return jpegs.length * perPhoto + originalsReserved * largest;
}

/** lib/group.js input from the stored photo records. */
export function features(records) {
  return records.map((r) => ({
    photo_id: r.photo_id, captured_at_ms: r.captured_at_ms, time_source: r.time_source,
    dhash: r.dhash, hist: r.hist,
  }));
}

/** The sets, in shooting order: s01, s02, ... (V2-PLAN §9.2 step 3). */
export function setsFromGrouping(grouping) {
  const width = Math.max(2, String(grouping.groups.length).length);
  return grouping.groups.map((g, i) => ({
    set_id: `s${String(i + 1).padStart(width, "0")}`,
    photo_ids: g.photo_ids,
    boundary_before: g.boundary_before,
  }));
}

/**
 * The text the boundary fingerprint hashes: one line per set, "<photos>
 * <first photo's capture time in ms>", or its name when it has no capture
 * time. Not names alone: Android's picker names a photo 1000312108.jpg where
 * the camera and the CLI say DSC00005.JPG, so the same sets would hash
 * differently (LEARNINGS 2026-11-30). scripts/phone_parity.py computes the same.
 * @param {(photoId: string) => number|null} timeOf  a photo's captured_at_ms
 */
export function boundaryText(grouping, timeOf) {
  return grouping.groups.map((g) => `${g.photo_ids.length} ${timeOf(g.photo_ids[0]) ?? g.photo_ids[0]}`).join("\n");
}

/** First 8 hex characters of SHA-256 of boundaryText(): compared with the CLI's (V2-PLAN §12.5). */
export async function boundaryFingerprint(grouping, timeOf, subtle = globalThis.crypto.subtle) {
  const digest = await subtle.digest("SHA-256", new TextEncoder().encode(boundaryText(grouping, timeOf)));
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("").slice(0, 8);
}

/** A boundary's reason for people: "Time gap · 2 min 22 s", "Time + visual · 18 s", ... */
export function reasonLabel(before) {
  const gap = (s) => (s >= 60 ? `${Math.floor(s / 60)} min ${Math.round(s % 60)} s` : `${Math.round(s)} s`);
  const withGap = (label) => (before.dt_s === null || before.dt_s === undefined ? label : `${label} · ${gap(before.dt_s)}`);
  switch (before.reason) {
    case "start": return "First set";
    case "time_gap": return withGap("Time gap");
    case "time+visual": return withGap("Time + visual");
    case "visual_change": return withGap("Visual change");
    case "visual_only": return "Visual change (no capture times)";
    case "max_size": return "Split: over 20 photos";
    default: return before.reason ?? "";
  }
}

/** {count, mean, median, max} of prepare times in ms, or null. */
export function timingStats(ms) {
  if (!ms.length) return null;
  const sorted = [...ms].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  const median = sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
  const mean = sorted.reduce((s, x) => s + x, 0) / sorted.length;
  return { count: sorted.length, mean: Math.round(mean), median: Math.round(median), max: Math.round(sorted.at(-1)) };
}

/** Failures counted by stage, for the Details summary: [[stage, photos], ...]. */
export function stageCounts(details) {
  const tally = new Map();
  for (const d of details) {
    for (const stage of new Set(d.failures.map((f) => f.stage))) tally.set(stage, (tally.get(stage) ?? 0) + 1);
  }
  return [...tally.entries()];
}

/** An error as plain data that IndexedDB can store and describeError() can show. */
export function plainError(error) {
  if (error && typeof error === "object") {
    return { name: typeof error.name === "string" ? error.name : "", message: typeof error.message === "string" ? error.message : String(error) };
  }
  return error === undefined || error === null ? null : String(error);
}
