"""
Full shoot, step B2a, in headless Chromium on an emulated Android phone
(tests/e2e/full_shoot.mjs): pick a shoot, prepare it on the phone, group it.

What must hold (docs/V2-PLAN.md §9.2, §9.5, §9.8, §11.2 B2a):
- Nothing leaves the phone: no request but the app's own files.
- Every stored copy is a fixed 1.5 MP JPEG that passes the Pi's own check
  (api/shrunk_jpeg.py) and carries no EXIF and no colour profile.
- The sets are the ones core/group.py finds from the same features.
- A killed run resumes, preparing only what wasn't; lost access asks for a
  new pick; a shoot from another version is never read; New shoot empties
  the phone's storage.

Needs node, the frontend dev dependencies and Chromium:
    cd frontend && npm install && npx playwright install chromium
"""

import base64
import io
import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest
from PIL import Image

from api.main import _SpaStaticFiles
from api.shrunk_jpeg import problem
from core.group import group_photos
from tests.exif_jpeg import jpeg as exif_jpeg
from tests.test_results_photos_e2e import _free_port

FRONTEND = Path(__file__).resolve().parent.parent / "frontend"
DRIVER = Path(__file__).resolve().parent / "e2e" / "full_shoot.mjs"

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None or not (FRONTEND / "node_modules" / "playwright").is_dir(),
    reason="needs node and frontend dev dependencies (cd frontend && npm install)",
)

# Three moments: gaps of 3 and 4 minutes between them, 2 s within.
TIMES = ["2026:05:13 10:00:00", "2026:05:13 10:00:02", "2026:05:13 10:00:04",
         "2026:05:13 10:03:00", "2026:05:13 10:03:02",
         "2026:05:13 10:07:00", "2026:05:13 10:07:02"]
NAMES = [f"DSC0{n:04d}.JPG" for n in range(1, len(TIMES) + 1)]


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    import uvicorn

    dist = tmp_path_factory.mktemp("dist")
    subprocess.run(["node", "node_modules/vite/bin/vite.js", "build", "--outDir", str(dist),
                    "--emptyOutDir", "--logLevel", "warn"],
                   cwd=FRONTEND, check=True, timeout=300, env=dict(os.environ))
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(_SpaStaticFiles(directory=dist, html=True),
                                           host="127.0.0.1", port=port, log_level="warning"))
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


def _write(folder, items):
    """Each photo once, under its own name: picking a path twice picks the same photo."""
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for name, data in items:
        path = folder / name
        if not path.exists():
            path.write_bytes(data)
        paths.append(str(path))
    return paths


def _shoot_photos():
    # Small noise photos: each is scaled UP to 1.5 MP on the phone.
    return [(name, exif_jpeg(width=320 + 8 * i, height=240, seed=i, dto=t, orientation=1 if i else 6))
            for i, (name, t) in enumerate(zip(NAMES, TIMES, strict=True))]


def _drive(site, tmp_path, scenario, files, more=(), **extra):
    folder = tmp_path / "photos"
    spec = {"url": site, "scenario": scenario, "files": _write(folder, files),
            "more": _write(folder, more), **extra}
    proc = subprocess.run(["node", str(DRIVER)], input=json.dumps(spec),
                          capture_output=True, text=True, timeout=300, check=False)
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    if "skip" in out:
        pytest.skip(f"Chromium unavailable ({out['skip']}); run: npx playwright install chromium")
    return out


def _only_app_files(out):
    sent = [r for r in out["requests"] if r["method"] != "GET" or r["path"].startswith(("/shoot", "/rank"))]
    assert sent == [], sent


@pytest.fixture(scope="module")
def run(site, tmp_path_factory):
    tmp = tmp_path_factory.mktemp("run")
    photos = _shoot_photos()
    big = Image.linear_gradient("L").resize((8400, 6200)).convert("RGB")   # 52 MP: decoded at 1.5 MP
    exif = Image.Exif()
    exif[0x0112] = 6
    exif.get_ifd(0x8769)[0x9003] = "2026:05:13 10:07:04"
    buf = io.BytesIO()
    big.save(buf, "JPEG", quality=70, exif=exif.tobytes())
    huge = bytearray(exif_jpeg(width=320, height=240, seed=99, dto="2026:05:13 10:07:06"))
    sof = huge.index(b"\xff\xc0")
    huge[sof + 5:sof + 9] = (12000).to_bytes(2, "big") + (20000).to_bytes(2, "big")   # claims 240 MP
    png = io.BytesIO()
    Image.new("RGB", (40, 30)).save(png, "PNG")
    first = photos[:4]
    more = [photos[3], *photos[4:], ("DSC09999.JPG", buf.getvalue()), ("HUGE.JPG", bytes(huge)),
            ("IMG_0001.PNG", png.getvalue())]
    return _drive(site, tmp, "run", first, more, exportRecords=True), photos


def test_nothing_leaves_the_phone(run):
    out, _ = run
    assert out["errors"] == []
    _only_app_files(out)


def test_picks_add_up_and_repeats_are_skipped(run):
    out, _ = run
    assert out["picked"]["afterFirst"] == "4 photos picked"
    assert out["picked"]["count"] == "9 photos picked"      # 7 + the 52 MP + the 240 MP; the PNG isn't counted
    assert out["picked"]["notice"] == "1 already picked, skipped · 1 not JPEG, will be left out."
    assert out["picked"]["cta"] == "Prepare 9 photos"


def test_every_stored_copy_is_a_clean_1_5_mp_jpeg_that_the_pi_accepts(run):
    out, _ = run
    photos = out["stored"]["photos"]
    assert sorted(p["photo_id"] for p in photos) == sorted([*NAMES, "DSC09999.JPG"])
    for p in photos:
        data = base64.b64decode(p["shrunk_b64"])
        assert problem(data) is None, p["photo_id"]                 # the Pi's own check
        with Image.open(io.BytesIO(data)) as im:
            assert 1_470_000 <= im.width * im.height <= 1_530_000
            assert (im.width, im.height) == (p["width"], p["height"])
            assert not {"exif", "icc_profile", "xmp", "comment"} & set(im.info), p["photo_id"]
        assert p["shrunk_type"] == "image/jpeg" and p["shrunk_size"] == len(data)
        assert p["segments"] == "SOI · DQT×2 · SOF0 · DHT×4 · SOS · EOI"
        assert p["thumb_size"] > 0
        # Only these fields are stored with a copy: no filename, no other EXIF.
        assert p["keys"] == sorted(["photo_id", "shrunk", "thumb", "width", "height", "bytes",
                                    "captured_at_ms", "time_source", "dhash", "hist", "segments",
                                    "decoder", "prepare_ms"])
    by_id = {p["photo_id"]: p for p in photos}
    assert by_id[NAMES[0]]["height"] > by_id[NAMES[0]]["width"]       # orientation 6: upright
    assert by_id["DSC09999.JPG"]["decoder"] == "resize"                 # over 50 MP
    assert by_id["DSC09999.JPG"]["height"] > by_id["DSC09999.JPG"]["width"]   # and turned
    assert {by_id[n]["decoder"] for n in NAMES} == {"full"}
    assert out["stored"]["originals"] == 0


def test_the_sets_match_core_group(run):
    out, _ = run
    features = [{k: p[k] for k in ("photo_id", "captured_at_ms", "time_source", "dhash", "hist")}
                for p in out["stored"]["photos"]]
    expected = [g["photo_ids"] for g in group_photos(features)["groups"]]
    shown = [s["photos"] for s in out["grouped"]["sets"]]
    assert shown == expected
    assert shown == [NAMES[0:3], NAMES[3:5], [*NAMES[5:7], "DSC09999.JPG"]]
    assert out["grouped"]["title"] == "Found 3 sets in 8 photos."
    assert [s["chip"] for s in out["grouped"]["sets"]] == ["First set", "Time gap · 2 min 56 s",
                                                          "Time gap · 3 min 58 s"]
    assert all(all(s["thumbs"]) for s in out["grouped"]["sets"])
    times = {p["photo_id"]: (p["captured_at_ms"], p["time_source"]) for p in out["stored"]["photos"]}
    assert times[NAMES[0]] == (1778666400000 + 420, "exif_subsec")    # 10:00:00.42, as if UTC


def test_left_out_and_details_name_what_happened(run):
    out, _ = run
    assert out["grouped"]["leftOut"] == ["HUGE.JPG · Too large to prepare on this phone",
                                         "IMG_0001.PNG · Not a JPEG: Full shoot takes JPEG only"]
    assert any("240.0 MP; the limit is 200 MP" in d for d in out["grouped"]["details"])


def test_debug_shows_the_checks_and_the_boundaries(run):
    out, _ = run
    debug = out["grouped"]["debug"]
    assert debug["The Pi's check"] == "8 of 8 copies pass"
    assert debug["Segments (8)"] == "SOI · DQT×2 · SOF0 · DHT×4 · SOS · EOI"
    assert debug["Sets"] == "3, ordered by capture time"
    assert debug["Decoders"] == "full 7, resize 1"
    assert debug["Photos"] == "10 picked, 8 prepared, 0 to prepare, 2 left out"
    import hashlib
    assert debug["Boundary fingerprint"] == hashlib.sha256(f"{NAMES[3]}\n{NAMES[5]}".encode()).hexdigest()[:8]
    assert debug["Boundaries"].startswith(f"{NAMES[3]} time_gap 176s dh ")


def test_it_reopens_after_a_reload_and_quick_pick_offers_it(run):
    out, _ = run
    assert out["reopened"]["title"] == out["grouped"]["title"]
    assert [s["photos"] for s in out["reopened"]["sets"]] == [s["photos"] for s in out["grouped"]["sets"]]
    assert out["card"].startswith("Your shoot from ") and out["card"].endswith("· 9 photosOpen")


def test_a_killed_run_resumes_and_prepares_only_the_rest(site, tmp_path):
    out = _drive(site, tmp_path, "resume", _shoot_photos(), slowMs=400, resumeAfter=3)
    assert out["errors"] == []
    _only_app_files(out)
    done_before = len(out["beforeRepick"]["photos"])
    assert done_before >= 3
    assert out["prompt"]["sub"] == f"Re-select your photos to continue ({done_before} of 7 prepared)."
    assert out["grouped"]["title"] == "Found 3 sets in 7 photos."
    assert out["grouped"]["decodes"] == 7 - done_before            # after the reload: only the rest


def test_lost_access_asks_for_a_new_pick(site, tmp_path):
    out = _drive(site, tmp_path, "lost", _shoot_photos())
    assert out["errors"] == []
    assert out["prompt"] == {"title": "Couldn't read these photos.",
                             "sub": "Android lost access to these photos — pick them again."}
    assert out["grouped"]["title"] == "Found 3 sets in 7 photos."
    assert out["grouped"]["details"] == []                          # not "couldn't prepare"


def test_a_shoot_from_another_version_is_never_read_only_deleted(site, tmp_path):
    out = _drive(site, tmp_path, "version", _shoot_photos()[:3])
    assert out["errors"] == []
    assert out["version"] == {"title": "This shoot was saved by an older version.", "button": "Start new"}
    assert out["after"] == {"shoots": [], "photos": [], "originals": 0}


def test_new_shoot_empties_the_phone(site, tmp_path):
    out = _drive(site, tmp_path, "newshoot", _shoot_photos()[:3])
    assert out["errors"] == []
    assert len(out["stored"]["photos"]) == 3
    assert out["after"] == {"shoots": [], "photos": [], "originals": 0}


def test_too_few_jpegs_cant_start(site, tmp_path):
    out = _drive(site, tmp_path, "run", _shoot_photos()[:1])
    assert out["picked"]["error"] == "Pick at least 2 JPEGs."
    assert out["picked"]["cta"] == "Choose photos to prepare"
