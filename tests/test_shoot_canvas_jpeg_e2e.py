"""
Does a Chrome canvas JPEG pass the Pi's shrunk-copy check (V2-PLAN §10.1)?
Step B1's open question, answered in headless Chromium on 2026-11-29: not as
it comes. Chrome's encoder embeds a 472-byte ICC profile (APP2, Google's
generic "sRGB"), which the allowlist refuses. Run through the phone's own
stripper (frontend/src/lib/stripJpeg.js) it passes, with identical pixels,
so step B2 strips every canvas output before storing or sending it.

Needs node and the frontend dev dependencies:
    cd frontend && npm install && npx playwright install chromium
"""

import base64
import io
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from PIL import Image, ImageChops

from api.shrunk_jpeg import problem

ROOT = Path(__file__).resolve().parent.parent
DRIVER = ROOT / "tests" / "e2e" / "canvas_jpeg.mjs"
FRONTEND = ROOT / "frontend"

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None or not (FRONTEND / "node_modules" / "playwright").is_dir(),
    reason="needs node and frontend dev dependencies (cd frontend && npm install)",
)


def _camera_photo() -> bytes:
    """A 24 MP-shaped photo (6000 x 4000) with real detail."""
    im = Image.effect_mandelbrot((6000, 4000), (-2.2, -1.2, 1.0, 1.2), 60).convert("RGB")
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=92)
    return buf.getvalue()


def test_a_canvas_jpeg_passes_once_stripped_with_identical_pixels():
    proc = subprocess.run(
        ["node", str(DRIVER)],
        input=json.dumps({"photo": base64.b64encode(_camera_photo()).decode()}),
        capture_output=True, text=True, timeout=180, check=False,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    if "skip" in out:
        pytest.skip(f"Chromium unavailable ({out['skip']}); run: npx playwright install chromium")

    raw, stripped = base64.b64decode(out["raw"]), base64.b64decode(out["stripped"])
    assert 1_470_000 <= out["width"] * out["height"] <= 1_530_000
    # As it comes, the only thing wrong is the ICC profile (or nothing, if a
    # later Chrome stops embedding it).
    assert problem(raw) in (None, "metadata segment (APP2)")
    assert problem(stripped) is None
    same = ImageChops.difference(Image.open(io.BytesIO(raw)).convert("RGB"),
                                 Image.open(io.BytesIO(stripped)).convert("RGB"))
    assert same.getbbox() is None
