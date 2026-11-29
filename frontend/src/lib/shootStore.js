// Full shoot's storage on the phone: IndexedDB database "photorank-shoot",
// version 1 (docs/V2-PLAN.md §9.5; CLAUDE.md privacy rule 6).
//
//   shoot      "current" -> the shoot record (lib/shoot.js)
//   photos     upload_name -> {shrunk, thumb, width, height, captured_at_ms,
//              time_source, dhash, hist, ...}: the 1.5 MP copy, never an original
//   originals  upload_name -> a shortlisted original (step B5; empty until then)
//   meta       "pending_delete" -> shoots whose DELETE hasn't reached the Pi (B2b)
//
// One shoot at a time, kept for 7 days, deleted at once by New shoot. Each
// photo is stored in the same transaction as the shoot record that marks it
// prepared, so a resume never finds one without the other. Nothing here is
// ever sent anywhere.

const DB_NAME = "photorank-shoot";
const DB_VERSION = 1;
const STORES = ["shoot", "photos", "originals", "meta"];
const CURRENT = "current";

let opening = null;

function open() {
  if (!opening) {
    opening = new Promise((resolve, reject) => {
      const req = indexedDB.open(DB_NAME, DB_VERSION);
      req.onupgradeneeded = () => {
        const db = req.result;
        if (!db.objectStoreNames.contains("shoot")) db.createObjectStore("shoot");
        if (!db.objectStoreNames.contains("photos")) db.createObjectStore("photos", { keyPath: "photo_id" });
        if (!db.objectStoreNames.contains("originals")) db.createObjectStore("originals", { keyPath: "photo_id" });
        if (!db.objectStoreNames.contains("meta")) db.createObjectStore("meta");
      };
      req.onsuccess = () => {
        const db = req.result;
        // Another tab upgrading the database: let it, and reopen next time.
        db.onversionchange = () => {
          db.close();
          opening = null;
        };
        resolve(db);
      };
      req.onerror = () => {
        opening = null;
        reject(req.error);
      };
      req.onblocked = () => {
        opening = null;
        reject(new DOMException("The phone's shoot storage is open in another tab.", "BlockedError"));
      };
    });
  }
  return opening;
}

/** Run `work(stores)` in one transaction; resolves with its result once committed. */
async function transact(names, mode, work) {
  const db = await open();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(names, mode);
    const stores = Object.fromEntries(names.map((n) => [n, tx.objectStore(n)]));
    let result;
    try {
      result = work(stores);
    } catch (err) {
      tx.abort();
      reject(err);
      return;
    }
    tx.oncomplete = () => resolve(result?.request ? result.request.result : result);
    tx.onerror = () => reject(tx.error);
    tx.onabort = () => reject(tx.error ?? new DOMException("The transaction was aborted.", "AbortError"));
  });
}

const request = (req) => ({ request: req });

/** The stored shoot, or null. */
export async function loadShoot() {
  return (await transact(["shoot"], "readonly", (s) => request(s.shoot.get(CURRENT)))) ?? null;
}

export async function saveShoot(shoot) {
  await transact(["shoot"], "readwrite", (s) => {
    s.shoot.put(shoot, CURRENT);
  });
}

/** Store one prepared photo and the shoot record that marks it prepared, together. */
export async function savePrepared(shoot, record) {
  await transact(["shoot", "photos"], "readwrite", (s) => {
    s.photos.put(record);
    s.shoot.put(shoot, CURRENT);
  });
}

/** Every stored photo record. */
export async function loadPhotos() {
  return transact(["photos"], "readonly", (s) => request(s.photos.getAll()));
}

/** Delete the shoot and everything stored with it. `meta` (pending deletes) stays. */
export async function clearShoot() {
  await transact(["shoot", "photos", "originals"], "readwrite", (s) => {
    s.shoot.clear();
    s.photos.clear();
    s.originals.clear();
  });
}

/** {photos, bytes}: what the stored photo records hold (shrunk copies + thumbnails). */
export async function storedSize() {
  const records = await loadPhotos();
  const bytes = records.reduce((n, r) => n + (r.shrunk?.size ?? 0) + (r.thumb?.size ?? 0), 0);
  return { photos: records.length, bytes };
}

/** Clear a stored shoot that is past `retentionMs`. True if one was cleared. */
export async function clearIfExpired(now, retentionMs) {
  const shoot = await loadShoot();
  if (!shoot || now - shoot.created_at < retentionMs) return false;
  await clearShoot();
  return true;
}

export const STORE_NAMES = STORES;
