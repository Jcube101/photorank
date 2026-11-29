"""
Full shoot's API, step B1 (api/shoot.py, V2-PLAN §10): POST a set, DELETE a
shoot, GET the limits. Scoring is stubbed (no network) except where noted.

What must hold: only shrunk copies are stored, under hashed names; a request
that fails validation stores nothing; sending a set again is safe; a deleted
shoot stays deleted; uploads fail closed when cleanup is failing; and no log
line carries a photo ID, a shoot ID or anything Gemini said.
"""

import io
import logging
import os
import stat
import time

import pytest
from fastapi.testclient import TestClient
from google.genai import errors as genai_errors
from PIL import Image

from api import main as api
from api import shoot as shoot_api
from api import shoot_store
from core import score_vision
from core.profiles import SHOOT_WEIGHTS

SHOOT = "9f2c41d07a3e4b8c9d10e2f3a4b5c6d7"
URL = f"/shoot/{SHOOT}/sets/s07"
NAMES = ["DSC00043.JPG", "DSC00044.JPG", "DSC00045.JPG"]


def shrunk(seed=0, w=1500, h=1000, **save) -> bytes:
    im = Image.linear_gradient("L").rotate(seed * 7).resize((w, h)).convert("RGB")
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=85, **save)
    return buf.getvalue()


def files(names=NAMES, **kw):
    return [("files", (name, shrunk(i, **kw), "image/jpeg")) for i, name in enumerate(names)]


@pytest.fixture
def store_dir():
    return shoot_store.store_root()


@pytest.fixture
def calls(monkeypatch):
    """Stubs scoring; records what it was given."""
    seen = []

    def fake_score_group(photos, force_spread=False, attempt_timeout_s=None, deadline=None):
        seen.append({"photos": photos, "force_spread": force_spread,
                     "attempt_timeout_s": attempt_timeout_s, "deadline": deadline})
        rows = [{
            "photo_id": p["photo_id"], "sharpness": 7.0, "exposure": 6.0, "blur_raw": 300.0,
            "tenengrad_raw": 1.0, "face_detected": True, "face_sharpness": 7.0,
            "face_exposure": 6.0, "face_blur_raw": 200.0, "subject_1_expression": 7,
            "subject_2_expression": None, "expression": 7.0, "camera_engagement": 8,
            "composition": 5 + i, "subject_focus": 7, "relative_rank": len(photos) - i,
            "notes": "a secret note about the subject",
        } for i, p in enumerate(photos)]
        return {"photos": rows, "gemini_latency_s": 1.2}

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(shoot_api, "score_group", fake_score_group)
    monkeypatch.setattr(shoot_api, "_deleted", {})
    monkeypatch.setattr(shoot_api, "_sweep_failed", False)
    return seen


@pytest.fixture
def client(calls):
    return TestClient(api.app)


def _stored(store_dir, shoot=SHOOT):
    d = store_dir / shoot
    return sorted(p.name for p in d.iterdir()) if d.is_dir() else []


def _logged(caplog):
    """The app's own log lines. (uvicorn's access log has the path, so a shoot ID
    and set ID, never a photo ID; the test client logs the URL the same way.)"""
    return " ".join(r.getMessage() for r in caplog.records if r.name.startswith("photorank"))


def _assert_private(text):
    assert SHOOT not in text
    assert not any(n in text or n.split(".")[0] in text for n in NAMES)
    assert "secret" not in text


# --- GET /shoot/limits -----------------------------------------------------

def test_limits(client):
    r = client.get("/shoot/limits")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert r.json() == {
        "status": "ok", "max_set_photos": 20, "max_final_photos": 60, "small_shoot_max": 40,
        "target_pixels": 1_500_000, "pixel_tolerance": 0.02, "max_file_bytes": 1_572_864,
        "retention_days": 7, "sweep_ok": False,            # nothing has swept yet
    }
    shoot_store.sweep()
    assert client.get("/shoot/limits").json()["sweep_ok"] is True


def test_limits_has_no_side_effects(client, store_dir):
    client.get("/shoot/limits")
    assert not store_dir.exists()


def test_the_app_sweeps_at_startup(calls, store_dir):
    with TestClient(api.app) as c:
        assert c.get("/shoot/limits").json()["sweep_ok"] is True
    assert (store_dir / ".last_sweep").exists()


def test_a_failing_store_never_stops_quick_pick_from_starting(calls, tmp_path, monkeypatch):
    monkeypatch.setenv("PHOTORANK_SHOOT_STORE", str(tmp_path / "missing" / "shoots"))
    with TestClient(api.app) as c:
        assert c.get("/health").json()["status"] == "ok"
        assert c.get("/shoot/limits").json()["sweep_ok"] is False
        r = c.post(URL, files=files())
        assert r.status_code == 503 and r.json()["detail"]["code"] == "sweep_failed"


# --- POST /shoot/{id}/sets/{set} -------------------------------------------

def test_a_set_is_stored_and_scored_in_place(client, calls, store_dir):
    sent = files()
    t0 = time.monotonic()
    r = client.post(URL, files=sent)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    body = r.json()
    assert list(body) == ["shoot_id", "set_id", "status", "photo_count", "face_detected_count",
                          "winner_photo_id", "top3", "weights", "gemini_latency_s", "ranked"]
    assert body["shoot_id"] == SHOOT and body["set_id"] == "s07" and body["status"] == "scored"
    assert body["photo_count"] == 3 and body["weights"] == SHOOT_WEIGHTS
    assert body["top3"] == ["DSC00045.JPG", "DSC00044.JPG", "DSC00043.JPG"]
    assert body["winner_photo_id"] == "DSC00045.JPG"
    assert [p["final_rank"] for p in body["ranked"]] == [1, 2, 3]
    assert "score_breakdown" in body["ranked"][0] and "path" not in body["ranked"][0]

    # Stored byte for byte under hashed names, and scored from there.
    keys = {n: shoot_store.photo_key(SHOOT, n) for n in NAMES}
    assert _stored(store_dir) == sorted([".created"] + [f"{k}.jpg" for k in keys.values()])
    for name, (_, (_, data, _)) in zip(NAMES, sent, strict=True):
        path = store_dir / SHOOT / f"{keys[name]}.jpg"
        assert path.read_bytes() == data and stat.S_IMODE(path.stat().st_mode) == 0o600
    call = calls[0]
    assert [p["path"] for p in call["photos"]] == [str(store_dir / SHOOT / f"{keys[n]}.jpg") for n in NAMES]
    assert call["force_spread"] is False and call["attempt_timeout_s"] == 45
    assert t0 + 84 < call["deadline"] < time.monotonic() + 85


def test_sending_a_set_again_leaves_the_same_files(client, store_dir):
    assert client.post(URL, files=files()).status_code == 200
    first = {n: (store_dir / SHOOT / n).read_bytes() for n in _stored(store_dir)}
    created = (store_dir / SHOOT / ".created").stat().st_mtime
    assert client.post(URL, files=files()).status_code == 200
    assert {n: (store_dir / SHOOT / n).read_bytes() for n in _stored(store_dir)} == first
    assert (store_dir / SHOOT / ".created").stat().st_mtime == created


def test_a_one_photo_set(client):
    r = client.post(URL, files=files(["DSC00001.JPG"]))
    assert r.status_code == 200 and r.json()["top3"] == ["DSC00001.JPG"]


@pytest.mark.parametrize("url", [
    f"/shoot/{SHOOT.upper()}/sets/s07",
    f"/shoot/{SHOOT[:-1]}/sets/s07",
    f"/shoot/{SHOOT}/sets/07",
    f"/shoot/{SHOOT}/sets/s7",
    f"/shoot/{SHOOT}/sets/s1234",
])
def test_malformed_ids(client, url, store_dir):
    r = client.post(url, files=files())
    assert r.status_code == 422 and r.json()["detail"]["code"] == "bad_request"
    assert not (store_dir / SHOOT).exists()


@pytest.mark.parametrize("make,message", [
    (lambda: {"files": files([f"P{i}.JPG" for i in range(21)])}, "At most 20"),
    (lambda: {"files": files(["A.JPG", "A.JPG"])}, "sent twice"),
    (lambda: {"files": files(["a/b.JPG"])}, "upload name"),
    (lambda: {"files": files(["x" * 252 + ".JPG"])}, "upload name"),
    (lambda: {"files": files(), "data": {"capture_times": "{}"}}, "Send only the photos"),
    (lambda: {"files": [("photos", ("A.JPG", shrunk(), "image/jpeg"))]}, "Send only the photos"),
])
def test_bad_requests_store_nothing(client, store_dir, make, message):
    r = client.post(URL, **make())
    assert r.status_code == 422, r.text
    assert r.json()["detail"]["code"] == "bad_request" and message in r.json()["detail"]["message"]
    assert not (store_dir / SHOOT).exists()


def test_no_files(client):
    r = client.post(URL, data={}, headers={"content-type": "multipart/form-data; boundary=x"},
                    content=b"--x--\r\n")
    assert r.status_code == 422 and "No photos" in r.json()["detail"]["message"]


def test_not_multipart(client):
    r = client.post(URL, json={"files": []})
    assert r.status_code == 422 and "multipart" in r.json()["detail"]["message"]


def test_a_photo_that_isnt_a_shrunk_copy_fails_the_whole_request(client, store_dir, caplog):
    exif = Image.Exif()
    exif[0x010F] = "SONY"
    sent = files() + [("files", ("DSC00046.JPG", shrunk(exif=exif.tobytes()), "image/jpeg")),
                      ("files", ("DSC00047.JPG", shrunk(w=3000, h=2000), "image/jpeg"))]
    with caplog.at_level(logging.INFO):
        r = client.post(URL, files=sent)
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert detail["code"] == "not_shrunk" and detail["photo_ids"] == ["DSC00046.JPG", "DSC00047.JPG"]
    assert "metadata segment (APP1) (1)" in detail["message"] and "not 1.5 MP (1)" in detail["message"]
    assert not (store_dir / SHOOT).exists()
    assert "422 not_shrunk" in _logged(caplog)
    assert "DSC00046" not in _logged(caplog) and "DSC00047" not in _logged(caplog)


def test_too_large_by_content_length(client, store_dir, monkeypatch):
    monkeypatch.setattr(shoot_api, "MAX_REQUEST_BYTES", 10_000)
    r = client.post(URL, files=files())
    assert r.status_code == 413 and r.json()["detail"]["code"] == "too_large"
    assert not (store_dir / SHOOT).exists()


def test_too_large_while_streaming_without_content_length(client, store_dir, monkeypatch):
    monkeypatch.setattr(shoot_api, "MAX_REQUEST_BYTES", 10_000)
    body = (b"--b\r\nContent-Disposition: form-data; name=\"files\"; filename=\"A.JPG\"\r\n"
            b"Content-Type: image/jpeg\r\n\r\n" + shrunk() + b"\r\n--b--\r\n")
    chunks = (body[i:i + 4096] for i in range(0, len(body), 4096))   # sent chunked: no length
    r = client.post(URL, content=chunks, headers={"content-type": "multipart/form-data; boundary=b"})
    assert r.status_code == 413
    assert not (store_dir / SHOOT).exists()


def test_no_gemini_key_stores_nothing(client, store_dir, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY")
    r = client.post(URL, files=files())
    assert r.status_code == 500 and r.json()["detail"]["code"] == "config"
    assert not (store_dir / SHOOT).exists()


@pytest.mark.parametrize("exc,status,code", [
    (RuntimeError("Gemini scoring failed: Last response: DSC00045.JPG a secret note"), 502, "gemini_failed"),
    (score_vision.GeminiTimeout("Gemini attempt timed out after 45 s"), 504, "deadline"),
    (genai_errors.ServerError(503, {"error": {"code": 503, "status": "UNAVAILABLE"}}), 502, "gemini_failed"),
    (ValueError("cannot read /x/DSC00045.JPG"), 500, "internal"),
])
def test_a_scoring_failure_keeps_the_stored_photos(client, store_dir, monkeypatch, caplog, exc, status, code):
    def fail(*a, **k):
        raise exc
    monkeypatch.setattr(shoot_api, "score_group", fail)
    with caplog.at_level(logging.INFO):
        r = client.post(URL, files=files())
    assert r.status_code == status and r.json()["detail"]["code"] == code
    _assert_private(r.text + _logged(caplog))
    assert len([n for n in _stored(store_dir) if n.endswith(".jpg")]) == 3   # the retry replaces them


def test_store_full(client, store_dir, monkeypatch):
    monkeypatch.setattr(shoot_api, "SHOOT_STORE_MAX_BYTES", 1000)
    r = client.post(URL, files=files())
    assert r.status_code == 507 and r.json()["detail"]["code"] == "store_full"
    assert not (store_dir / SHOOT).exists()


def test_uploads_fail_closed_when_the_sweep_fails(client, store_dir, monkeypatch, caplog):
    def broken():
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(shoot_store, "sweep", broken)
    with caplog.at_level(logging.INFO):
        r = client.post(URL, files=files())
    assert r.status_code == 503 and r.json()["detail"]["code"] == "sweep_failed"
    assert not (store_dir / SHOOT).exists()
    assert client.get("/shoot/limits").json()["sweep_ok"] is False
    assert "shoot sweep (request) FAILED: PermissionError" in _logged(caplog)


def test_an_upload_sweeps_first_when_the_last_sweep_is_over_an_hour_old(client, store_dir):
    old = "0123456789abcdef0123456789abcdef"
    shoot_store.store_photos(old, [("A.JPG", b"x")], max_bytes=10**6)
    shoot_store.sweep()
    then = time.time() - shoot_store.EXPIRE_AFTER_S - 1
    os.utime(store_dir / old / ".created", (then, then))
    stale = time.time() - shoot_store.SWEEP_DUE_S - 60
    os.utime(store_dir / ".last_sweep", (stale, stale))

    assert client.post(URL, files=files()).status_code == 200
    assert not (store_dir / old).exists()
    assert shoot_store.last_sweep_age() < 60


def test_scoring_reads_the_stored_files_with_the_real_scorer(client, calls, store_dir, monkeypatch):
    """Only Gemini is stubbed: the face and sharpness scorer reads the stored copies."""
    seen = {}

    def fake_batch(client_, config, image_paths, photo_ids, retries=2, strict_ids=False, **timing):
        seen.update(timing, paths=[str(p) for p in image_paths])
        return [{"photo_id": pid, "subject_1_expression": 7, "subject_2_expression": None,
                 "expression": 7.0, "camera_engagement": 8, "composition": 6, "subject_focus": 7,
                 "relative_rank": i + 1, "notes": "ok"} for i, pid in enumerate(photo_ids)]

    from core.shoot import score_group
    monkeypatch.setattr(shoot_api, "score_group", score_group)
    monkeypatch.setattr(score_vision, "_score_batch", fake_batch)
    monkeypatch.setattr(score_vision.genai, "Client", lambda api_key: object())
    r = client.post(URL, files=files())
    assert r.status_code == 200, r.text
    assert seen["attempt_timeout_s"] == 45 and seen["deadline"] > time.monotonic()
    assert all(p.startswith(str(store_dir / SHOOT)) for p in seen["paths"])
    assert r.json()["ranked"][0]["sharpness"] > 0


# --- DELETE /shoot/{id} ----------------------------------------------------

def test_delete_removes_everything_and_the_shoot_stays_deleted(client, store_dir, caplog):
    assert client.post(URL, files=files()).status_code == 200
    with caplog.at_level(logging.INFO):
        r = client.delete(f"/shoot/{SHOOT}")
    assert r.status_code == 204 and r.headers["cache-control"] == "no-store"
    assert not (store_dir / SHOOT).exists()
    assert "shoot delete: 204 (deleted)" in _logged(caplog)

    r = client.post(URL, files=files())                  # a stale request, after New shoot
    assert r.status_code == 410 and r.json()["detail"]["code"] == "deleted"
    assert not (store_dir / SHOOT).exists()
    assert client.delete(f"/shoot/{SHOOT}").status_code == 204


def test_delete_with_nothing_stored(client):
    assert client.delete(f"/shoot/{SHOOT}").status_code == 204


def test_delete_rejects_a_malformed_id(client):
    assert client.delete("/shoot/not-a-shoot").status_code == 422


def test_a_delete_during_scoring_wins(client, store_dir, monkeypatch, calls):
    def score_then_deleted(photos, **kw):
        client.delete(f"/shoot/{SHOOT}")
        raise FileNotFoundError(2, "No such file")
    monkeypatch.setattr(shoot_api, "score_group", score_then_deleted)
    r = client.post(URL, files=files())
    assert r.status_code == 410 and not (store_dir / SHOOT).exists()


def test_the_hold_on_a_deleted_shoot_lasts_an_hour(client, monkeypatch):
    client.delete(f"/shoot/{SHOOT}")
    shoot_api._deleted[SHOOT] -= shoot_api.DELETED_HOLD_S + 1
    assert client.post(URL, files=files()).status_code == 200


# --- logs ------------------------------------------------------------------

def test_logs_carry_counts_and_timings_only(client, caplog):
    with caplog.at_level(logging.INFO):
        assert client.post(URL, files=files()).status_code == 200
        client.delete(f"/shoot/{SHOOT}")
    text = _logged(caplog)
    assert "shoot set: 200 scored, 3 photo(s)" in text
    _assert_private(text)
