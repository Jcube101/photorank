"""
The pick test page (frontend/picktest.html), in headless Chromium on an
emulated Android phone (tests/e2e/picktest.mjs).

The page asks the owner's phone how long Android lets PhotoRank read picked
photos (V2-PLAN §11.2, B2a). Headless Chromium has no Android picker, so these
check the page itself: it sends nothing; its Photo Picker input is the app's;
it runs the app's prepare, waits, or copies into OPFS and deletes the copies;
it times and counts a loss of access, compares a re-pick, and reports names
only as a pattern and the first three.

Needs node, the frontend dev dependencies and Chromium:
    cd frontend && npm install && npx playwright install chromium
"""

import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

from api.main import _SpaStaticFiles
from tests.exif_jpeg import jpeg as exif_jpeg
from tests.test_results_photos_e2e import _free_port

FRONTEND = Path(__file__).resolve().parent.parent / "frontend"
DRIVER = Path(__file__).resolve().parent / "e2e" / "picktest.mjs"
APP_ACCEPT = 'const JPEG_ACCEPT = "image/jpeg,.jpg,.jpeg";'
FAST = {"waitMs": 1500, "watchUntilMs": 800, "probeMs": 200}

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None or not (FRONTEND / "node_modules" / "playwright").is_dir(),
    reason="needs node and frontend dev dependencies (cd frontend && npm install)",
)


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


@pytest.fixture(scope="module")
def photos(tmp_path_factory):
    folder = tmp_path_factory.mktemp("photos")
    paths = []
    for i in range(4):
        path = folder / f"DSC0{i + 1:04d}.JPG"
        path.write_bytes(exif_jpeg(width=320 + 8 * i, height=240, seed=i, dto=f"2026:05:13 10:0{i}:00"))
        paths.append(str(path))
    return paths


def _drive(site, **spec):
    proc = subprocess.run(["node", str(DRIVER)], input=json.dumps({"url": site, "timing": FAST, **spec}),
                          capture_output=True, text=True, timeout=300, check=False)
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    if "skip" in out:
        pytest.skip(f"Chromium unavailable ({out['skip']}); run: npx playwright install chromium")
    assert out["errors"] == [], out["errors"]
    return out


def _only_the_page(out):
    """Every request is a GET for the page or its own assets: nothing is sent."""
    assert out["requests"], "the page made no requests at all?"
    for r in out["requests"]:
        assert r["method"] == "GET", r
        assert r["path"] == "/picktest.html" or r["path"].startswith("/assets/"), r


def test_a_pick_is_prepared_with_the_apps_code_and_nothing_is_sent(site, photos):
    out = _drive(site, steps=[{"pick": "photos", "mode": "prepare", "files": photos}])
    _only_the_page(out)
    assert "connect-src 'none'" in out["csp"]
    text = out["text"]
    assert re.match(r"PhotoRank pick test · \d{4}-\d\d-\d\d \d\d:\d\d UTC · Chrome \d+ · Android \d+ · browser tab", text)
    assert "Test 1 · Photo Picker · prepare at once" in text
    assert "picked 4 · 0 MB" in text
    # Names only as a pattern and the first three (to tell DSC… from Android's numbers).
    assert "names: DSC#####.JPG (4) · first: DSC00001.JPG, DSC00002.JPG, DSC00003.JPG" in text
    assert "DSC00004" not in text
    assert re.search(r"file dates: newest .+ before the pick, oldest .+; 4 within 10 min of it", text)
    assert "preparing 4" in text
    assert re.search(r"\+\d+\.\d s prepared 4 of 4 · \d+\.\d s a photo", text)
    assert "readable at the end: 4 of 4" in text
    assert "ended · left the screen 0 times" in text
    assert out["opfs"] == []


def test_the_photo_picker_input_is_the_apps_and_files_adds_one_other_type(site):
    out = _drive(site, steps=[])
    app_screen = (FRONTEND / "src" / "screens" / "ShootScreen.jsx").read_text()
    assert APP_ACCEPT in app_screen
    assert out["accepts"] == {
        "in-photos": "image/jpeg,.jpg,.jpeg",
        "in-files": "image/jpeg,.jpg,.jpeg,application/x-photorank-test",
        "in-any": None,
    }


def test_each_button_opens_its_own_chooser(site, photos):
    out = _drive(site, steps=[{"pick": p, "mode": "prepare", "files": photos[:2]} for p in ("photos", "files", "any")])
    assert out["opened"] == ["in-photos", "in-files", "in-any"]
    text = out["text"]
    for n, label in enumerate(("Photo Picker", "Files", "Files (any type)"), start=1):
        assert f"Test {n} · {label} · prepare at once" in text


def test_lost_access_is_timed_and_counted_and_a_repick_compared(site, photos):
    out = _drive(site, revokeAfterDecodes=2,
                 steps=[{"pick": "photos", "mode": "prepare", "files": photos}, {"repick": photos}])
    text = out["text"]
    assert re.search(r"\+\d+\.\d s photo 3 can't be read \(NotReadableError\) after 2 prepared · "
                     r"readable now: 0 of 4; 0 of 2 still to prepare", text), text
    assert "prepared 2 of 4 · 2 couldn't be read" in text
    assert "readable at the end: 0 of 4" in text
    # The re-pick: same names and sizes, new dates; it reads, the first pick doesn't.
    assert out["opened"] == ["in-photos", "in-photos"]
    assert "Re-pick after test 1 · Photo Picker" in text
    assert "picked 4 · 4 match test 1 by name and size, 4 of them with a new date · 0 not in test 1" in text
    assert "readable now: 4 of 4 just picked; 0 of 4 from test 1" in text


def test_waiting_reads_nothing_until_the_wait_ends(site, photos):
    out = _drive(site, steps=[{"pick": "files", "mode": "wait", "files": photos}])
    assert out["readsDuringWait"] == [0]
    text = out["text"]
    assert "Test 1 · Files · wait 2 s, then prepare" in text
    m = re.search(r"\+(\d+\.\d) s preparing 4", text)
    assert m and float(m.group(1)) >= 1.5, text
    assert "readable at the end: 4 of 4" in text


def test_copying_checks_each_copy_watches_the_originals_then_deletes_the_copies(site, photos):
    out = _drive(site, steps=[{"pick": "files", "mode": "copy", "files": photos}])
    _only_the_page(out)
    text = out["text"]
    assert "Test 1 · Files · copy into the phone's storage, then delete" in text
    assert "copying 4, 2 at a time" in text
    assert re.search(r"copied 4 of 4 · 0 MB in \d+\.\d s · \d+ MB/s · 4 of 4 intact", text), text
    assert "originals readable: 4 of 4" in text
    assert "originals readable at the end: 4 of 4" in text
    assert re.search(r"copies deleted · PhotoRank now uses \d+ MB on this phone", text)
    assert out["opfs"] == []


def test_a_copy_cut_off_by_lost_access_says_where_and_still_deletes(site, photos):
    out = _drive(site, revokeAfterStreams=2, steps=[{"pick": "photos", "mode": "copy", "files": photos}])
    text = out["text"]
    assert re.search(r"copy stopped at photo \d \(NotReadableError\) · readable now: 0 of 4", text), text
    assert re.search(r"copied 2 of 4 · ", text), text
    assert "originals readable at the end: 0 of 4" in text
    assert "copies deleted" in text
    assert out["opfs"] == []


def test_no_copy_without_room(site, photos):
    out = _drive(site, quota=1000, steps=[{"pick": "files", "mode": "copy", "files": photos}])
    assert re.search(r"not copied: needs 0 MB, 0 MB free for PhotoRank", out["text"])
    assert out["opfs"] == []


def test_copies_left_by_a_cut_off_test_are_deleted_when_the_page_opens(site):
    out = _drive(site, leftover=2, steps=[])
    assert sorted(out["leftoverBefore"]) == ["picktest", "picktest/1", "picktest/2"]
    assert "Deleted 2 copies left by an earlier test." in out["text"]
    assert out["opfs"] == []


def test_debug_links_to_the_pick_test(site):
    out = _drive(site, fromApp=True, steps=[])
    assert out["linkHref"] == "/picktest.html"
    assert out["text"].startswith("PhotoRank pick test")
    _only_the_page(out)
