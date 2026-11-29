// A photo's fingerprints on the phone: a port of core/group.py's
// compute_fingerprint() (docs/V2-PLAN.md §7.2).
//
//   1. The shrunk copy's pixels -> 64 x 64 by area averaging (OpenCV's
//      INTER_AREA, emulated in 32-bit float as OpenCV computes it).
//   2. dhash: luma (299R + 587G + 114B + 500) // 1000 -> 9 x 8 by area
//      averaging; bit = left > right, row-major, most significant bit first.
//      16 hex characters.
//   3. hist: HSV, 8 hue x 4 saturation x 4 value bins (index h*16 + s*4 + v),
//      quantised so the fullest bin is 255. 256 hex characters.
//
// On the same pixels these match Python (tests/test_fingerprint_js.py). The
// phone's pixels come from its own decoder and canvas, not OpenCV's, so a
// phone's fingerprints can differ slightly from the CLI's; V2-PLAN §12.5
// checks that this doesn't move any boundary.
//
// No imports, so it runs under Node.

const SIZE = 64;
const f32 = Math.fround;

/**
 * OpenCV's computeResizeAreaTab: for each destination index, the source
 * indices it covers and their weights (float32).
 */
function areaTable(ssize, dsize, scale) {
  const tab = [];
  for (let dx = 0; dx < dsize; dx++) {
    const fsx1 = dx * scale;
    const fsx2 = fsx1 + scale;
    const cellWidth = Math.min(scale, ssize - fsx1);
    let sx1 = Math.ceil(fsx1);
    let sx2 = Math.floor(fsx2);
    sx2 = Math.min(sx2, ssize - 1);
    sx1 = Math.min(sx1, sx2);
    if (sx1 - fsx1 > 1e-3) tab.push([dx, sx1 - 1, f32((sx1 - fsx1) / cellWidth)]);
    for (let sx = sx1; sx < sx2; sx++) tab.push([dx, sx, f32(1.0 / cellWidth)]);
    if (fsx2 - sx2 > 1e-3) {
      tab.push([dx, sx2, f32(Math.min(Math.min(fsx2 - sx2, 1), cellWidth) / cellWidth)]);
    }
  }
  return tab;
}

// cvRound: round half to even.
function roundEven(x) {
  const r = Math.round(x);
  return Math.abs(x % 1) === 0.5 && r % 2 !== 0 ? r - 1 : r;
}

/**
 * Area-average downscale (OpenCV INTER_AREA, general path), emulated in
 * float32 like OpenCV's ResizeArea_Invoker.
 * @param {ArrayLike<number>} src   Pixels, `channels` per pixel, `stride` values per pixel.
 * @param {number} sw, sh            Source size.
 * @param {number} dw, dh            Destination size (smaller).
 * @param {number} channels          Channels to resize (the first `channels` of each pixel).
 * @param {number} stride            Values per source pixel (4 for RGBA).
 * @param {boolean} toBytes          Round and clamp to 0-255 (a uint8 image).
 * @returns {Float64Array} dw * dh * channels values.
 */
export function areaResize(src, sw, sh, dw, dh, channels, stride = channels, toBytes = true) {
  const xtab = areaTable(sw, dw, 1 / (dw / sw));
  const ytab = areaTable(sh, dh, 1 / (dh / sh));
  const width = dw * channels;
  const out = new Float64Array(dh * width);
  const buf = new Float64Array(width);
  const sum = new Float64Array(width);
  const store = (dy) => {
    for (let d = 0; d < width; d++) {
      out[dy * width + d] = toBytes ? Math.min(255, Math.max(0, roundEven(sum[d]))) : sum[d];
    }
  };
  let prevDy = ytab[0][0];
  for (const [dy, sy, beta] of ytab) {
    buf.fill(0);
    const row = sy * sw * stride;
    for (const [dx, sx, alpha] of xtab) {
      const s = row + sx * stride;
      const d = dx * channels;
      for (let c = 0; c < channels; c++) buf[d + c] = f32(buf[d + c] + f32(src[s + c] * alpha));
    }
    if (dy !== prevDy) {
      store(prevDy);
      for (let d = 0; d < width; d++) sum[d] = f32(beta * buf[d]);
      prevDy = dy;
    } else {
      for (let d = 0; d < width; d++) sum[d] = f32(sum[d] + f32(beta * buf[d]));
    }
  }
  store(prevDy);
  return out;
}

/** 64 x 64 RGB (3 values a pixel, 0-255) from RGBA pixels, by area averaging. */
export function smallRgb(rgba, width, height) {
  return areaResize(rgba, width, height, SIZE, SIZE, 3, 4, true);
}

/** 64-bit difference hash of a 64 x 64 RGB image, as 16 hex characters. */
export function dhashFromRgb(small) {
  const luma = new Float64Array(SIZE * SIZE);
  for (let i = 0; i < SIZE * SIZE; i++) {
    const r = small[3 * i];
    const g = small[3 * i + 1];
    const b = small[3 * i + 2];
    luma[i] = Math.floor((299 * r + 587 * g + 114 * b + 500) / 1000);
  }
  const grid = areaResize(luma, SIZE, SIZE, 9, 8, 1, 1, false);
  let value = 0n;
  for (let y = 0; y < 8; y++) {
    for (let x = 0; x < 8; x++) {
      value = (value << 1n) | (grid[y * 9 + x] > grid[y * 9 + x + 1] ? 1n : 0n);
    }
  }
  return value.toString(16).padStart(16, "0");
}

/** Quantised 8 x 4 x 4 HSV histogram of a 64 x 64 RGB image, as 256 hex characters. */
export function histFromRgb(small) {
  const counts = new Array(128).fill(0);
  for (let i = 0; i < SIZE * SIZE; i++) {
    const r = small[3 * i];
    const g = small[3 * i + 1];
    const b = small[3 * i + 2];
    const mx = Math.max(r, g, b);
    const mn = Math.min(r, g, b);
    const delta = mx - mn;
    const vBin = mx >> 6;
    const sBin = mx > 0 ? Math.min(Math.floor((4 * delta) / Math.max(mx, 1)), 3) : 0;
    let hue = 0;
    if (delta > 0) {
      const d = Math.max(delta, 1);
      if (mx === r) {
        // Python's float %: fmod, then add the divisor if the signs differ.
        hue = (60.0 * ((g - b) / d)) % 360.0;
        if (hue < 0) hue += 360.0;
      } else if (mx === g) hue = 60.0 * ((b - r) / d) + 120.0;
      else hue = 60.0 * ((r - g) / d) + 240.0;
    }
    const hBin = ((Math.floor(hue / 45.0) % 8) + 8) % 8;
    counts[hBin * 16 + sBin * 4 + vBin] += 1;
  }
  const top = Math.max(...counts);
  return counts
    .map((c) => Math.floor((2 * 255 * c + top) / (2 * top)).toString(16).padStart(2, "0"))
    .join("");
}

/** {dhash, hist} from a canvas's RGBA pixels (getImageData().data). */
export function fingerprintRgba(rgba, width, height) {
  const small = smallRgb(rgba, width, height);
  return { dhash: dhashFromRgb(small), hist: histFromRgb(small) };
}
