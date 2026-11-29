"""
The phone's copy of the Pi's upload check (frontend/src/lib/shrunkCheck.js),
run under Node against api/shrunk_jpeg.py on the same bytes.

Every case the Pi refuses, the phone refuses with the same reason, so a copy
the Pi would turn away is caught before it is stored or sent, and the Debug
section's "passes the Pi's check" means what it says.
"""

import base64
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from PIL import Image

from api.shrunk_jpeg import problem
from tests.exif_jpeg import jpeg as exif_jpeg
from tests.test_shrunk_jpeg import _insert_after_soi, _segment, shrunk

CHECK_JS = Path(__file__).resolve().parent.parent / "frontend" / "src" / "lib" / "shrunkCheck.js"

NODE_SCRIPT = """
const c = await import(process.argv[1]);
const fs = await import("node:fs");
const cases = JSON.parse(fs.readFileSync(0, "utf8"));
console.log(JSON.stringify(cases.map(({ b64, w, h }) => {
  const bytes = new Uint8Array(Buffer.from(b64, "base64"));
  const { segments } = c.segmentCheck(bytes);
  return { problem: c.shrunkProblem(bytes, w, h), summary: c.segmentSummary(segments) };
})));
"""


def _cases():
    exif = Image.Exif()
    exif[0x010F] = "SONY"
    from PIL import ImageCms
    icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    plain = shrunk()
    length = int.from_bytes(plain[4:6], "big")
    return {
        "plain": (plain, 1500, 1000),
        "progressive": (shrunk(progressive=True, optimize=True), 1500, 1000),
        "adobe": (_insert_after_soi(plain, _segment(0xEE, b"Adobe" + bytes([0, 100, 0, 0, 0, 0, 1]))), 1500, 1000),
        "exif": (shrunk(exif=exif.tobytes()), 1500, 1000),
        "icc": (shrunk(icc_profile=icc), 1500, 1000),
        "comment": (shrunk(comment=b"Wat Arun"), 1500, 1000),
        "jfif_thumb": (plain[:2] + _segment(0xE0, plain[6:18] + bytes([1, 1]) + b"\x80\x80\x80")
                       + plain[4 + length:], 1500, 1000),
        "trailer": (plain + b"MotionPhoto_Data", 1500, 1000),
        "unknown": (_insert_after_soi(plain, _segment(0xF0, b"hello")), 1500, 1000),
        "truncated": (plain[: len(plain) // 2], 1500, 1000),
        "png": (b"\x89PNG\r\n\x1a\n" + b"\x00" * 20, 1500, 1000),
        "no_scan": (b"\xff\xd8\xff\xd9", 1500, 1000),
        "phone_original": (exif_jpeg(width=1500, height=1000, dto="2026:05:13 11:03:27",
                                     all_metadata=True, blur=4), 1500, 1000),
        "too_big": (shrunk(3000, 2000), 3000, 2000),
        "edge_low": (shrunk(1485, 990), 1485, 990),
        "edge_out": (shrunk(1484, 990), 1484, 990),
    }


@pytest.fixture(scope="module")
def js():
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    cases = _cases()
    payload = [{"b64": base64.b64encode(data).decode(), "w": w, "h": h} for data, w, h in cases.values()]
    proc = subprocess.run(["node", "--input-type=module", "-e", NODE_SCRIPT, CHECK_JS.as_uri()],
                          input=json.dumps(payload), capture_output=True, text=True, check=True, timeout=60)
    return dict(zip(cases, json.loads(proc.stdout), strict=True)), cases


def test_same_verdict_and_reason_as_the_pi(js):
    out, cases = js
    for name, (data, _, _) in cases.items():
        assert out[name]["problem"] == problem(data), name


def test_a_canvas_copy_summary(js):
    out, _ = js
    assert out["plain"]["summary"].startswith("SOI · APP0 · DQT")
    assert out["plain"]["summary"].endswith("SOS · EOI")
    assert "APP2" in out["icc"]["summary"] and out["icc"]["problem"] == "metadata segment (APP2)"
