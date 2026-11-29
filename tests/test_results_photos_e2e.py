"""
End to end: a fresh result shows each photo; a restored result shows placeholders.

Builds the PWA against a local test server that serves both the bundle and the
real POST /rank handler from one origin (Gemini stubbed, mode forced), then
drives an upload in headless Chromium on an emulated Android phone, using the
names an Android picker can give: an upper-case extension, no extension, and a
repeated name. Each photo has its own width, so a card showing the wrong photo
fails too. After a reload the result comes back from sessionStorage, where
previews cannot survive, so every card must show the placeholder.

Needs node and the frontend dev dependencies:
    cd frontend && npm install && npx playwright install chromium
"""

import json
import os
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

import pytest

from api import main as api
from tests.exif_jpeg import (
    COMMENT_TEXT,
    GPS_LATITUDE,
    IPTC_TEXT,
    TRAILER_TEXT,
    XMP_TEXT,
    markers,
)
from tests.exif_jpeg import jpeg as exif_jpeg

FRONTEND = Path(__file__).resolve().parent.parent / "frontend"
DRIVER = Path(__file__).resolve().parent / "e2e" / "results_photos.mjs"

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None or not (FRONTEND / "node_modules" / "playwright").is_dir(),
    reason="needs node and frontend dev dependencies (cd frontend && npm install)",
)

# What the user picks, and the photo_id each must come back as.
NAMES = ["1000330417.JPG", "1000330418", "1000330419.jpg", "1000330419.jpg"]
IDS = ["1000330417.JPG", "1000330418", "1000330419.jpg", "1000330419_1.jpg"]
WIDTHS = [320, 336, 352, 368]  # one per photo, to tell them apart on screen


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """The PWA, built once for the module: (dist dir, the port its API points at)."""
    port = _free_port()
    dist = tmp_path_factory.mktemp("dist")
    subprocess.run(
        ["node", "node_modules/vite/bin/vite.js", "build",
         "--outDir", str(dist), "--emptyOutDir", "--logLevel", "warn"],
        cwd=FRONTEND, check=True, timeout=300,
        env={**os.environ, "VITE_API_BASE": f"http://127.0.0.1:{port}"},
    )
    return dist, port


@pytest.fixture(scope="module")
def site(built):
    yield from _serve(*built)


@pytest.fixture
def redeploy_site(site, built):
    """The site, for a test that redeploys it; its index.html is put back after."""
    index = built[0] / "index.html"
    original = index.read_text()
    try:
        yield site, built[0]
    finally:
        index.write_text(original)


def _serve(dist: Path, port: int):
    """Serve the bundle and the real POST /rank handler from one origin."""
    import uvicorn
    from fastapi import FastAPI
    from fastapi.staticfiles import StaticFiles

    app = FastAPI()
    app.add_api_route("/rank", api.rank_endpoint, methods=["POST"])
    app.mount("/", StaticFiles(directory=dist, html=True))
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not server.started:
        if time.monotonic() > deadline or not thread.is_alive():
            raise RuntimeError("test server did not start")
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}/"
    server.should_exit = True
    thread.join(timeout=10)


def _fake_gemini(paths, photo_ids, profile):
    return [
        {"photo_id": pid, "subject_1_expression": 9 - i, "subject_2_expression": None,
         "expression": float(9 - i), "camera_engagement": 3 + i, "composition": 4 + i,
         "subject_focus": 7, "relative_rank": i + 1, "notes": "ok"}
        for i, pid in enumerate(photo_ids)
    ]


def _jpeg(width: int, seed: int) -> bytes:
    import cv2
    import numpy as np

    noise = np.random.default_rng(seed).integers(0, 256, (240, width, 3), dtype=np.uint8)
    ok, buf = cv2.imencode(".jpg", noise)
    assert ok
    return buf.tobytes()


def _drive(site: str, tmp_path: Path, monkeypatch, mode: str | None,
           photos: list[tuple[str, bytes]] | None = None, gemini=_fake_gemini,
           breaks: tuple[str, ...] = (), redeploy: Path | None = None,
           viewer: bool = False, unreadable: tuple[str, ...] = (),
           must_not_send: tuple[str, ...] = (), repick: bool = False) -> dict:
    """
    Upload `photos` [(name, bytes) or (name, bytes, MIME type)] (default: NAMES
    at WIDTHS) and read the results screen. `mode` forces the server's choice; None lets it decide.
    `gemini` stands in for score_photos. `breaks` makes the page's decoders
    fail, and `redeploy` (the served dist) deploys a new build while the app
    stays open, and `viewer` drives the full-screen viewer. `unreadable`
    names picked files the browser can't read at all, and `must_not_send` is
    text each /rank body is checked for. `repick` taps the message screen's
    button and picks the same photos again (see tests/e2e/results_photos.mjs).
    """
    if mode is not None:
        monkeypatch.setattr(api, "_auto_detect_mode", lambda *args: mode)
    monkeypatch.setattr(api, "score_photos", gemini)
    if photos is None:
        photos = [(name, _jpeg(width, seed=i)) for i, (name, width) in enumerate(zip(NAMES, WIDTHS))]
    files = []
    for i, (name, data, *mime) in enumerate(photos):
        path = tmp_path / f"upload-{i}.jpg"
        path.write_bytes(data)
        files.append({"path": str(path), "name": name, "type": mime[0] if mime else "image/jpeg"})
    proc = subprocess.run(
        ["node", str(DRIVER)], input=json.dumps({"url": site, "files": files, "break": list(breaks),
                          "redeploy": {"dist": str(redeploy)} if redeploy else None,
                          "viewer": viewer, "unreadable": list(unreadable),
                          "mustNotSend": list(must_not_send), "repick": repick}),
        capture_output=True, text=True, timeout=180, check=False,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    if "skip" in out:
        pytest.skip(f"Chromium unavailable ({out['skip']}); run: npx playwright install chromium")
    assert out["errors"] == []
    return out


@pytest.mark.parametrize("mode", ["burst", "set"])
def test_fresh_result_shows_each_photo_and_restored_shows_placeholders(
    site, tmp_path, monkeypatch, mode,
):
    out = _drive(site, tmp_path, monkeypatch, mode)
    width_of = dict(zip(IDS, WIDTHS))

    fresh = out["fresh"]
    assert sorted(c["id"] for c in fresh["cards"]) == sorted(IDS)
    for card in fresh["cards"]:
        assert card["shows"] == "photo", card
        assert card["width"] == width_of[card["id"]], card
    assert fresh["saveEnabled"]
    assert fresh["saveLook"] == {"opacity": 1, "cursor": "pointer"}

    restored = out["restored"]
    assert sorted(c["id"] for c in restored["cards"]) == sorted(IDS)
    assert {c["shows"] for c in restored["cards"]} == {"placeholder"}
    assert not restored["saveEnabled"]
    # ... and it looks disabled, not just behaves so.
    assert restored["saveLook"]["opacity"] <= 0.5
    assert restored["saveLook"]["cursor"] == "not-allowed"


def test_switching_profile_does_not_shift_the_layout(site, tmp_path, monkeypatch):
    switcher = _drive(site, tmp_path, monkeypatch, "set")["switcher"]
    assert switcher is not None
    assert set(switcher["heroTop"]) == {"Family", "Portrait", "Travel", "Event"}
    assert len(set(switcher["heroTop"].values())) == 1, switcher["heroTop"]
    assert switcher["notes"] == 0
    # "Reset to Family" stays, for every profile but the run's own.
    assert switcher["reset"] == {"Family": False, "Portrait": True, "Travel": True, "Event": True}


# --- Burst mode from the app (capture times read on the phone) ---------------

BURST_TIMES = ["2026:05:13 11:03:27", "2026:05:13 11:03:29",
               "2026:05:13 11:03:30", "2026:05:13 11:03:37"]
BURST_NAMES = ["1000330417.jpg", "1000330418.jpg", "1000330419.jpg", "1000330420.jpg"]


def _spy_on_uploads(monkeypatch) -> dict:
    """Record the capture_times and orientations fields, and the bytes and EXIF of each file."""
    from PIL import Image

    seen = {"capture_times": None, "orientations": None, "exif_tags": [], "raw": []}
    real_sent, real_ingest = getattr(api, "_sent_capture_times", None), api.ingest
    real_turn = getattr(api, "_sent_orientations", None)

    def sent(raw):
        seen["capture_times"] = raw
        return real_sent(raw)

    def turn(raw):
        seen["orientations"] = raw
        return real_turn(raw)

    def ingest(paths, **kwargs):
        for p in paths:
            seen["raw"].append(Path(p).read_bytes())
            with Image.open(p) as im:
                exif = im.getexif()
                seen["exif_tags"].append(len(exif) + len(exif.get_ifd(0x8769)) + len(exif.get_ifd(0x8825)))
        return real_ingest(paths, **kwargs)

    monkeypatch.setattr(api, "_sent_capture_times", sent, raising=False)
    monkeypatch.setattr(api, "_sent_orientations", turn, raising=False)
    monkeypatch.setattr(api, "ingest", ingest)
    return seen


def _counting_gemini():
    calls = []

    def gemini(paths, photo_ids, profile):
        calls.append(len(photo_ids))
        return _fake_gemini(paths, photo_ids, profile)

    return gemini, calls


def test_app_reads_capture_times_so_a_burst_runs_without_gemini(site, tmp_path, monkeypatch):
    seen = _spy_on_uploads(monkeypatch)
    gemini, calls = _counting_gemini()
    photos = [(name, exif_jpeg(width=WIDTHS[i], seed=i, dto=t))  # each with GPS in its EXIF
              for i, (name, t) in enumerate(zip(BURST_NAMES, BURST_TIMES))]
    out = _drive(site, tmp_path, monkeypatch, None, photos, gemini)

    assert out["mode"] == "burst"
    assert calls == []
    assert {c["shows"] for c in out["fresh"]["cards"]} == {"photo"}
    # The phone sent exactly one thing per photo: its DateTimeOriginal.
    assert json.loads(seen["capture_times"]) == dict(zip(BURST_NAMES, BURST_TIMES))
    # The uploads themselves carry no EXIF at all, so no GPS.
    assert seen["exif_tags"] == [0, 0, 0, 0]


def test_app_photos_without_capture_times_run_set_mode(site, tmp_path, monkeypatch):
    seen = _spy_on_uploads(monkeypatch)
    gemini, calls = _counting_gemini()
    out = _drive(site, tmp_path, monkeypatch, None, gemini=gemini)
    assert out["mode"] == "set"
    assert calls == [len(NAMES)]
    assert seen["capture_times"] is None  # nothing to send, so no field at all


# --- Burst results on a phone that can't decode with createImageBitmap -------
# On the owner's Android phone (2026-11-27) every photo went up uncompressed:
# createImageBitmap rejected them, so no preview was made and every burst card
# showed the placeholder, though the phone can display the photos
# (LEARNINGS 2026-11-27). Headless Chromium decodes them, so the tests make
# its decoders fail the same way.

PHONE_NAMES = ["1000330417.jpg", "1000330418.jpg", "1000330419.jpg", "1000330420.jpg",
               "1000330421.jpg"]
PHONE_TIMES = ["2026:11:27 14:16:41", "2026:11:27 14:16:42", "2026:11:27 14:16:42",
               "2026:11:27 14:16:44", "2026:11:27 14:16:45"]
PHONE_WIDTHS = [320, 336, 352, 368, 384]
PHONE_BLUR = [0.8, 0, 1.0, 0.9, 1.1]  # distinct scores, ranked in another order than picked


def _phone_burst() -> list[tuple[str, bytes]]:
    return [(name, exif_jpeg(width=w, seed=i, dto=t, blur=b))
            for i, (name, t, w, b) in enumerate(zip(PHONE_NAMES, PHONE_TIMES, PHONE_WIDTHS, PHONE_BLUR))]


@pytest.mark.parametrize("breaks", [("createImageBitmap",), ("createImageBitmap", "imgDecode")],
                         ids=["bitmap_rejected", "no_decoder"])
def test_burst_shows_each_photo_when_the_phone_cannot_decode_it(site, tmp_path, monkeypatch, breaks):
    seen = _spy_on_uploads(monkeypatch)
    gemini, calls = _counting_gemini()
    out = _drive(site, tmp_path, monkeypatch, None, _phone_burst(), gemini, breaks)

    assert out["mode"] == "burst"
    assert calls == []
    width_of = dict(zip(PHONE_NAMES, PHONE_WIDTHS))
    fresh = out["fresh"]
    assert sorted(c["id"] for c in fresh["cards"]) == sorted(PHONE_NAMES)
    for card in fresh["cards"]:
        assert card["shows"] == "photo", card
        assert card["width"] == width_of[card["id"]], card
    assert fresh["saveEnabled"]
    assert {c["shows"] for c in out["restored"]["cards"]} == {"placeholder"}
    if breaks == ("createImageBitmap",):
        # Decoded through an <img> instead, so still compressed: no EXIF went up.
        assert seen["exif_tags"] == [0] * len(PHONE_NAMES)


# --- When compression fails, no metadata leaves the phone --------------------

def _gps_bytes() -> list[bytes]:
    import struct
    return [struct.pack(bo + "II", v, 1) for bo in "<>" for v in GPS_LATITUDE]


def test_failed_compression_sends_no_gps_and_no_exif(site, tmp_path, monkeypatch):
    """
    Phone photos with GPS (and XMP, IPTC, a comment, a Motion Photo trailer),
    with compression forced to fail. The server must get the photos with none
    of it, and burst mode must still trigger: the capture times are read from
    the originals before they are cleaned.
    """
    seen = _spy_on_uploads(monkeypatch)
    gemini, calls = _counting_gemini()
    photos = [(name, exif_jpeg(width=w, seed=i, dto=t, blur=b, all_metadata=True))
              for i, (name, t, w, b) in enumerate(zip(PHONE_NAMES, PHONE_TIMES, PHONE_WIDTHS, PHONE_BLUR))]
    for _, data in photos:
        assert _gps_bytes()[0] in data  # the originals carry GPS
    out = _drive(site, tmp_path, monkeypatch, None, photos, gemini,
                 breaks=("createImageBitmap", "imgDecode"))

    assert len(seen["raw"]) == len(PHONE_NAMES)
    assert seen["exif_tags"] == [0] * len(PHONE_NAMES)
    for data in seen["raw"]:
        for planted in (*_gps_bytes(), b"Exif", XMP_TEXT, IPTC_TEXT, COMMENT_TEXT, TRAILER_TEXT):
            assert planted not in data, planted
        assert not {0xE1, 0xE2, 0xED, 0xFE} & set(markers(data))  # no EXIF/XMP, ICC, IPTC, comment
        assert data.endswith(b"\xff\xd9")  # nothing after the image
    assert json.loads(seen["capture_times"]) == dict(zip(PHONE_NAMES, PHONE_TIMES))
    assert out["mode"] == "burst"
    assert calls == []
    assert {c["shows"] for c in out["fresh"]["cards"]} == {"photo"}


def _undecodable() -> bytes:
    """Stands in for a HEIC on Android Chrome: no browser decoder, not a JPEG."""
    import cv2
    import numpy as np

    ok, tiff = cv2.imencode(".tiff", np.random.default_rng(9).integers(0, 256, (240, 300, 3), dtype=np.uint8))
    assert ok
    return tiff.tobytes()


def test_a_photo_that_cannot_be_prepared_is_named_and_not_sent(site, tmp_path, monkeypatch):
    seen = _spy_on_uploads(monkeypatch)
    photos = [(NAMES[0], _jpeg(WIDTHS[0], seed=0)),
              ("IMG_0042.HEIC", _undecodable(), "image/heic"),
              (NAMES[2], _jpeg(WIDTHS[2], seed=2))]
    out = _drive(site, tmp_path, monkeypatch, "burst", photos)

    assert len(seen["raw"]) == 2  # the HEIC never left the phone
    fresh = out["fresh"]
    assert sorted(c["id"] for c in fresh["cards"]) == sorted([NAMES[0], NAMES[2]])
    assert {c["shows"] for c in fresh["cards"]} == {"photo"}
    assert fresh["notice"] == "Couldn't prepare IMG_0042.HEIC for upload, so it wasn't ranked."
    assert out["restored"]["notice"] == fresh["notice"]  # still named after a restore


def test_a_photo_that_cannot_be_prepared_shows_what_failed(site, tmp_path, monkeypatch):
    """The Details line says which stage failed and what the browser said; none of it is sent."""
    photos = [(NAMES[0], _jpeg(WIDTHS[0], seed=0)),
              ("IMG_0042.HEIC", _undecodable(), "image/heic"),
              (NAMES[2], _jpeg(WIDTHS[2], seed=2))]
    out = _drive(site, tmp_path, monkeypatch, "burst", photos,
                 must_not_send=("IMG_0042.HEIC", "createImageBitmap", "not a JPEG", "Decode ("))

    details = out["fresh"]["noticeDetails"]
    assert details["summary"] == "Details"
    assert details["openAtFirst"] is False and details["opens"] is True  # collapsible
    [photo] = details["photos"]
    assert photo["name"] == "IMG_0042.HEIC"
    assert photo["file"] == f"image/heic · {round(len(_undecodable()) / 1024)} KB"
    # Chromium's own words for each decoder, then the stripper's reason.
    assert photo["steps"][0].startswith("Decode (createImageBitmap): InvalidStateError: ")
    assert photo["steps"][1].startswith("Decode (<img>): EncodingError: ")
    assert photo["steps"][2] == "Strip metadata: not a JPEG: the file starts like TIFF"
    assert len(photo["steps"]) == 3
    assert "Android" in details["browser"]

    # Nothing about it reached the server: not its name, not what failed.
    [form] = out["rankForms"]
    assert form["sent"] == []
    assert set(form["fields"]) <= {"files", "profile", "capture_times", "orientations"}
    # In memory only: a restored result still names the photo but has no details.
    assert out["restored"]["notice"] == out["fresh"]["notice"]
    assert out["restored"]["noticeDetails"] is None


def test_unreadable_photos_show_each_failed_stage_on_the_message_screen(site, tmp_path, monkeypatch):
    """
    The owner's phone on 2026-11-28: 5 JPEGs, 4 "couldn't prepare", 1 left. Both
    decoders AND the strip fallback failed, and the stripper cleans every real
    phone JPEG we hold, so the bytes could not be read. Each failure now shows
    on the screen, in the browser's words, so the cause can be read off the phone.
    """
    names = [f"10003304{n}.jpg" for n in range(17, 22)]
    photos = [(name, _jpeg(320 + 16 * i, seed=i)) for i, name in enumerate(names)]
    out = _drive(site, tmp_path, monkeypatch, "burst", photos, unreadable=tuple(names[1:]))

    assert out["rankRequests"] == 0  # nothing is sent
    fresh = out["fresh"]
    # Every photo it couldn't prepare had become unreadable: the phone says so,
    # and asks for a new pick (2026-11-29).
    assert fresh["message"]["title"] == "Couldn't read these photos."
    assert fresh["message"]["body"] == "Android lost access to these photos — pick them again."
    details = fresh["details"]
    assert details["summary"] == "Details"
    assert details["openAtFirst"] is False and details["opens"] is True
    assert [p["name"] for p in details["photos"]] == names[1:]
    unreadable = ("NotReadableError: The requested file could not be read, typically due to "
                  "permission problems that have occurred after a reference to a file was acquired.")
    for photo, (_, data) in zip(details["photos"], photos[1:]):
        assert photo["file"] == f"image/jpeg · {round(len(data) / 1024)} KB"
        assert photo["steps"] == [
            f"Read capture time (first 128 KB): {unreadable}",
            "Decode (createImageBitmap): InvalidStateError: The source image could not be decoded.",
            "Decode (<img>): EncodingError: The source image cannot be decoded.",
            f"Read the file: {unreadable}",
        ]


def test_too_few_photos_left_shows_a_message_and_sends_nothing(site, tmp_path, monkeypatch):
    photos = [(NAMES[0], _jpeg(WIDTHS[0], seed=0)), ("IMG_0042.HEIC", _undecodable(), "image/heic")]
    out = _drive(site, tmp_path, monkeypatch, "burst", photos)
    assert out["rankRequests"] == 0
    assert out["fresh"]["message"] == {
        "eyebrow": "Couldn't prepare",
        "title": "Not enough photos to rank.",
        "body": "Couldn't prepare IMG_0042.HEIC for upload, so only 1 photo is left to rank. "
                "PhotoRank needs at least 2.",
    }


# Burst-note wording (frontend/src/lib/notes.js) -> the axis it is about.
BEST = {"Sharpest face": "face_sharpness", "Sharpest overall": "sharpness",
        "Best-exposed face": "face_exposure", "Best exposure": "exposure"}
BETTER = {"Sharper face": "face_sharpness", "Sharper overall": "sharpness",
          "Better-exposed face": "face_exposure", "Better exposure": "exposure"}
WORSE = {"softer face": "face_sharpness", "softer overall": "sharpness",
         "face less well exposed": "face_exposure", "weaker exposure": "exposure"}


def _shown(photo: dict, axis: str) -> float:
    return round(photo["score_breakdown"][axis]["raw"], 1)  # as the breakdown shows it


def test_burst_notes_are_true_for_each_photo(site, tmp_path, monkeypatch):
    out = _drive(site, tmp_path, monkeypatch, None, _phone_burst())
    assert out["mode"] == "burst"
    ranked = out["response"]["ranked"]
    note = {c["id"]: c["note"] for c in out["fresh"]["cards"]}
    top, rest = ranked[0], ranked[1:]

    # Only №1 is the best at anything in this set, and it really is.
    best = note[top["photo_id"]].removesuffix(" in this set.")
    assert best in BEST, note
    assert all(_shown(top, BEST[best]) > _shown(p, BEST[best]) for p in rest), (note, ranked)

    # Every other photo is described against №1, truthfully.
    for p in rest:
        text = note[p["photo_id"]]
        assert "in this set" not in text, note
        if ", but " in text:
            better, worse = text.removesuffix(".").split(" than №1, but ")
            assert _shown(p, BETTER[better]) > _shown(top, BETTER[better]), (text, p, top)
        else:
            worse = text.removesuffix(" than №1.").lower()
        assert _shown(p, WORSE[worse]) < _shown(top, WORSE[worse]), (text, p, top)
    assert len(set(note.values())) > 1


# --- A sideways photo is scored and shown upright, however it was prepared ---
# Cameras often store pixels sideways with an EXIF Orientation tag. Compression
# applies it (the browser decodes upright); stripping drops it, so for stripped
# uploads the app sends the orientation and the server turns them upright.

SIDEWAYS = 6  # stored 320x240; shown 240x320, turned 90 degrees clockwise


def _sideways_burst() -> list[tuple[str, bytes]]:
    return [(name, exif_jpeg(width=320, seed=i, dto=t, blur=1.0, orientation=SIDEWAYS, all_metadata=True))
            for i, (name, t) in enumerate(zip(PHONE_NAMES[:3], PHONE_TIMES[:3]))]


def _spy_on_scoring(monkeypatch) -> dict:
    """The pixels each photo was scored on, by photo_id."""
    import cv2

    scored, real = {}, api.compute_burst_scores

    def spy(path, photo_id=None):
        scored[photo_id] = cv2.imread(str(path))
        return real(path, photo_id=photo_id)

    monkeypatch.setattr(api, "compute_burst_scores", spy)
    return scored


def _upright(data: bytes):
    import cv2
    import numpy as np

    stored = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION)
    return cv2.rotate(stored, cv2.ROTATE_90_CLOCKWISE)


def _correlation(a, b) -> float:
    import cv2
    import numpy as np

    a, b = (cv2.cvtColor(x, cv2.COLOR_BGR2GRAY).astype(float).ravel() for x in (a, b))
    return float(np.corrcoef(a, b)[0, 1])


@pytest.mark.parametrize("breaks", [(), ("createImageBitmap",), ("createImageBitmap", "imgDecode")],
                         ids=["compressed", "compressed_via_img", "stripped"])
def test_a_sideways_photo_is_scored_and_shown_upright(site, tmp_path, monkeypatch, breaks):
    seen = _spy_on_uploads(monkeypatch)
    scored = _spy_on_scoring(monkeypatch)
    photos = _sideways_burst()
    out = _drive(site, tmp_path, monkeypatch, None, photos, breaks=breaks)
    assert out["mode"] == "burst"

    # Only a stripped upload sends its orientation; a compressed one is upright
    # already, and turning it again would put it on its side.
    stripped = "imgDecode" in breaks
    sent = json.loads(seen["orientations"]) if seen["orientations"] else None
    assert sent == ({name: SIDEWAYS for name, _ in photos} if stripped else None)
    if stripped:
        assert seen["exif_tags"] == [0] * len(photos)  # the value went in its own field

    for name, data in photos:
        upright = _upright(data)
        assert scored[name].shape[:2] == upright.shape[:2] == (320, 240), name
        assert _correlation(scored[name], upright) > 0.9, name
    assert {c["width"] for c in out["fresh"]["cards"]} == {240}  # shown upright too


# --- Burst ranks every photo; far-softer frames are flagged, not dropped ------
# 2026-11-27: an indoor selfie burst lost frames at blur_raw 59, 69 and 99 to a
# fixed gate (< 100) that the owner judged fine. Burst mode now ranks every
# readable photo and flags a frame below 0.2 x №1's blur_raw (core/rank.py).

SOFT_BURST = [0, 0.35, 2.2, 2.4, 2.6]  # blur sigma: the last 3 are far softer, below 100


def test_a_burst_ranks_every_photo_and_flags_the_soft_ones(site, tmp_path, monkeypatch):
    photos = [(name, exif_jpeg(width=w, seed=i, dto=t, blur=b))
              for i, (name, t, w, b) in enumerate(zip(PHONE_NAMES, PHONE_TIMES, PHONE_WIDTHS, SOFT_BURST))]
    out = _drive(site, tmp_path, monkeypatch, None, photos)
    assert out["mode"] == "burst"
    ranked = out["response"]["ranked"]
    flagged = {p["photo_id"] for p in ranked if p["softer_than_top"]}
    assert flagged == set(PHONE_NAMES[2:])
    assert min(p["blur_raw"] for p in ranked) < 100  # the old gate would have dropped these

    for screen in (out["fresh"], out["restored"]):
        assert sorted(c["id"] for c in screen["cards"]) == sorted(PHONE_NAMES)  # all 5 ranked
        assert screen["leftOut"] == [] and screen["notice"] is None
        assert screen["meta"] == "Burst · 5 photos"
        assert screen["explainer"] == "Burst: near-identical shots ranked on sharpness and exposure only."
        assert not screen["switcherShown"]
        for card in screen["cards"]:
            assert card.get("flag") == ("Noticeably softer than №1" if card["id"] in flagged else None), card


# --- A deploy reaches an app that stays open ----------------------------------
# Android keeps an installed PWA alive in memory, so reopening it doesn't
# reload it: on 2026-11-27 the owner's phone ran a bundle two deploys old.

def test_a_new_deploy_reaches_an_open_app(redeploy_site, tmp_path, monkeypatch):
    site, dist = redeploy_site
    out = _drive(site, tmp_path, monkeypatch, "burst", redeploy=dist)
    r = out["redeploy"]
    # Coming back to the front on a result: it waits, so the result isn't lost ...
    assert r["onResults"]["stillShowsResults"]
    assert r["onResults"]["running"] != r["first"]
    # ... and "New batch" starts on the new build.
    assert r["afterNewBatch"] == r["first"]
    # Back to the front on the upload screen, nothing picked: it reloads.
    assert r["afterResume"] == r["second"]


# --- Full-screen photo viewer --------------------------------------------------

def test_full_screen_viewer(site, tmp_path, monkeypatch):
    # Larger than the compression target, so the original (1600 px wide) and the
    # compressed preview (about 1414) differ. The last one fails scoring, so it
    # is left out, and the viewer must show it last.
    names = ["1000330417.jpg", "1000330418.jpg", "1000330419.jpg", "1000330420.jpg"]
    photos = [(n, exif_jpeg(width=1600, height=1200, seed=i, blur=1.0)) for i, n in enumerate(names)]
    real = api.compute_technical_scores

    def fails_on_the_last(path, photo_id=None):
        if photo_id == names[3]:
            raise ValueError("Could not read image")
        return real(path, photo_id=photo_id)

    monkeypatch.setattr(api, "compute_technical_scores", fails_on_the_last)
    out = _drive(site, tmp_path, monkeypatch, "set", photos, viewer=True)
    v = out["viewer"]
    assert [e["photo_id"] for e in out["response"]["left_out"]] == [names[3]]

    # Every photo, in the order on screen: rank order, then left out.
    slides = v["slides"]
    assert [s["name"] for s in slides] == v["order"] and len(slides) == 4
    assert v["order"][-1] == names[3]
    assert [s["index"] for s in slides] == [0, 1, 2, 3]
    assert slides[0]["title"].startswith("№1 · ") and slides[0]["title"].endswith("/10")
    assert slides[1]["title"].startswith("№2 · ")
    assert slides[3]["title"] == "Left out"
    assert slides[0]["count"] == "1 / 4"
    # The original, at full resolution, not the compressed preview.
    assert {s["width"] for s in slides} == {1600}
    assert slides[0]["focus"] == "Close"  # focus moved into the dialog

    assert v["pinched"] > 1.5  # two-finger spread zooms in
    assert v["afterArrowLeft"]["index"] == 2
    assert v["afterEscape"] is None
    assert v["fromRunnerUp"]["index"] == 1
    assert v["afterSwipeDown"] is None
    assert v["fromLeftOut"]["index"] == 3 and v["fromLeftOut"]["title"] == "Left out"
    assert v["afterClose"] is None

    # A result restored from sessionStorage has no photos: nothing opens.
    assert out["restored"]["openers"] == 0
    assert v["restoredOpens"] is False


def test_lost_access_asks_for_a_new_pick_and_the_new_pick_ranks(site, tmp_path, monkeypatch):
    """
    The owner's phone, 2026-11-29: after a failed prepare, every read of the
    picked photos failed with NotReadableError, and only picking them again
    worked. The button now opens the picker instead of trying again, and the
    new pick (the same photos, new File objects) ranks.
    """
    names = [f"10003322{n}.jpg" for n in range(63, 67)]
    photos = [(name, _jpeg(320 + 16 * i, seed=i)) for i, name in enumerate(names)]
    out = _drive(site, tmp_path, monkeypatch, "burst", photos, unreadable=tuple(names), repick=True)

    assert out["errors"] == []
    message = out["fresh"]["message"]
    assert message["eyebrow"] == "Couldn't prepare"
    assert message["body"] == "Android lost access to these photos — pick them again."
    assert [p["name"] for p in out["fresh"]["details"]["photos"]] == names   # each photo once

    repick = out["repick"]
    assert repick["label"] == "Pick photos again"
    assert repick["picker"] is True                        # the tap opened the photo picker
    assert repick["selected"] == "4 photos selected"       # back on the upload screen, selected
    assert repick["rankRequests"] == 1
    assert sorted(card["id"] for card in repick["result"]["cards"]) == sorted(names)
    assert all(card["shows"] == "photo" for card in repick["result"]["cards"])
