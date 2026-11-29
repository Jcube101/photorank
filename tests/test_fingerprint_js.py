"""
The phone's fingerprints (frontend/src/lib/fingerprint.js), run under Node,
against core/group.py on the same pixels.

The phone computes a photo's dhash and histogram from its shrunk copy's canvas
pixels; the CLI from its own copy (docs/V2-PLAN.md §7.2). Given identical
pixels the two agree exactly: the 64 x 64 area average (OpenCV INTER_AREA,
emulated in float32), the dhash and the histogram. Any difference between a
phone's and the CLI's sets then comes from the decoders, which §12.5 checks on
real photos.
"""

import base64
import json
import shutil
import subprocess
from pathlib import Path

import cv2
import numpy as np
import pytest

from core.group import dhash_from_bgr, hist_from_bgr

FINGERPRINT_JS = Path(__file__).resolve().parent.parent / "frontend" / "src" / "lib" / "fingerprint.js"

NODE_SCRIPT = """
const f = await import(process.argv[1]);
const fs = await import("node:fs");
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const out = input.images.map(({ w, h, rgba, small }) => {
  const px = new Uint8Array(Buffer.from(rgba, "base64"));
  const resized = Array.from(f.smallRgb(px, w, h));
  const given = Array.from(Buffer.from(small, "base64"));
  return { resized, dhash: f.dhashFromRgb(given), hist: f.histFromRgb(given), whole: f.fingerprintRgba(px, w, h) };
});
console.log(JSON.stringify(out));
"""


def _images():
    rng = np.random.default_rng(3)
    out = []
    for w, h in [(1500, 1000), (1000, 1500), (1414, 1061), (1633, 919), (64, 64), (200, 130)]:
        y, x = np.mgrid[0:h, 0:w]
        base = np.stack([(x * 255 // max(w - 1, 1)), (y * 255 // max(h - 1, 1)),
                         ((x + y) * 3) % 256], axis=-1).astype(np.int64)
        noise = rng.integers(-40, 41, size=(h, w, 3))
        blocks = ((x // 97 + y // 61) % 5 * 50)[..., None]
        rgb = np.clip(base + noise + blocks - 100, 0, 255).astype(np.uint8)
        out.append(rgb)
    # Flat colours and greys: hue edge cases (delta 0, each channel the max).
    flat = np.zeros((128, 128, 3), np.uint8)
    flat[:32] = (255, 0, 0)
    flat[32:64] = (0, 255, 0)
    flat[64:96] = (0, 0, 255)
    flat[96:, :64] = (90, 90, 90)
    flat[96:, 64:] = (200, 10, 199)
    out.append(flat)
    return out


@pytest.fixture(scope="module")
def results():
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    images = _images()
    payload = []
    for rgb in images:
        h, w = rgb.shape[:2]
        rgba = np.concatenate([rgb, np.full((h, w, 1), 255, np.uint8)], axis=-1)
        small_bgr = cv2.resize(rgb[:, :, ::-1], (64, 64), interpolation=cv2.INTER_AREA)
        payload.append({"w": w, "h": h, "rgba": base64.b64encode(rgba.tobytes()).decode(),
                        "small": base64.b64encode(small_bgr[:, :, ::-1].tobytes()).decode()})
    proc = subprocess.run(["node", "--input-type=module", "-e", NODE_SCRIPT, FINGERPRINT_JS.as_uri()],
                          input=json.dumps({"images": payload}), capture_output=True, text=True,
                          check=True, timeout=120)
    return images, json.loads(proc.stdout)


def test_area_average_matches_opencv(results):
    images, out = results
    for rgb, got in zip(images, out, strict=True):
        want = cv2.resize(rgb[:, :, ::-1], (64, 64), interpolation=cv2.INTER_AREA)[:, :, ::-1]
        assert np.array_equal(np.array(got["resized"]).reshape(64, 64, 3), want), rgb.shape


def test_dhash_and_histogram_match_python_exactly_on_the_same_64px_image(results):
    images, out = results
    for rgb, got in zip(images, out, strict=True):
        small_bgr = cv2.resize(rgb[:, :, ::-1], (64, 64), interpolation=cv2.INTER_AREA)
        assert got["dhash"] == dhash_from_bgr(small_bgr), rgb.shape
        assert got["hist"] == hist_from_bgr(small_bgr), rgb.shape


def test_whole_fingerprint_from_the_canvas_pixels(results):
    images, out = results
    for rgb, got in zip(images, out, strict=True):
        small_bgr = cv2.resize(rgb[:, :, ::-1], (64, 64), interpolation=cv2.INTER_AREA)
        assert got["whole"] == {"dhash": dhash_from_bgr(small_bgr), "hist": hist_from_bgr(small_bgr)}
