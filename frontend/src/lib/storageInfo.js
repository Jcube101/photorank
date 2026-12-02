// The browser's storage figures, for the room check before a run and the
// Debug section (docs/V2-PLAN.md §9.5). Each returns null where unsupported.

/** {usage, quota} in bytes, or null. */
export async function storageEstimate() {
  try {
    const e = await navigator.storage?.estimate?.();
    return e && Number.isFinite(e.quota) ? { usage: e.usage ?? 0, quota: e.quota } : null;
  } catch {
    return null;
  }
}

/**
 * Is this app's storage already persistent? true, false, or null if
 * unsupported. Only reads; never asks (Chrome keeps a grant, so a reopened
 * app reads it here: LEARNINGS 2026-12-02).
 */
export async function isPersisted() {
  try {
    const v = await navigator.storage?.persisted?.();
    return typeof v === "boolean" ? v : null;
  } catch {
    return null;
  }
}

/**
 * Ask Chrome not to evict this app's storage when the phone runs low. An
 * installed PWA is usually granted it. true, false, or null if unsupported.
 */
export async function requestPersistence() {
  try {
    if (await navigator.storage?.persisted?.()) return true;
    const granted = await navigator.storage?.persist?.();
    return typeof granted === "boolean" ? granted : null;
  } catch {
    return null;
  }
}

/** "187 MB", "1.2 GB". */
export function formatBytes(n) {
  if (!Number.isFinite(n)) return "unknown";
  if (n >= 1024 ** 3) return `${(n / 1024 ** 3).toFixed(1)} GB`;
  if (n >= 1024 ** 2) return `${Math.round(n / 1024 ** 2)} MB`;
  return `${Math.max(1, Math.round(n / 1024))} KB`;
}
