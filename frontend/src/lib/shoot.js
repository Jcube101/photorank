// Full shoot's state on the phone, as plain data (docs/V2-PLAN.md §9.5): no
// browser APIs, so it runs under Node (tests/test_shoot_logic.py).
//
// The shoot record, stored as "current" in IndexedDB (lib/shootStore.js):
//   format_version    FORMAT_VERSION when saved; any other value is never read (§9.8)
//   grouping_version  lib/group.js's GROUPING_VERSION when grouped
//   shoot_id          32 random hex characters
//   created_at        when the photos were picked (ms): the 7-day clock (§9.5)
//   status            "preparing" | "grouped"
//   files             one entry per picked photo, in pick order:
//                     {key, name, size, lastModified, type, upload_name, status}
//                     status: "pending" | "prepared" | "too_large" | "unprepared" | "not_jpeg"
//   details           what failed, per photo: {name, type, size, failures: [{stage, error}]}
//   notes             what failed, not tied to a photo (wake lock, persist): [{stage, error}]
//   grouping          lib/group.js groupPhotos() without its per-pair records, or null
//   stats             prepare timings and decoders, for the Debug section
// Each prepared photo's shrunk copy, thumbnail and fingerprints are a record
// in the "photos" store, keyed by upload_name.

import { GROUPING_VERSION } from "./group.js";
import { uploadNames } from "./uploadNames.js";

export const FORMAT_VERSION = 1;

/** A new shoot ID: 32 lowercase hex characters (V2-PLAN §10.1). */
export function newShootId(cryptoImpl = globalThis.crypto) {
  return cryptoImpl.randomUUID().replaceAll("-", "");
}

/** The identity of a picked file across picks and re-picks: (name, size, lastModified). */
export function fileKey(f) {
  return `${f.name}\u0000${f.size}\u0000${f.lastModified}`;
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
  const seen = new Set(files.map((f) => f.key));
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
      key, name: f.name, size: f.size, lastModified: f.lastModified, type: f.type || "",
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
    stats: { prepare_ms: [], decoders: {}, segments: {}, checked: 0, passed: 0, largest_original: 0 },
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
 * access): by (name, size, lastModified) only.
 * @returns {{handles: Map<string, File>, matched: number, pending: number, other: number}}
 *   `handles` maps upload names to the new files; `pending` counts those still
 *   to prepare; `other` counts picked files that aren't in this shoot.
 */
export function matchRepick(shoot, picked) {
  const byKey = new Map(shoot.files.map((f) => [f.key, f]));
  const handles = new Map();
  let pending = 0;
  let other = 0;
  for (const file of picked) {
    const entry = byKey.get(fileKey(file));
    if (!entry) {
      other += 1;
      continue;
    }
    if (!handles.has(entry.upload_name)) {
      handles.set(entry.upload_name, file);
      if (entry.status === "pending") pending += 1;
    }
  }
  return { handles, matched: handles.size, pending, other };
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

/** The text the boundary fingerprint hashes: each set's first photo after the first set. */
export function boundaryText(grouping) {
  return grouping.groups.slice(1).map((g) => g.photo_ids[0]).join("\n");
}

/** First 8 hex characters of SHA-256 of boundaryText(): compared with the CLI's (V2-PLAN §12.5). */
export async function boundaryFingerprint(grouping, subtle = globalThis.crypto.subtle) {
  const digest = await subtle.digest("SHA-256", new TextEncoder().encode(boundaryText(grouping)));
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
