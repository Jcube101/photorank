// Prepare one Full shoot photo on the phone (docs/V2-PLAN.md §9.2 step 2).
//
//   1. Read the first 128 KB once: capture time (+ sub-second), orientation,
//      frame size (lib/captureTime.js readShootTags; past 128 KB, only segment
//      headers until the frame header). Nothing else, never GPS.
//   2. 200 MP guard: a bigger frame is never decoded (it could take the tab
//      down). With the frame size known, decode straight to 1.5 MP
//      (createImageBitmap resize): a 24 MP photo decoded in full is a 96 MB
//      bitmap, and on a phone that memory is what gets the app killed
//      (LEARNINGS 2026-11-30). Only if that fails, and only up to 50 MP, a
//      full decode, then an <img>. With no frame size, a full decode.
//   3. Shrink to a fixed 1.5 MP (scale up or down), high-quality smoothing,
//      JPEG quality 0.85. A direct decode is already that size.
//   4. Strip the canvas output (lib/stripJpeg.js): Chrome embeds an sRGB ICC
//      profile, which the Pi refuses (LEARNINGS 2026-11-29). Then run the Pi's
//      own check on it (lib/shrunkCheck.js).
//   5. From the same canvas: the fingerprints (lib/fingerprint.js) and a
//      320 px thumbnail.
// There is no stripped-original fallback: a photo that can't be re-encoded is
// left out and named, with each failed stage in Details (§9.2).
//
// The original's bytes are read only by the decoder and the 128 KB tag read.
// Nothing leaves the phone here; storing is the caller's (lib/shootStore.js).

import { SHOOT } from "../config.js";
import { captureMs, readShootTags } from "./captureTime.js";
import { fingerprintRgba } from "./fingerprint.js";
import { plainError } from "./shoot.js";
import { segmentCheck, segmentSummary, shrunkProblem, TARGET_PIXELS } from "./shrunkCheck.js";
import { stripJpeg } from "./stripJpeg.js";

// The stages a photo goes through, as Details names them.
export const SHOOT_STAGES = {
  tags: "Read tags (first 128 KB)",
  tooLarge: "Too large to prepare on this phone",
  bitmap: "Decode (createImageBitmap)",
  resized: "Decode at 1.5 MP (createImageBitmap resize)",
  img: "Decode (<img>)",
  encode: "Shrink and re-encode (canvas)",
  strip: "Strip the canvas output",
  check: "The Pi's check",
  fingerprint: "Fingerprint",
  thumb: "Thumbnail",
  store: "Store on the phone",
  wakeLock: "Screen wake lock",
  persist: "Persistent storage",
};

/** The fixed 1.5 MP size for a w x h photo: [width, height]. */
export function targetSize(w, h) {
  const s = Math.sqrt(TARGET_PIXELS / (w * h));
  return [Math.max(1, Math.round(w * s)), Math.max(1, Math.round(h * s))];
}

const isLost = (error) => error && typeof error === "object" && error.name === "NotReadableError";

/**
 * Can the browser still read this picked file? Reads its first byte; false on
 * any error, or with no answer within `timeoutMs`. Never throws. Used after
 * Android takes back access, to see which picks it took (V2-PLAN §9.8).
 */
export async function canRead(file, timeoutMs = 3000) {
  let timer;
  try {
    return await Promise.race([
      file.slice(0, 1).arrayBuffer().then(() => true, () => false),
      new Promise((resolve) => { timer = setTimeout(() => resolve(false), timeoutMs); }),
    ]);
  } finally {
    clearTimeout(timer);
  }
}

/** canRead() for each file, `limit` at a time: booleans in the files' order. */
export async function readableFiles(files, limit = 8) {
  const out = new Array(files.length);
  let next = 0;
  const worker = async () => {
    while (next < files.length) {
      const i = next++;
      out[i] = await canRead(files[i]);
    }
  };
  await Promise.all(Array.from({ length: Math.min(limit, files.length) }, worker));
  return out;
}

/**
 * @param {File} file  The original, picked on this phone.
 * @param {string} uploadName  Its upload name (lib/uploadNames.js), the record's key.
 * @returns {Promise<{status: "prepared"|"too_large"|"unprepared"|"lost",
 *   record?: object, failures: Array<{stage, error}>, decoder?: string, ms: number}>}
 *   "lost": the browser can no longer read the file (NotReadableError):
 *   Android took back access, so it must be picked again, not left out.
 */
export async function preparePhoto(file, uploadName) {
  const t0 = performance.now();
  const failures = [];
  const fail = (stage, error) => failures.push({ stage, error: plainError(error) });
  const done = (status, extra = {}) => ({ status, failures, ms: Math.round(performance.now() - t0), ...extra });

  const tags = await readShootTags(file);
  if (tags.readError) {
    fail(SHOOT_STAGES.tags, tags.readError);
    return done(isLost(tags.readError) ? "lost" : "unprepared");
  }
  const frame = tags.frame;
  const framePixels = frame ? frame.width * frame.height : null;
  if (framePixels !== null && framePixels > SHOOT.GUARD_PIXELS) {
    fail(SHOOT_STAGES.tooLarge, `${(framePixels / 1e6).toFixed(1)} MP; the limit is ${SHOOT.GUARD_PIXELS / 1e6} MP`);
    return done("too_large");
  }

  const source = await decode(file, tags, framePixels, fail);
  if (!source) return done(failures.some((f) => isLost(f.error)) ? "lost" : "unprepared");

  let canvas = null;
  try {
    const [w, h] = source.decoder === "resize" ? [source.width, source.height] : targetSize(source.width, source.height);
    canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d", { willReadFrequently: true });
    if (!ctx) throw new Error(`no 2D canvas context (${w}×${h})`);
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(source.image, 0, 0, w, h);
    source.release();

    let encoded;
    try {
      encoded = await toBlob(canvas, SHOOT.JPEG_QUALITY);
    } catch (error) {
      fail(SHOOT_STAGES.encode, error);
      return done("unprepared", { decoder: source.decoder });
    }
    const { bytes: clean, reason } = stripJpeg(new Uint8Array(await encoded.arrayBuffer()));
    if (!clean) {
      fail(SHOOT_STAGES.strip, reason);
      return done("unprepared", { decoder: source.decoder });
    }
    const problem = shrunkProblem(clean, w, h);
    if (problem) {
      fail(SHOOT_STAGES.check, problem);
      return done("unprepared", { decoder: source.decoder });
    }

    let prints;
    try {
      prints = fingerprintRgba(ctx.getImageData(0, 0, w, h).data, w, h);
    } catch (error) {
      // The pair is then decided on time alone (V2-PLAN §7.4).
      fail(SHOOT_STAGES.fingerprint, error);
      prints = { dhash: null, hist: null };
    }

    let thumb = null;
    try {
      thumb = await thumbnail(canvas, w, h);
    } catch (error) {
      fail(SHOOT_STAGES.thumb, error);
    }

    const time = captureMs(tags.time, tags.subsec);
    return done("prepared", {
      decoder: source.decoder,
      record: {
        photo_id: uploadName,
        shrunk: new Blob([clean], { type: "image/jpeg" }),
        thumb,
        width: w,
        height: h,
        bytes: clean.length,
        captured_at_ms: time.captured_at_ms,
        time_source: time.time_source,
        dhash: prints.dhash,
        hist: prints.hist,
        segments: segmentSummary(segmentCheck(clean).segments),
        decoder: source.decoder,
        prepare_ms: Math.round(performance.now() - t0),
      },
    });
  } catch (error) {
    source.release();
    fail(SHOOT_STAGES.encode, error);
    return done("unprepared", { decoder: source.decoder });
  } finally {
    if (canvas) {
      canvas.width = 0;
      canvas.height = 0;
    }
  }
}

function toBlob(canvas, quality) {
  return new Promise((resolve, reject) => {
    canvas.toBlob(
      (blob) => (blob ? resolve(blob) : reject(new Error(`toBlob returned null (${canvas.width}×${canvas.height})`))),
      "image/jpeg",
      quality,
    );
  });
}

async function thumbnail(canvas, w, h) {
  const t = Math.min(1, SHOOT.THUMB_PX / Math.max(w, h));
  const small = document.createElement("canvas");
  small.width = Math.max(1, Math.round(w * t));
  small.height = Math.max(1, Math.round(h * t));
  try {
    const ctx = small.getContext("2d");
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(canvas, 0, 0, small.width, small.height);
    return await toBlob(small, SHOOT.THUMB_QUALITY);
  } finally {
    small.width = 0;
    small.height = 0;
  }
}

/**
 * {image, width, height, release, decoder}, or null with each failure recorded.
 * width and height are the decoded image's, upright (the browser applies the
 * EXIF orientation).
 */
async function decode(file, tags, framePixels, fail) {
  if (framePixels !== null) {
    // Decode straight to 1.5 MP. The target is for the upright image, so a
    // rotated photo (orientation 5-8) swaps the frame's sides.
    const turned = tags.orientation >= 5 && tags.orientation <= 8;
    const [w, h] = targetSize(...(turned ? [tags.frame.height, tags.frame.width] : [tags.frame.width, tags.frame.height]));
    try {
      const bitmap = await createImageBitmap(file, { resizeWidth: w, resizeHeight: h, resizeQuality: "high" });
      if (bitmap.width === w && bitmap.height === h) {
        return { image: bitmap, width: w, height: h, release: () => bitmap.close?.(), decoder: "resize" };
      }
      bitmap.close?.();
      throw new Error(`decoded at ${bitmap.width}×${bitmap.height}, not ${w}×${h}`);
    } catch (error) {
      fail(SHOOT_STAGES.resized, error);
      if (isLost(error)) return null;
      if (framePixels > SHOOT.FULL_DECODE_MAX_PIXELS) return null; // never decode a frame this big in full
    }
  }
  try {
    const bitmap = await createImageBitmap(file);
    return { image: bitmap, width: bitmap.width, height: bitmap.height, release: () => bitmap.close?.(), decoder: "full" };
  } catch (error) {
    // createImageBitmap can reject a photo that an <img> decodes (Android
    // Chrome, LEARNINGS 2026-11-27), so try that before giving up.
    fail(SHOOT_STAGES.bitmap, error);
  }
  const url = URL.createObjectURL(file);
  try {
    const img = new Image();
    img.src = url;
    await img.decode();
    if (!img.naturalWidth || !img.naturalHeight) throw new Error("decoded with no size");
    return { image: img, width: img.naturalWidth, height: img.naturalHeight, release: () => URL.revokeObjectURL(url), decoder: "img" };
  } catch (error) {
    URL.revokeObjectURL(url);
    fail(SHOOT_STAGES.img, error);
    return null;
  }
}
