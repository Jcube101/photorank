"""
Full shoot, step B2a, in headless Chromium on an emulated Android phone
(tests/e2e/full_shoot.mjs): pick a shoot, prepare it on the phone, group it.

What must hold (docs/V2-PLAN.md §9.2, §9.5, §9.8, §11.2 B2a):
- Nothing leaves the phone: no request but the app's own files.
- Every stored copy is a fixed 1.5 MP JPEG that passes the Pi's own check
  (api/shrunk_jpeg.py) and carries no EXIF and no colour profile.
- The sets are the ones core/group.py finds from the same features.
- Each pick is prepared before the picker opens again (a second pick can
  make Android take back the first, LEARNINGS 2026-12-03): preparing starts
  on the pick, and the sets screen offers "Add more photos" for the next.
- A killed run (the renderer crashed mid-photo) reopens saying how many are
  prepared; a new pick, with new file dates as Android's picker gives them,
  is matched and counted, and "Continue preparing" prepares only the rest.
  While photos still to prepare are held, the picker isn't offered.
- Going off screen mid-run waits after the photo in progress and, back on
  screen, checks which photos can still be read: if all can, it carries on by
  itself; any it can't are asked for at the end. Debug says how many of each
  pick could still be read. A re-pick's photos that aren't in the shoot are
  offered, and added if asked. New shoot after lost access starts clean. The
  wake lock is taken again after a drop. A shoot from another version is
  never read; New shoot empties the phone's storage.

Needs node, the frontend dev dependencies and Chromium:
    cd frontend && npm install && npx playwright install chromium
"""

import base64
import io
import json
import os
import re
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
from scripts.phone_parity import boundary_fingerprint, boundary_text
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
    again = _write(tmp / "photos", photos[:2])     # already in the shoot
    return _drive(site, tmp, "run", first, more, exportRecords=True, again=again), photos


def test_nothing_leaves_the_phone(run):
    out, _ = run
    assert out["errors"] == []
    _only_app_files(out)


def test_each_pick_is_prepared_before_the_next(run):
    out, _ = run
    # Android's picker takes 100 at a time (the owner, 2026-12-02), and a
    # second pick can take back the first (2026-12-03): each pick is prepared
    # at once, and the sets screen offers the next.
    picked = out["picked"]
    assert picked["hints"] == ["JPEG · 2–300 photos", "Up to 100 at a time; add more after."]
    assert picked["footnote"] == "Preparing starts as soon as you pick · nothing is uploaded yet · kept for 7 days"
    assert picked["error"] is None
    assert picked["eyebrow"] == "Preparing on this phone"   # straight from the pick, no Prepare button
    before = out["added"]["before"]
    assert re.fullmatch(r"Found \d sets? in 4 photos\.", before["title"])
    assert before["add"] == "Add more photos"
    assert before["hint"] == "More from this shoot: up to 100 at a time."
    assert before["inputs"] == 1                            # the only picker on the sets screen
    assert out["added"]["title"] == "Found 3 sets in 8 photos."
    assert out["added"]["notice"] == "1 already in this shoot, skipped · 1 not JPEG, will be left out."
    assert out["added"]["error"] is None
    # Picking photos already in the shoot changes nothing.
    assert out["again"]["notice"] == "All 2 are already in this shoot."
    assert out["again"]["title"] == "Found 3 sets in 8 photos."
    assert out["grouped"]["debug"]["Picks"] == "4 + 6"     # the repeat isn't added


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
    assert by_id["DSC09999.JPG"]["height"] > by_id["DSC09999.JPG"]["width"]   # 52 MP, turned
    # Every photo decodes straight to its 1.5 MP size, scaled down or up.
    assert {p["decoder"] for p in photos} == {"resize"}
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
    assert debug["Decoders"] == "resize 8"
    assert debug["Photos"] == "10 picked, 8 prepared, 0 to prepare, 2 left out"
    assert not {"Access checks", "Re-picks", "Stops"} & set(debug)
    # The fingerprint hashes set sizes and capture times, and the CLI's parity
    # script computes the same from the same features.
    features = [{k: p[k] for k in ("photo_id", "captured_at_ms", "time_source", "dhash", "hist")}
                for p in out["stored"]["photos"]]
    assert debug["Boundary fingerprint"] == boundary_fingerprint(group_photos(features), features)
    assert boundary_text(group_photos(features), features).splitlines()[1] == "2 1778666580420"   # 10:03:00.42
    assert debug["Boundaries"].startswith(f"s02 10:03:00 ×2 {NAMES[3]} time_gap 176s dh ")


def test_it_reopens_after_a_reload_and_quick_pick_offers_it(run):
    out, _ = run
    assert out["reopened"]["title"] == out["grouped"]["title"]
    assert [s["photos"] for s in out["reopened"]["sets"]] == [s["photos"] for s in out["grouped"]["sets"]]
    assert out["card"].startswith("Your shoot from ") and out["card"].endswith("· 9 photosOpen")
    # Chrome's answer, read again on reopening: never "unknown" (LEARNINGS 2026-12-02).
    persisted = out["grouped"]["debug"]["Persistent storage"]
    assert persisted in ("granted", "not granted")
    assert out["reopened"]["debug"]["Persistent storage"] == persisted


def _photos_word(n):
    return f"{n} photo" if n == 1 else f"{n} photos"


def test_a_killed_run_resumes_from_a_new_pick_and_prepares_only_the_rest(site, tmp_path):
    photos = _shoot_photos()
    folder = tmp_path / "photos"
    paths = _write(folder, photos)
    other = _write(folder, [("OTHER.JPG", exif_jpeg(seed=50, dto="2026:05:13 11:00:00"))])
    # After the kill: first five of the seven and one photo from elsewhere,
    # then all seven. Each pick comes back with new dates.
    out = _drive(site, tmp_path, "kill", photos, slowMs=400, killAfter=3,
                 repicks=[paths[:5] + other, paths])
    assert out["errors"] == []
    _only_app_files(out)
    done = len(out["beforeRepick"]["photos"])
    assert 3 <= done <= 4                                   # the photo being prepared is lost, no more
    assert out["prompt"] == {
        "eyebrow": "Preparing paused", "title": f"{done} of 7 prepared.",
        "sub": f"PhotoRank stopped before it finished. The {done} prepared photos are kept. "
               f"Pick the shoot's photos again to prepare the other {7 - done}.",
        "summary": [], "cta": "Select photos", "hint": "Up to 100 at a time; add more after.",
        "links": ["New shoot"]}

    first, second = out["steps"]
    assert first["title"] == f"{done} of 7 prepared."
    assert first["summary"] == [
        "You picked 6 photos: 5 are in this shoot, 1 isn't.",
        "Add the new photo to this shoot?Add it",          # not added: Continue leaves it out
        f"{done} of 7 are already prepared; {5 - done} {'is' if 5 - done == 1 else 'are'} ready to prepare.",
        "2 photos still to prepare weren't picked: pick them after these are prepared."]
    assert first["cta"] == f"Continue preparing {_photos_word(5 - done)}"
    assert first["links"] == ["New shoot"]                  # no picker while photos are held
    # It prepared those, then asks for the two not picked.
    assert first["after"]["title"] == "5 of 7 prepared."
    assert first["after"]["sub"] == "Pick the shoot's photos again to prepare the other 2. Those already prepared are skipped."
    assert first["after"]["cta"] == "Select photos"
    assert second["summary"] == ["You picked 7 photos: all are in this shoot.",
                                 "5 of 7 are already prepared; 2 are ready to prepare."]
    assert second["cta"] == "Continue preparing 2 photos"

    assert out["grouped"]["title"] == "Found 3 sets in 7 photos."
    assert out["grouped"]["decodes"] == 7 - done            # after the kill: only the rest
    debug = out["grouped"]["debug"]
    assert debug["Photos"] == "7 picked, 7 prepared, 0 to prepare, 0 left out"
    assert debug["Stops"] == f"after {done} prepared, on screen"
    assert debug["Re-picks"] == ("6 picked, 5 in this shoot (5 with a new date), 1 not; "
                                 "7 picked, 7 in this shoot (7 with a new date), 0 not")


def test_lost_access_asks_for_a_new_pick(site, tmp_path):
    out = _drive(site, tmp_path, "lost", _shoot_photos())
    assert out["errors"] == []
    assert out["prompt"]["title"] == "Couldn't read these photos."
    assert out["prompt"]["sub"] == "Android lost access to these photos — pick them again."
    assert out["prompt"]["cta"] == "Select photos"
    assert out["repicked"]["summary"] == ["You picked 7 photos: all are in this shoot.",
                                          "0 of 7 are already prepared; 7 are ready to prepare."]
    assert out["repicked"]["cta"] == "Continue preparing 7 photos"
    assert out["grouped"]["title"] == "Found 3 sets in 7 photos."
    assert out["grouped"]["details"] == []                          # not "couldn't prepare"
    debug = out["grouped"]["debug"]
    assert "Stops" not in debug                                     # it never closed
    assert re.fullmatch(r"after 0 prepared, on screen; readable: 0 of 7 picked \d+ s before", debug["Access checks"])


def test_photos_still_readable_are_prepared_and_the_rest_asked_for_after(site, tmp_path):
    # Android took back 4 of the 7: the first fails at 0 prepared, the run
    # carries on with the 3 it can still read, then asks for the 4.
    photos = _shoot_photos()
    out = _drive(site, tmp_path, "lostsome", photos, unreadable=NAMES[:4])
    assert out["errors"] == []
    assert out["prompt"] == {
        "eyebrow": "Preparing paused", "title": "3 of 7 prepared.",
        "sub": "Android took back access to 4 photos still to prepare. The 3 prepared photos are kept. "
               "Pick the shoot's photos again to prepare them; those already prepared are skipped.",
        "summary": [], "cta": "Select photos", "hint": "Up to 100 at a time; add more after.",
        "links": ["New shoot"]}
    assert out["repicked"]["summary"] == ["You picked 7 photos: all are in this shoot.",
                                          "3 of 7 are already prepared; 4 are ready to prepare."]
    assert out["grouped"]["title"] == "Found 3 sets in 7 photos."
    assert out["grouped"]["details"] == []
    assert out["grouped"]["decodes"] == 7                   # each photo decoded once
    assert re.fullmatch(r"after 0 prepared, on screen; readable: 3 of 7 picked \d+ s before",
                        out["grouped"]["debug"]["Access checks"])


def test_new_shoot_after_lost_access_starts_clean(site, tmp_path):
    # The owner's sequence: access lost, New shoot, pick in two parts, prepare.
    photos = _shoot_photos()
    out = _drive(site, tmp_path, "lostnew", photos[:4], photos[4:])
    assert out["errors"] == []
    assert out["prompt"]["title"] == "Couldn't read these photos."
    assert out["cleared"] == {"shoots": [], "photos": [], "originals": 0}
    assert out["picked2"]["error"] is None
    assert out["added"]["title"] == "Found 3 sets in 7 photos."
    assert out["grouped"]["details"] == []
    debug = out["grouped"]["debug"]
    assert debug["Photos"] == "7 picked, 7 prepared, 0 to prepare, 0 left out"
    assert debug["Picks"] == "4 + 3"
    assert not {"Access checks", "Re-picks", "Stops"} & set(debug)    # nothing from the old shoot
    assert len(out["stored"]["photos"]) == 7


def test_going_off_screen_waits_then_carries_on_if_it_can_still_read(site, tmp_path):
    # On the owner's phone, after going home mid-prepare, all 71 photos could
    # still be read (2026-12-03): it checks, then carries on by itself.
    out = _drive(site, tmp_path, "hidden", _shoot_photos(), slowMs=600)
    assert out["errors"] == []
    assert out["dropped"]["wake"]["requests"] == 2                  # taken again after a drop on screen
    hidden = out["hidden"]
    assert hidden["after2s"] - hidden["atHide"] <= 1                # only the photo already started
    assert hidden["wake"]["requests"] == 2                          # not asked while hidden
    done = len(out["whileHidden"]["photos"])
    assert 1 <= done <= 3
    assert out["grouped"]["title"] == "Found 3 sets in 7 photos."
    assert out["grouped"]["decodes"] == 7                           # each photo once, no re-pick
    debug = out["grouped"]["debug"]
    assert re.fullmatch(rf"after {done} prepared, off screen; on return, readable: {7 - done} of {7 - done} picked \d+ s before",
                        debug["Access checks"])
    assert "Re-picks" not in debug


def test_access_lost_while_away_asks_for_those_photos_and_offers_new_ones(site, tmp_path):
    # Android took back every picked photo while the app was off screen. Back
    # on screen it asks for them; the re-pick has one photo not in the shoot,
    # which it offers to add (the owner, 2026-12-03), and adds when asked.
    photos = _shoot_photos()
    folder = tmp_path / "photos"
    paths = _write(folder, photos)
    other = _write(folder, [("OTHER.JPG", exif_jpeg(seed=50, dto="2026:05:13 11:00:00"))])
    out = _drive(site, tmp_path, "hiddenlost", photos, slowMs=600, repick=paths + other)
    assert out["errors"] == []
    hidden = out["hidden"]
    assert hidden["after2s"] - hidden["atHide"] <= 1
    done = len(out["whileHidden"]["photos"])
    assert 1 <= done <= 3
    assert out["shown"]["decodes"] == hidden["after2s"]             # back on screen: checked, not decoded
    kept = f"The {_photos_word(done).replace('photo', 'prepared photo')} {'is' if done == 1 else 'are'} kept."
    assert out["prompt"] == {
        "eyebrow": "Preparing paused", "title": f"{done} of 7 prepared.",
        "sub": f"Android took back access to {7 - done} photos still to prepare. {kept} "
               "Pick the shoot's photos again to prepare them; those already prepared are skipped.",
        "summary": [], "cta": "Select photos", "hint": "Up to 100 at a time; add more after.",
        "links": ["New shoot"]}
    assert out["repicked"]["summary"] == [
        "You picked 8 photos: 7 are in this shoot, 1 isn't.",
        "Add the new photo to this shoot?Add it",
        f"{done} of 7 are already prepared; {7 - done} are ready to prepare."]
    assert out["repicked"]["added"]["summary"] == [
        "You picked 8 photos: 7 are in this shoot, 1 isn't.",
        "The new photo is added to this shoot.",
        f"{done} of 8 are already prepared; {8 - done} are ready to prepare."]
    assert out["repicked"]["added"]["cta"] == f"Continue preparing {8 - done} photos"
    features = [{k: p[k] for k in ("photo_id", "captured_at_ms", "time_source", "dhash", "hist")}
                for p in out["stored"]["photos"]]
    assert sorted(f["photo_id"] for f in features) == sorted([*NAMES, "OTHER.JPG"])
    assert [s["photos"] for s in out["grouped"]["sets"]] == [g["photo_ids"] for g in group_photos(features)["groups"]]
    assert out["grouped"]["title"].endswith(" in 8 photos.")
    debug = out["grouped"]["debug"]
    assert debug["Photos"] == "8 picked, 8 prepared, 0 to prepare, 0 left out"
    assert debug["Picks"] == "7 + 1"
    assert re.fullmatch(rf"after {done} prepared, off screen; on return, readable: 0 of {7 - done} picked \d+ s before",
                        debug["Access checks"])
    assert debug["Re-picks"] == "8 picked, 7 in this shoot (7 with a new date), 1 not, 1 added"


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
    assert out["picked"]["eyebrow"] is None                 # still the pick screen: nothing started
    assert out["stored"] == {"shoots": [], "photos": [], "originals": 0}
