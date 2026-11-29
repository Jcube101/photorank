// How did a Full shoot run end? While a run is going, every show and hide of
// the page is written here, and "ended" when the run stops on its own. If the
// app reopens mid-prepare and the last word isn't "ended", Android (or a
// crash) closed it, and the word says whether that happened on screen or in
// the background: the Debug section's "Stops" (LEARNINGS 2026-11-30).
//
// localStorage, because it is written at once and survives the app being
// closed. It holds one word and a time, nothing about any photo.

const KEY = "photorank_shoot_seen";

/** @param {"visible"|"hidden"|"ended"} state */
export function noteSeen(state) {
  try {
    localStorage.setItem(KEY, JSON.stringify({ state, at: Date.now() }));
  } catch {
    // storage unavailable: the Debug section just won't say
  }
}

/** {state, at} as last written, or null. */
export function lastSeen() {
  try {
    const v = JSON.parse(localStorage.getItem(KEY) ?? "null");
    return v && typeof v.state === "string" ? v : null;
  } catch {
    return null;
  }
}

/**
 * What to record when a run reopens unfinished: null if the run ended on
 * its own, else {prepared, last_seen, discarded}.
 */
export function stopRecord(seen, prepared, wasDiscarded) {
  if (!seen || (seen.state !== "visible" && seen.state !== "hidden")) return null;
  return {
    prepared,
    last_seen: seen.state === "hidden" ? "in the background" : "on screen",
    discarded: wasDiscarded === true,
  };
}
