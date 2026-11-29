// Boundary detection on the phone: a port of core/group.py (docs/V2-PLAN.md §7).
//
// One decision per adjacent pair of photos, boundary or not, from the capture
// time gap (dt), the dHash distance (dh) and the HSV-histogram distance (dc),
// then a post-pass that merges one-photo groups and splits oversized ones.
// Every boundary records why it fired.
//
// It must reproduce tests/fixtures/grouping_golden.json exactly, as
// core/group.py does (tests/test_group_js.py). Change the two together, and
// bump GROUPING_VERSION. The adaptive time rule (core/group.py TIME_RULE) is
// not ported: it is off by default and not part of the fixture.
//
// No imports, so it runs under Node.

export const GROUPING_VERSION = "2";

export const THRESHOLDS = Object.freeze({
  T_SOFT: 15, // s. Below this, frames are presumed same-set.
  T_HARD: 90, // s. At or above this, presumed a new set.
  H_SAME: 6, // dHash distance for near-identical framing.
  C_SAME: 0.08, // histogram distance for the same scene colours.
  H_LOW: 10, // moderate structural change.
  C_LOW: 0.15, // moderate colour change.
  H_HIGH: 24, // strong structural change.
  C_HIGH: 0.35, // strong colour change.
  MIN_GROUP: 2, // groups smaller than this are merged into a neighbour.
  MAX_GROUP: 20, // larger groups are split. Also the one-call Gemini cap.
  FAST_RULE: "and", // rule 4 combinator: "and" | "or" | "dh".
});

const FAST_RULES = ["and", "or", "dh"];
const EXIF_SOURCES = ["exif_subsec", "exif"];

/** THRESHOLDS with overrides applied. Throws on an unknown or invalid value. */
export function resolveThresholds(overrides = {}) {
  const unknown = Object.keys(overrides).filter((k) => !(k in THRESHOLDS));
  if (unknown.length) throw new Error(`Unknown grouping thresholds: ${unknown.sort()}`);
  const th = { ...THRESHOLDS, ...overrides };
  if (!FAST_RULES.includes(th.FAST_RULE)) throw new Error(`FAST_RULE must be one of ${FAST_RULES}`);
  if (!(th.T_SOFT >= 0 && th.T_SOFT <= th.T_HARD)) throw new Error("Thresholds need 0 <= T_SOFT <= T_HARD");
  if (th.MIN_GROUP < 1) throw new Error("MIN_GROUP must be at least 1");
  if (th.MAX_GROUP < 2 * th.MIN_GROUP) throw new Error("MAX_GROUP must be at least 2 x MIN_GROUP");
  return th;
}

// ── Pair distances ──────────────────────────────────────────────────────────

export function hamming(a, b) {
  let x = BigInt(`0x${a}`) ^ BigInt(`0x${b}`);
  let n = 0;
  while (x) {
    n += Number(x & 1n);
    x >>= 1n;
  }
  return n;
}

function hexBytes(hex) {
  const out = new Array(hex.length / 2);
  for (let i = 0; i < out.length; i++) out[i] = parseInt(hex.slice(2 * i, 2 * i + 2), 16);
  return out;
}

/** 1 - intersection of the two L1-normalised histograms. 0 = identical. */
export function histDistance(histA, histB) {
  const a = hexBytes(histA);
  const b = hexBytes(histB);
  const sumA = a.reduce((s, x) => s + x, 0);
  const sumB = b.reduce((s, x) => s + x, 0);
  if (sumA === 0 || sumB === 0) return 1.0;
  // Integer numerator, as in core/group.py, so both agree to the last bit.
  let overlap = 0;
  for (let i = 0; i < a.length; i++) overlap += Math.min(a[i] * sumB, b[i] * sumA);
  return 1.0 - overlap / (sumA * sumB);
}

function clock(f) {
  if (f.captured_at_ms === null || f.captured_at_ms === undefined) return null;
  if (EXIF_SOURCES.includes(f.time_source)) return "exif";
  if (f.time_source === "file_mtime") return "mtime";
  return null;
}

/** [dt, dh, dc] for two adjacent photos. Any of them may be null. */
export function pairDistances(a, b) {
  let dt = null;
  const c = clock(a);
  if (c !== null && c === clock(b)) dt = Math.abs(b.captured_at_ms - a.captured_at_ms) / 1000;
  let dh = null;
  let dc = null;
  if (a.dhash && b.dhash && a.hist && b.hist) {
    dh = hamming(a.dhash, b.dhash);
    dc = histDistance(a.hist, b.hist);
  }
  return [dt, dh, dc];
}

// ── Decision table (§7.3, with §7.4's missing-data rows) ────────────────────

/** [boundary, reason, rule] for one pair: reason is null when there is no boundary. */
export function decidePair(dt, dh, dc, th = THRESHOLDS) {
  const hasTime = dt !== null;
  const hasVisual = dh !== null && dc !== null;
  if (!hasTime && !hasVisual) return [false, null, "no_data"];
  if (!hasVisual) return dt >= th.T_HARD ? [true, "time_gap", "time_only"] : [false, null, "time_only"];
  if (!hasTime) {
    return dh >= th.H_LOW && dc >= th.C_LOW
      ? [true, "visual_only", "visual_only"]
      : [false, null, "visual_only"];
  }
  if (dt >= th.T_HARD) {
    if (dh <= th.H_SAME && dc <= th.C_SAME) return [false, null, "2"]; // long pause, same set resumed
    return [true, "time_gap", "1"];
  }
  if (dt >= th.T_SOFT) {
    return dh >= th.H_LOW || dc >= th.C_LOW ? [true, "time+visual", "3"] : [false, null, "5"];
  }
  let fired;
  if (th.FAST_RULE === "and") fired = dh >= th.H_HIGH && dc >= th.C_HIGH;
  else if (th.FAST_RULE === "or") fired = dh >= th.H_HIGH || dc >= th.C_HIGH;
  else fired = dh >= th.H_HIGH;
  return fired ? [true, "visual_change", "4"] : [false, null, "5"];
}

// ── Ordering and grouping ───────────────────────────────────────────────────

// Python compares strings by code point; JS's < compares UTF-16 units.
function compareCodePoints(a, b) {
  const x = Array.from(a);
  const y = Array.from(b);
  for (let i = 0; i < Math.min(x.length, y.length); i++) {
    const d = x[i].codePointAt(0) - y[i].codePointAt(0);
    if (d) return d;
  }
  return x.length - y.length;
}

/** [ordered, order]: by (capture time, name) if every photo has an EXIF time, else by name. */
export function orderPhotos(features) {
  if (features.length && features.every((f) => clock(f) === "exif")) {
    const ordered = [...features].sort(
      (a, b) => a.captured_at_ms - b.captured_at_ms || compareCodePoints(a.photo_id, b.photo_id),
    );
    return [ordered, "capture_time"];
  }
  return [[...features].sort((a, b) => compareCodePoints(a.photo_id, b.photo_id)), "filename"];
}

function visualDistance(pair) {
  if (pair.dh === null || pair.dc === null) return 0.0;
  return pair.dh + 64 * pair.dc;
}

function runs(boundaries) {
  const out = [];
  let start = 0;
  boundaries.forEach((isBoundary, i) => {
    if (isBoundary) {
      out.push([start, i + 1]);
      start = i + 1;
    }
  });
  out.push([start, boundaries.length + 1]);
  return out;
}

const isHardGap = (pair, th) => pair.dt !== null && pair.dt >= th.T_HARD;

function mergeSmallGroups(pairs, boundaries, th) {
  let changed = true;
  while (changed) {
    changed = false;
    for (const [start, end] of runs(boundaries)) {
      if (end - start >= th.MIN_GROUP) continue;
      const sides = [];
      if (start > 0) sides.push(start - 1);
      if (end - 1 < pairs.length) sides.push(end - 1);
      if (!sides.length || sides.every((i) => isHardGap(pairs[i], th))) continue;
      // The smaller visual distance; ties go to the earlier pair.
      let target = sides[0];
      for (const i of sides.slice(1)) {
        const d = visualDistance(pairs[i]);
        const t = visualDistance(pairs[target]);
        if (d < t || (d === t && i < target)) target = i;
      }
      boundaries[target] = false;
      pairs[target].merged = true;
      changed = true;
      break;
    }
  }
}

function splitLargeGroups(pairs, boundaries, th) {
  let changed = true;
  while (changed) {
    changed = false;
    for (const [start, end] of runs(boundaries)) {
      if (end - start <= th.MAX_GROUP) continue;
      const middle = (start + end - 2) / 2;
      // The largest distance; ties go to the cut nearest the middle, then the earlier one.
      let cut = null;
      for (let i = start + th.MIN_GROUP - 1; i < end - th.MIN_GROUP; i++) {
        if (cut === null) {
          cut = i;
          continue;
        }
        const d = visualDistance(pairs[i]);
        const c = visualDistance(pairs[cut]);
        const closer = Math.abs(i - middle) < Math.abs(cut - middle);
        const sameDistance = Math.abs(i - middle) === Math.abs(cut - middle);
        if (d > c || (d === c && (closer || (sameDistance && i < cut)))) cut = i;
      }
      boundaries[cut] = true;
      pairs[cut].forced = true;
      changed = true;
      break;
    }
  }
}

/**
 * Python's round(x, n): correctly rounded, exact ties to even. Ties need x to
 * be an exact binary fraction (1/32 = 0.03125 at 4 places), so they are
 * found in x's exact decimal expansion. Display only: no decision uses it.
 */
export function pyRound(x, n) {
  if (!Number.isFinite(x)) return x;
  const exact = Math.abs(x).toFixed(n + 30);
  const [whole, frac] = exact.split(".");
  if (frac.slice(n) !== `5${"0".repeat(29)}`) return Number(x.toFixed(n));
  const kept = BigInt(whole + frac.slice(0, n));
  const even = kept % 2n === 0n ? kept : kept + 1n;
  const s = even.toString().padStart(n + 1, "0");
  const value = Number(n ? `${s.slice(0, -n)}.${s.slice(-n)}` : s);
  return x < 0 ? -value : value;
}

function boundaryInfo(pair) {
  return {
    reason: pair.final_reason,
    dt_s: pair.dt === null ? null : pyRound(pair.dt, 3),
    dh: pair.dh,
    dc: pair.dc === null ? null : pyRound(pair.dc, 4),
  };
}

/** Distances for each adjacent pair of already-ordered photos. */
export function measurePairs(ordered) {
  const out = [];
  for (let i = 0; i + 1 < ordered.length; i++) {
    const [dt, dh, dc] = pairDistances(ordered[i], ordered[i + 1]);
    out.push({ a: ordered[i].photo_id, b: ordered[i + 1].photo_id, dt, dh, dc });
  }
  return out;
}

/**
 * Group a shoot into contiguous sets: core/group.py group_photos().
 * @param {Array<{photo_id, captured_at_ms, time_source, dhash, hist}>} features  Any order.
 * @param {object} [overrides]  Threshold overrides (the golden fixture's cases).
 * @returns {{grouping_version, thresholds, order, groups, pairs}}
 */
export function groupPhotos(features, overrides = {}) {
  const th = resolveThresholds(overrides);
  const [ordered, order] = orderPhotos(features);
  const photoIds = ordered.map((f) => f.photo_id);

  const pairs = measurePairs(ordered).map((m) => {
    const [boundary, reason, rule] = decidePair(m.dt, m.dh, m.dc, th);
    return { ...m, boundary, reason, rule };
  });
  const boundaries = pairs.map((p) => p.boundary);
  mergeSmallGroups(pairs, boundaries, th);
  splitLargeGroups(pairs, boundaries, th);

  pairs.forEach((pair, i) => {
    const isBoundary = boundaries[i];
    pair.final_boundary = isBoundary;
    if (!isBoundary) pair.final_reason = null;
    else if (pair.forced) pair.final_reason = "max_size";
    else pair.final_reason = pair.reason;
    pair.merged = Boolean(pair.merged) && !isBoundary;
    delete pair.forced;
  });

  const spans = photoIds.length ? runs(boundaries) : [];
  const width = Math.max(2, String(spans.length).length);
  const groups = spans.map(([start, end], k) => ({
    group_id: `g${String(k + 1).padStart(width, "0")}`,
    photo_ids: photoIds.slice(start, end),
    source: "auto",
    boundary_before: start === 0 ? { reason: "start" } : boundaryInfo(pairs[start - 1]),
  }));

  return { grouping_version: GROUPING_VERSION, thresholds: th, order, groups, pairs };
}
