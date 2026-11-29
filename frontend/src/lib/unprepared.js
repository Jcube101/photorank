// Wording for photos that couldn't be prepared for upload, so were not sent:
// compression failed and they are not a JPEG whose metadata can be stripped
// (compress.js), e.g. a HEIC this browser can't decode.

/** "a", "a and b", "a, b and c". */
export function listNames(names) {
  if (names.length <= 1) return names.join("");
  return `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
}

/** The error when fewer than `min` photos are left to rank. */
export function tooFewMessage(names, left, min) {
  const rest = left === 0 ? "no photos are" : left === 1 ? "only 1 photo is" : `only ${left} photos are`;
  return `Couldn't prepare ${listNames(names)} for upload, so ${rest} left to rank. PhotoRank needs at least ${min}.`;
}

// ── The "Details" line ─────────────────────────────────────────────────────
// For each photo that couldn't be prepared: its type and size, and every
// stage that failed with the browser's own error (compress.js), so a failure
// seen only on a phone can be read off its screen. It stays on the phone:
// nothing here is sent, logged or stored.

/** "InvalidStateError: The source image could not be decoded." from anything thrown. */
export function describeError(error) {
  if (typeof error === "string") return error;
  if (error && typeof error === "object") {
    const name = typeof error.name === "string" ? error.name : "";
    const message = typeof error.message === "string" ? error.message : "";
    if (name && message) return `${name}: ${message}`;
    if (name || message) return name || message;
  }
  if (error === undefined || error === null) return "failed, no error given";
  return String(error);
}

/** "4.2 MB", "880 KB", "512 bytes". */
export function formatSize(bytes) {
  if (!Number.isFinite(bytes)) return "size unknown";
  if (bytes < 1024) return `${bytes} bytes`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/**
 * One photo's details, ready to show.
 * @param {{name: string, type?: string, size?: number,
 *          failures: Array<{stage: string, error: unknown}>}} photo
 * @returns {{name: string, file: string, steps: Array<{stage: string, error: string}>}}
 */
export function prepDetail(photo) {
  return {
    name: photo.name,
    file: `${photo.type || "no file type"} · ${formatSize(photo.size)}`,
    steps: photo.failures.map((f) => ({ stage: f.stage, error: describeError(f.error) })),
  };
}

/**
 * Every photo's details, each photo once and each failed stage once, in the
 * order first seen. Entries for the same photo (same upload name) are merged:
 * the owner's phone once listed 1000332265.jpg twice.
 * @returns {Array<{name: string, file: string, steps: Array<{stage: string, error: string}>}>}
 */
export function prepDetailList(photos) {
  const byName = new Map();
  for (const photo of photos ?? []) {
    const d = prepDetail(photo);
    const seen = byName.get(d.name);
    if (seen) seen.steps.push(...d.steps);
    else byName.set(d.name, d);
  }
  for (const d of byName.values()) {
    d.steps = d.steps.filter(
      (s, i, all) => all.findIndex((t) => t.stage === s.stage && t.error === s.error) === i,
    );
  }
  return [...byName.values()];
}

// ── Photos the browser can no longer read ──────────────────────────────────
// Android gives the app read access to each photo picked, and can take it
// back (seen 2026-11-29, after a failed prepare). Every read of such a File
// then fails with NotReadableError, and the decoders fail too, in their own
// words, because they get no bytes. Trying again with the same File objects
// can't help: only picking the photos again gives the app access again.

export const LOST_ACCESS_MESSAGE = "Android lost access to these photos — pick them again.";

/** True when every photo that couldn't be prepared failed because the browser
 *  could no longer read it (a NotReadableError at any stage). */
export function lostAccess(photos) {
  return Boolean(photos?.length) && photos.every((p) =>
    (p.failures ?? []).some((f) => f?.error && typeof f.error === "object" && f.error.name === "NotReadableError"));
}

/**
 * The browser, e.g. "Chrome 142 · Android · 8 GB memory", from a navigator-like
 * object. The reduced user agent gives only the major version.
 */
export function browserSummary(nav) {
  const ua = nav?.userAgent ?? "";
  // Client hints list "Chromium" and a decoy "Not A Brand" beside the real one.
  const brands = (nav?.userAgentData?.brands ?? []).filter((b) => !/Not.?A.?Brand/i.test(b.brand));
  const brand = brands.find((b) => b.brand !== "Chromium") ?? brands[0];
  const fromUa = ua.match(/(SamsungBrowser|Firefox|Chrome|Version)\/(\d+)/);
  const version = brand
    ? `${brand.brand.replace(/^Google /, "")} ${brand.version}`
    : fromUa
      ? `${fromUa[1] === "Version" ? "Safari" : fromUa[1]} ${fromUa[2]}`
      : "Unknown browser";
  const os = /Android/.test(ua) ? "Android" : /iPhone|iPad/.test(ua) ? "iOS" : null;
  const memory = Number.isFinite(nav?.deviceMemory) ? `${nav.deviceMemory} GB memory` : null;
  return [version, os, memory].filter(Boolean).join(" · ");
}
