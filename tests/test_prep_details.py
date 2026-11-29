"""
The "Details" line for photos the phone couldn't prepare for upload
(frontend/src/lib/unprepared.js, components/PrepDetails.jsx), run under Node.

On 2026-11-28 the owner's phone said "Couldn't prepare" for 4 of 5 JPEGs, and
there was no way to see why without USB debugging, which the phone wouldn't
allow. The screen now shows each failed stage in the browser's own words. It
stays on the phone (the browser tests check nothing is sent).
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

UNPREPARED_JS = Path(__file__).resolve().parent.parent / "frontend" / "src" / "lib" / "unprepared.js"

NODE_SCRIPT = """
const m = await import(process.argv[1]);
const errors = {
  dom: new DOMException("The source image could not be decoded.", "InvalidStateError"),
  type: new TypeError("Cannot read properties of null (reading 'drawImage')"),
  plain: new Error("toBlob returned null (4000×3000 → 1414×1061)"),
  nameOnly: { name: "NotReadableError", message: "" },
  reason: "not a JPEG: the file starts like HEIC/HEIF (brand heic)",
  nothing: undefined,
  number: 42,
};
const described = Object.fromEntries(Object.entries(errors).map(([k, e]) => [k, m.describeError(e)]));
const sizes = [0, 512, 1023, 1024, 880 * 1024, 4.2 * 1024 * 1024, undefined].map(m.formatSize);
const detail = m.prepDetail({
  name: "1000330418.jpg", type: "image/jpeg", size: 3 * 1024 * 1024,
  failures: [{ stage: "Decode (createImageBitmap)", error: errors.dom }, { stage: "Strip metadata", error: errors.reason }],
});
const untyped = m.prepDetail({ name: "x", type: "", size: 10, failures: [] });
const android = "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/142.0.0.0 Mobile Safari/537.36";
const browsers = [
  m.browserSummary({ userAgent: android, deviceMemory: 8, userAgentData: { brands: [
    { brand: "Not)A;Brand", version: "8" }, { brand: "Chromium", version: "142" }, { brand: "Google Chrome", version: "142" }] } }),
  m.browserSummary({ userAgent: android }),
  m.browserSummary({ userAgent: "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1" }),
  m.browserSummary({}),
];
const notReadable = new DOMException("The requested file could not be read.", "NotReadableError");
const stale = (name) => ({ name, type: "image/jpeg", size: 2048, failures: [
  { stage: "Read capture time (first 128 KB)", error: notReadable },
  { stage: "Decode (createImageBitmap)", error: errors.dom },
  { stage: "Read the file", error: notReadable },
] });
const heic = { name: "IMG_1.HEIC", type: "image/heic", size: 4096, failures: [
  { stage: "Decode (createImageBitmap)", error: errors.dom }, { stage: "Strip metadata", error: errors.reason }] };
const lost = {
  allStale: m.lostAccess([stale("a.jpg"), stale("b.jpg")]),
  oneHeic: m.lostAccess([stale("a.jpg"), heic]),
  none: m.lostAccess([]),
  missing: m.lostAccess(null),
  noFailures: m.lostAccess([{ name: "x", failures: [] }]),
  nameOnly: m.lostAccess([{ name: "x", failures: [{ stage: "Read the file", error: errors.nameOnly }] }]),
  stringError: m.lostAccess([{ name: "x", failures: [{ stage: "Read the file", error: "NotReadableError" }] }]),
};
const twice = m.prepDetailList([stale("1000332265.jpg"), heic, stale("1000332265.jpg"),
  { name: "1000332265.jpg", type: "image/jpeg", size: 2048, failures: [{ stage: "Strip metadata", error: "truncated" }] }]);
console.log(JSON.stringify({ described, sizes, detail, untyped, browsers, lost, twice,
  message: m.LOST_ACCESS_MESSAGE }));
"""


@pytest.fixture(scope="module")
def js():
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    proc = subprocess.run(["node", "--input-type=module", "-e", NODE_SCRIPT, UNPREPARED_JS.as_uri()],
                          capture_output=True, text=True, check=True, timeout=60)
    return json.loads(proc.stdout)


def test_errors_are_shown_in_the_browsers_own_words(js):
    assert js["described"] == {
        "dom": "InvalidStateError: The source image could not be decoded.",
        "type": "TypeError: Cannot read properties of null (reading 'drawImage')",
        "plain": "Error: toBlob returned null (4000×3000 → 1414×1061)",
        "nameOnly": "NotReadableError",
        "reason": "not a JPEG: the file starts like HEIC/HEIF (brand heic)",
        "nothing": "failed, no error given",
        "number": "42",
    }


def test_sizes_read_naturally(js):
    assert js["sizes"] == ["0 bytes", "512 bytes", "1023 bytes", "1 KB", "880 KB", "4.2 MB", "size unknown"]


def test_one_photos_details(js):
    assert js["detail"] == {
        "name": "1000330418.jpg",
        "file": "image/jpeg · 3.0 MB",
        "steps": [
            {"stage": "Decode (createImageBitmap)", "error": "InvalidStateError: The source image could not be decoded."},
            {"stage": "Strip metadata", "error": "not a JPEG: the file starts like HEIC/HEIF (brand heic)"},
        ],
    }
    assert js["untyped"]["file"] == "no file type · 10 bytes"


def test_the_browser_line(js):
    assert js["browsers"] == [
        "Chrome 142 · Android · 8 GB memory",  # the real brand, not "Chromium" or the decoy
        "Chrome 142 · Android",
        "Safari 17 · iOS",
        "Unknown browser",
    ]


def test_lost_access_is_every_unprepared_photo_unreadable(js):
    assert js["lost"] == {
        "allStale": True,
        "oneHeic": False,          # a photo that failed for another reason: the usual message
        "none": False, "missing": False, "noFailures": False,
        "nameOnly": True,          # only the error's name matters
        "stringError": False,      # a reason string isn't a browser error
    }
    assert js["message"] == "Android lost access to these photos — pick them again."


def test_details_list_each_photo_once_with_each_step_once(js):
    names = [p["name"] for p in js["twice"]]
    assert names == ["1000332265.jpg", "IMG_1.HEIC"]
    first = js["twice"][0]
    assert [s["stage"] for s in first["steps"]] == [
        "Read capture time (first 128 KB)", "Decode (createImageBitmap)", "Read the file", "Strip metadata",
    ]
