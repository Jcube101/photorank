// Keep the screen on while a shoot is prepared (docs/V2-PLAN.md §9.2): a
// phone that sleeps mid-run sends the app to the background, where Android
// may close it (LEARNINGS 2026-11-30). The browser drops the lock whenever the
// page is hidden, and may drop it while on screen too, so it is taken again
// each time the app comes back to the front or regains focus, and a second
// after any drop while the app is on screen. If the browser refuses, the run
// carries on, the preparing screen says the screen may turn off, and Details
// says why.

const RETRY_MS = 1000;

/**
 * @param {(state: "held"|"released"|"refused"|"unsupported", error?: unknown) => void} onState
 * @returns {{stop: () => void}}
 */
export function holdWakeLock(onState) {
  let sentinel = null;
  let stopped = false;
  let asking = false;
  let retry = null;
  const held = () => sentinel !== null && !sentinel.released;
  const acquire = async () => {
    if (stopped || asking || held() || document.visibilityState !== "visible") return;
    if (!navigator.wakeLock?.request) {
      onState("unsupported");
      return;
    }
    asking = true;
    try {
      const lock = await navigator.wakeLock.request("screen");
      if (stopped) {
        lock.release().catch(() => {});
        return;
      }
      sentinel = lock;
      onState("held");
      lock.addEventListener("release", () => {
        if (stopped) return;
        onState("released");
        if (document.visibilityState === "visible") {
          clearTimeout(retry);
          retry = setTimeout(acquire, RETRY_MS);
        }
      });
    } catch (error) {
      onState("refused", error);
    } finally {
      asking = false;
    }
  };
  const onFront = () => {
    if (document.visibilityState === "visible") acquire();
  };
  document.addEventListener("visibilitychange", onFront);
  window.addEventListener("focus", onFront);
  acquire();
  return {
    stop() {
      stopped = true;
      clearTimeout(retry);
      document.removeEventListener("visibilitychange", onFront);
      window.removeEventListener("focus", onFront);
      sentinel?.release?.().catch(() => {});
    },
  };
}
