// Read a photo's capture time and orientation (two EXIF tags) on the phone.
//
// Canvas compression strips all EXIF, so the server cannot see when a photo
// was taken, and burst mode (≤ 6 photos within 10 s) could never trigger from
// the app. We read the time from the ORIGINAL file before compression and send
// it as a separate form field (SPECS §6.1 `capture_times`). The orientation is
// sent only for a photo uploaded with its metadata stripped (compress.js), so
// the server can turn it upright before scoring (`orientations`).
//
// Privacy: this reads exactly two tags and nothing else: Orientation (0x0112,
// in IFD0) and DateTimeOriginal (0x9003, via the Exif-IFD pointer 0x8769). It
// never follows the GPS pointer and never reads any other value.
//
// Only the first 128 KB is read (V2-PLAN §5.1): APP1/EXIF sits at the start of
// a JPEG, so the rest of a 10 MB photo never enters memory. JPEG only; HEIC and
// anything unreadable return null, and the server then falls back to set mode.
//
// Full shoot (readShootTags) reads two more values, and keeps them on the
// phone: SubSecTimeOriginal (0x9291, in the Exif IFD), so frames shot within
// one second are ordered and spaced as the CLI spaces them, and the frame size
// from the JPEG's own frame header (SOFn, not EXIF), for the 200 MP guard
// (V2-PLAN §9.2). Still never the GPS pointer, nor any other tag.

const SLICE_BYTES = 131072;
const TAG_EXIF_IFD = 0x8769;
const TAG_DATETIME_ORIGINAL = 0x9003;
const TYPE_ASCII = 2;
const EXIF_TIME = /^\d{4}:\d{2}:\d{2} \d{2}:\d{2}:\d{2}$/;

const TAG_SUBSEC_ORIGINAL = 0x9291;
const SOF = new Set([0xc0, 0xc1, 0xc2, 0xc3, 0xc5, 0xc6, 0xc7, 0xc9, 0xca, 0xcb, 0xcd, 0xce, 0xcf]);

const TAG_ORIENTATION = 0x0112;
const TYPE_SHORT = 3;
const NONE = Object.freeze({ time: null, orientation: null });

/**
 * @param {Blob} file  The original, uncompressed photo.
 * @returns {Promise<{time: string|null, orientation: number|null, readError?: unknown}>}
 *   `time` is "YYYY:MM:DD HH:MM:SS"; `orientation` is the EXIF value 1–8.
 *   Each is null if absent or unreadable. `readError` is what the browser
 *   threw if it couldn't read the file at all, for the Details line.
 */
export async function readPhotoTags(file) {
  let buf;
  try {
    buf = await file.slice(0, SLICE_BYTES).arrayBuffer();
  } catch (readError) {
    return { ...NONE, readError };
  }
  return parsePhotoTags(new DataView(buf));
}

/** Just the capture time ("YYYY:MM:DD HH:MM:SS"), or null. */
export async function readCaptureTime(file) {
  return (await readPhotoTags(file)).time;
}

/** {time, orientation} from the start of a JPEG. Never throws. */
export function parsePhotoTags(view) {
  try {
    const { exif } = scanJpeg(view, false);
    return exif ? { time: exif.time, orientation: exif.orientation } : NONE;
  } catch {
    return NONE; // truncated or malformed: out-of-range reads throw RangeError
  }
}

const SHOOT_NONE = Object.freeze({ time: null, subsec: null, orientation: null, frame: null });

/**
 * Full shoot's tags, from the first 128 KB of the original (V2-PLAN §9.2).
 * @param {Blob} file
 * @returns {Promise<{time: string|null, subsec: string|null, orientation: number|null,
 *   frame: {width: number, height: number}|null, readError?: unknown}>}
 *   `subsec` is SubSecTimeOriginal's digits ("42" means .42 s). `frame` is the
 *   stored size from the frame header (before orientation), or null if it
 *   isn't in the first 128 KB.
 */
export async function readShootTags(file) {
  let buf;
  try {
    buf = await file.slice(0, SLICE_BYTES).arrayBuffer();
  } catch (readError) {
    return { ...SHOOT_NONE, readError };
  }
  return parseShootTags(new DataView(buf));
}

/** readShootTags() on bytes already read. Never throws. */
export function parseShootTags(view) {
  let found = { exif: null, frame: null };
  try {
    found = scanJpeg(view, true);
  } catch {
    // keep whatever was found before the break
  }
  const exif = found.exif ?? {};
  return {
    time: exif.time ?? null, subsec: exif.subsec ?? null,
    orientation: exif.orientation ?? null, frame: found.frame,
  };
}

/**
 * A photo's capture time as the CLI reads it (core/group.py
 * read_capture_time): {captured_at_ms, time_source}. The time is taken as if
 * UTC, since only the gaps between frames are used.
 */
export function captureMs(time, subsec) {
  if (!time || !EXIF_TIME.test(time)) return { captured_at_ms: null, time_source: "none" };
  const [y, mo, d, h, mi, s] = time.split(/[: ]/).map(Number);
  const ms = Date.UTC(y, mo - 1, d, h, mi, s);
  const back = new Date(ms);
  // Date.UTC rolls 2026:02:30 over to March; the CLI refuses it.
  if (!Number.isFinite(ms) || back.getUTCFullYear() !== y || back.getUTCMonth() !== mo - 1
      || back.getUTCDate() !== d || back.getUTCHours() !== h || back.getUTCMinutes() !== mi
      || back.getUTCSeconds() !== s || y < 1) {
    return { captured_at_ms: null, time_source: "none" };
  }
  if (subsec && /^\d+$/.test(subsec)) {
    return { captured_at_ms: ms + Number(subsec.padEnd(3, "0").slice(0, 3)), time_source: "exif_subsec" };
  }
  return { captured_at_ms: ms, time_source: "exif" };
}

// Walk the segments: EXIF from APP1, and (for Full shoot) the frame size
// from the first SOFn. Stops at the image data.
function scanJpeg(view, withShootTags) {
  const found = { exif: null, frame: null };
  if (view.getUint16(0) !== 0xffd8) return found; // not a JPEG (SOI)
  let off = 2;
  while (off + 4 <= view.byteLength) {
    if (view.getUint8(off) !== 0xff) return found;
    const marker = view.getUint8(off + 1);
    if (marker === 0xff) {
      off += 1; // fill byte
      continue;
    }
    if (marker === 0xda || marker === 0xd9) return found; // image data / end
    const len = view.getUint16(off + 2);
    if (len < 2) return found;
    // APP1 can hold EXIF or XMP; only "Exif\0\0" is EXIF.
    if (!found.exif && marker === 0xe1 && len >= 8 && isExifHeader(view, off + 4)) {
      found.exif = readTiff(view, off + 10, Math.min(off + 2 + len, view.byteLength), withShootTags);
      if (!withShootTags) return found;
    }
    if (withShootTags && SOF.has(marker) && off + 9 <= view.byteLength) {
      const height = view.getUint16(off + 5);
      const width = view.getUint16(off + 7);
      if (width > 0 && height > 0) found.frame = { width, height };
      return found;
    }
    off += 2 + len;
  }
  return found;
}

function isExifHeader(view, at) {
  // "Exif" followed by two NUL bytes
  return view.getUint32(at) === 0x45786966 && view.getUint16(at + 4) === 0;
}

function readTiff(view, start, end, withSubsec = false) {
  const order = view.getUint16(start);
  const le = order === 0x4949 ? true : order === 0x4d4d ? false : null; // "II" / "MM"
  if (le === null) return null;
  const size = end - start;
  const u16 = (o) => {
    if (o < 0 || o + 2 > size) throw new RangeError("outside EXIF");
    return view.getUint16(start + o, le);
  };
  const u32 = (o) => {
    if (o < 0 || o + 4 > size) throw new RangeError("outside EXIF");
    return view.getUint32(start + o, le);
  };
  if (u16(2) !== 42) return null;

  // Offset of the 12-byte entry for `tag` in the IFD at `ifd`, or null.
  const entryFor = (ifd, tag) => {
    const count = u16(ifd);
    for (let i = 0; i < count; i++) {
      const entry = ifd + 2 + 12 * i;
      if (u16(entry) === tag) return entry;
    }
    return null;
  };

  // Each tag is read on its own, so a broken one never hides the other.
  const attempt = (read) => {
    try {
      return read();
    } catch {
      return null;
    }
  };
  const ifd0 = u32(4);

  const orientation = attempt(() => {
    const entry = entryFor(ifd0, TAG_ORIENTATION);
    if (entry === null || u16(entry + 2) !== TYPE_SHORT || u32(entry + 4) !== 1) return null;
    const value = u16(entry + 8); // a single SHORT sits in the entry itself
    return value >= 1 && value <= 8 ? value : null;
  });

  const time = attempt(() => {
    const pointer = entryFor(ifd0, TAG_EXIF_IFD);
    if (pointer === null) return null;
    const dto = entryFor(u32(pointer + 8), TAG_DATETIME_ORIGINAL);
    if (dto === null || u16(dto + 2) !== TYPE_ASCII) return null;
    const length = u32(dto + 4);
    if (length < 19) return null;
    const at = length > 4 ? u32(dto + 8) : dto + 8;
    let text = "";
    for (let i = 0; i < 19; i++) {
      if (at + i >= size) return null;
      text += String.fromCharCode(view.getUint8(start + at + i));
    }
    return EXIF_TIME.test(text) ? text : null;
  });

  if (!withSubsec) return { time, orientation };

  // SubSecTimeOriginal: ASCII digits, inline when 4 bytes or fewer.
  const subsec = attempt(() => {
    const pointer = entryFor(ifd0, TAG_EXIF_IFD);
    if (pointer === null) return null;
    const entry = entryFor(u32(pointer + 8), TAG_SUBSEC_ORIGINAL);
    if (entry === null || u16(entry + 2) !== TYPE_ASCII) return null;
    const length = u32(entry + 4);
    if (length < 1 || length > 32) return null;
    const at = length > 4 ? u32(entry + 8) : entry + 8;
    let text = "";
    for (let i = 0; i < length; i++) {
      if (at + i >= size) return null;
      const c = view.getUint8(start + at + i);
      if (c === 0) break;
      text += String.fromCharCode(c);
    }
    text = text.trim();
    return /^\d+$/.test(text) ? text : null;
  });

  return { time, orientation, subsec };
}
