// The Pi's check on an upload, run on the phone (a port of api/shrunk_jpeg.py).
//
// Full shoot's Pi keeps the copies the phone sends for up to 7 days, so it
// refuses any that could carry metadata (V2-PLAN §10.1). The phone runs the
// same allowlist on each copy it prepares, before storing it, so a copy that
// would be refused is caught here, and the Debug section can show, on the
// phone itself, that every copy is clean:
//   SOI; APP0 only as the 16-byte JFIF header with no thumbnail; APP14 only
//   as the 12-byte Adobe header; exactly one SOFn; DHT, DAC, DQT, DRI, DNL;
//   SOS and its entropy-coded data; EOI, as the last two bytes.
// So EXIF and XMP (APP1), ICC (APP2), IPTC (APP13), comments, a JFIF
// thumbnail, unknown markers and anything after the image are all refused.
// The reasons are the Pi's, word for word (tests/test_shrunk_check_js.py).
//
// The Pi also decodes each file; here the pixel count comes from the canvas
// that made it. No imports, so it runs under Node.

export const TARGET_PIXELS = 1_500_000;
export const PIXEL_TOLERANCE = 0.02;
export const MAX_FILE_BYTES = 1_572_864;
const MIN_PIXELS = Math.round(TARGET_PIXELS * (1 - PIXEL_TOLERANCE));
const MAX_PIXELS = Math.round(TARGET_PIXELS * (1 + PIXEL_TOLERANCE));

const SOF = new Set([0xc0, 0xc1, 0xc2, 0xc3, 0xc5, 0xc6, 0xc7, 0xc9, 0xca, 0xcb, 0xcd, 0xce, 0xcf]);
const TABLES = new Set([0xc4, 0xcc, 0xdb, 0xdd, 0xdc]); // DHT, DAC, DQT, DRI, DNL
const SOS = 0xda;
const EOI = 0xd9;
const APP0 = 0xe0;
const APP14 = 0xee;
const JFIF = [0x4a, 0x46, 0x49, 0x46, 0x00];
const ADOBE = [0x41, 0x64, 0x6f, 0x62, 0x65];

const NAMES = { 0xc4: "DHT", 0xcc: "DAC", 0xdb: "DQT", 0xdd: "DRI", 0xdc: "DNL", 0xda: "SOS", 0xe0: "APP0", 0xee: "APP14" };
const markerName = (m) => {
  if (NAMES[m]) return NAMES[m];
  if (SOF.has(m)) return `SOF${m - 0xc0}`;
  if (m >= 0xe0 && m <= 0xef) return `APP${m - 0xe0}`;
  if (m === 0xfe) return "COM";
  return `0x${m.toString(16).toUpperCase()}`;
};
const startsWith = (b, at, bytes) => bytes.every((x, k) => b[at + k] === x);

/**
 * Walk a JPEG's segments.
 * @param {Uint8Array} b
 * @returns {{problem: string|null, segments: string[]}}  `problem` is the
 *   Pi's reason, or null when every segment is on the allowlist; `segments`
 *   names each segment seen, in order ("SOI", "DQT", "SOF0", ... "EOI").
 */
export function segmentCheck(b) {
  const segments = [];
  if (b.length < 4 || b[0] !== 0xff || b[1] !== 0xd8) return { problem: "not a JPEG", segments };
  segments.push("SOI");
  let frames = 0;
  let scans = 0;
  let i = 2;
  const fail = (problem) => ({ problem, segments });
  while (i + 1 < b.length) {
    if (b[i] !== 0xff) return fail("malformed");
    const m = b[i + 1];
    if (m === 0xff) {
      i += 1; // fill byte
      continue;
    }
    if (m === EOI) {
      segments.push("EOI");
      if (!scans) return fail("no image data");
      if (i + 2 !== b.length) return fail("data after the image");
      return frames === 1 ? { problem: null, segments } : fail("more than one frame");
    }
    if (i + 4 > b.length) return fail("truncated");
    const length = (b[i + 2] << 8) | b[i + 3];
    if (length < 2 || i + 2 + length > b.length) return fail("truncated");
    const at = i;
    i += 2 + length;
    segments.push(markerName(m));

    if (SOF.has(m)) {
      frames += 1;
    } else if (TABLES.has(m)) {
      // allowed
    } else if (m === APP0) {
      if (!(length === 16 && startsWith(b, at + 4, JFIF) && b[at + 16] === 0 && b[at + 17] === 0)) {
        return fail("metadata segment (APP0)");
      }
    } else if (m === APP14) {
      if (!(length === 14 && startsWith(b, at + 4, ADOBE))) return fail("metadata segment (APP14)");
    } else if (m === SOS) {
      if (!frames) return fail("malformed");
      scans += 1;
      // Entropy-coded data runs to the next marker: 0xFF followed by anything
      // but 0x00 (a stuffed byte) or RST0-7.
      for (;;) {
        const j = b.indexOf(0xff, i);
        if (j === -1 || j + 1 >= b.length) return fail("truncated");
        const n = b[j + 1];
        if (n === 0x00 || (n >= 0xd0 && n <= 0xd7)) {
          i = j + 2;
          continue;
        }
        i = j;
        break;
      }
    } else if (m >= 0xe1 && m <= 0xef) {
      return fail(`metadata segment (APP${m - 0xe0})`);
    } else if (m === 0xfe) {
      return fail("metadata segment (comment)");
    } else {
      return fail(`segment 0x${m.toString(16).toUpperCase().padStart(2, "0")} not allowed`);
    }
  }
  return fail("truncated");
}

/**
 * Why `bytes` (a width x height canvas JPEG) would be refused by the Pi, or
 * null if it would pass. Same reasons as api/shrunk_jpeg.py:problem().
 */
export function shrunkProblem(bytes, width, height) {
  if (bytes.length > MAX_FILE_BYTES) return "over 1.5 MB";
  const { problem } = segmentCheck(bytes);
  if (problem) return problem;
  const pixels = width * height;
  if (pixels < MIN_PIXELS || pixels > MAX_PIXELS) return "not 1.5 MP";
  return null;
}

/** "SOI · DQT×2 · SOF0 · DHT×4 · SOS · EOI": runs of the same segment counted. */
export function segmentSummary(segments) {
  const parts = [];
  for (const s of segments) {
    const last = parts[parts.length - 1];
    if (last && last.name === s) last.n += 1;
    else parts.push({ name: s, n: 1 });
  }
  return parts.map(({ name, n }) => (n > 1 ? `${name}×${n}` : name)).join(" · ");
}
