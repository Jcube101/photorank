// Keep the screen on while a shoot is prepared (docs/V2-PLAN.md §9.2): a
// phone that sleeps mid-run pauses it. The lock drops whenever the page is
// hidden, so it is taken again each time the app comes back to the front.
// If the browser refuses, the run carries on and Details says so.

/**
 * @param {(state: "held"|"released"|"refused"|"unsupported", error?: unknown) => void} onState
 * @returns {{stop: () => void}}
 */
export function holdWakeLock(onState) {
  let sentinel = null;
  let stopped = false;
  const acquire = async () => {
    if (stopped || document.visibilityState !== "visible") return;
    if (!navigator.wakeLock?.request) {
      onState("unsupported");
      return;
    }
    try {
      sentinel = await navigator.wakeLock.request("screen");
      if (stopped) {
        sentinel.release().catch(() => {});
        return;
      }
      onState("held");
      sentinel.addEventListener("release", () => !stopped && onState("released"));
    } catch (error) {
      onState("refused", error);
    }
  };
  const onVisible = () => {
    if (document.visibilityState === "visible" && (!sentinel || sentinel.released)) acquire();
  };
  document.addEventListener("visibilitychange", onVisible);
  acquire();
  return {
    stop() {
      stopped = true;
      document.removeEventListener("visibilitychange", onVisible);
      sentinel?.release?.().catch(() => {});
    },
  };
}
