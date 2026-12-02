// The pick test's results as text (picktest.html; V2-PLAN §11.2, B2a's
// fourth try): what the owner copies off the phone. Names appear only as a
// pattern with digits as # and the first three; sizes only as a total; file
// dates only relative to the pick. Nothing here is sent anywhere.

/** "DSC00005.JPG" → "DSC#####.JPG". */
export function namePattern(name) {
  return name.replace(/\d/g, "#");
}

/** The commonest name patterns with counts: "DSC#####.JPG (187)", at most three, then "N other". */
export function namePatterns(names) {
  const counts = new Map();
  for (const n of names) counts.set(namePattern(n), (counts.get(namePattern(n)) ?? 0) + 1);
  const sorted = [...counts].sort((a, b) => b[1] - a[1]);
  const top = sorted.slice(0, 3).map(([p, c]) => `${p} (${c})`);
  const rest = sorted.slice(3).reduce((s, [, c]) => s + c, 0);
  return [...top, ...(rest ? [`${rest} other`] : [])].join(", ");
}

/** A duration in words: "40 s", "12 min", "5 h", "13 days". */
export function span(ms) {
  const s = Math.round(Math.abs(ms) / 1000);
  if (s < 120) return `${s} s`;
  if (s < 7200) return `${Math.round(s / 60)} min`;
  if (s < 172800) return `${Math.round(s / 3600)} h`;
  return `${Math.round(s / 86400)} days`;
}

/** Seconds since the pick: "+14.2 s". */
export function since(ms) {
  return `+${(ms / 1000).toFixed(1)} s`;
}

export function mb(bytes) {
  return `${Math.round(bytes / 1e6)} MB`;
}

const when = (d, pickedAt) => (d <= pickedAt ? `${span(pickedAt - d)} before the pick` : `${span(d - pickedAt)} after it`);

/**
 * What the picked files' dates say, relative to the pick: Android's Photo
 * Picker has given new dates on a re-pick (LEARNINGS 2026-12-02).
 */
export function datesLine(dates, pickedAt) {
  if (!dates.length) return "file dates: none";
  const newest = Math.max(...dates);
  const oldest = Math.min(...dates);
  const recent = dates.filter((d) => Math.abs(pickedAt - d) < 10 * 60_000).length;
  return `file dates: newest ${when(newest, pickedAt)}, oldest ${when(oldest, pickedAt)}; ${recent} within 10 min of it`;
}

const key = (f) => `${f.name}|${f.size}`;

/**
 * A re-pick against an earlier pick, by name and size (as the app matches,
 * lib/shoot.js fileKey): how many match, how many of those have a new date,
 * how many weren't in the earlier pick.
 */
export function compareRepick(before, after) {
  const earlier = new Map(before.map((f) => [key(f), f]));
  let matched = 0;
  let newDate = 0;
  for (const f of after) {
    const old = earlier.get(key(f));
    if (!old) continue;
    matched += 1;
    if (old.lastModified !== f.lastModified) newDate += 1;
  }
  return { picked: after.length, matched, newDate, notBefore: after.length - matched };
}

/** "Chrome 143 · Android 15 · installed app", from what the browser says about itself. */
export function browserLine({ userAgent, chrome, android, standalone }) {
  const c = chrome ?? userAgent.match(/Chrome\/(\d+)/)?.[1];
  const a = android ?? userAgent.match(/Android (\d+(?:\.\d+)?)/)?.[1];
  return [c ? `Chrome ${c}` : "not Chrome", a ? `Android ${a}` : "not Android", standalone ? "installed app" : "browser tab"].join(" · ");
}
