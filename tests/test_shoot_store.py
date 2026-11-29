"""
Full shoot's store on the Pi (api/shoot_store.py, V2-PLAN §9.4, CLAUDE.md
privacy rule 6): shrunk copies only, hashed names, 0700/0600, and gone before
they are 7 days old.
"""

import os
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from api import shoot_store as store

SHOOT = "9f2c41d07a3e4b8c9d10e2f3a4b5c6d7"
OTHER = "0123456789abcdef0123456789abcdef"
REPO = Path(__file__).resolve().parent.parent


def _photos(n=3, tag=b"x"):
    return [(f"DSC{i:05d}.JPG", tag * (100 + i)) for i in range(n)]


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("PHOTORANK_SHOOT_STORE", str(tmp_path / "shoots"))
    return tmp_path / "shoots"


def _backdate(shoot: Path, seconds: float) -> None:
    then = time.time() - seconds
    os.utime(shoot / ".created", (then, then))


# --- where, and under what names -------------------------------------------

def test_root_comes_from_systemd_state_directory(monkeypatch):
    monkeypatch.delenv("PHOTORANK_SHOOT_STORE")
    monkeypatch.setenv("STATE_DIRECTORY", "/var/lib/photorank")
    assert store.store_root() == Path("/var/lib/photorank/shoots")
    monkeypatch.delenv("STATE_DIRECTORY")
    assert store.store_root() == Path("/var/lib/photorank/shoots")


def test_photo_key_is_a_hash_of_both_ids():
    key = store.photo_key(SHOOT, "DSC00045.JPG")
    assert len(key) == 32 and all(c in "0123456789abcdef" for c in key)
    assert key == store.photo_key(SHOOT, "DSC00045.JPG")
    assert key != store.photo_key(OTHER, "DSC00045.JPG")
    assert key != store.photo_key(SHOOT, "DSC00046.JPG")


def test_stored_copies_are_byte_for_byte_with_hashed_names_and_private_modes(root):
    photos = _photos()
    paths = store.store_photos(SHOOT, photos, max_bytes=10**6)

    shoot = root / SHOOT
    assert _mode(root) == 0o700 and _mode(shoot) == 0o700
    assert sorted(p.name for p in shoot.iterdir()) == sorted(
        [".created"] + [f"{store.photo_key(SHOOT, pid)}.jpg" for pid, _ in photos])
    for path, (_, data) in zip(paths, photos, strict=True):
        assert path.read_bytes() == data and _mode(path) == 0o600
    assert _mode(shoot / ".created") == 0o600
    # No filename reaches the disk, anywhere in the store.
    names = " ".join(p.name for p in root.rglob("*"))
    assert "DSC" not in names and "JPG" not in names


def test_modes_hold_even_with_a_permissive_umask(root):
    old = os.umask(0)
    try:
        path = store.store_photos(SHOOT, _photos(1), max_bytes=10**6)[0]
    finally:
        os.umask(old)
    assert _mode(root) == 0o700 and _mode(root / SHOOT) == 0o700 and _mode(path) == 0o600


def test_sending_a_set_again_replaces_it_and_keeps_the_shoots_age(root):
    store.store_photos(SHOOT, _photos(), max_bytes=10**6)
    _backdate(root / SHOOT, 3600)
    created = (root / SHOOT / ".created").stat().st_mtime
    before = sorted(p.name for p in (root / SHOOT).iterdir())

    store.store_photos(SHOOT, _photos(tag=b"y"), max_bytes=10**6)
    assert sorted(p.name for p in (root / SHOOT).iterdir()) == before
    assert (root / SHOOT / ".created").stat().st_mtime == created
    assert (root / SHOOT / f"{store.photo_key(SHOOT, 'DSC00000.JPG')}.jpg").read_bytes() == b"y" * 100


def test_concurrent_sets_all_land(root):
    def send(i):
        store.store_photos(SHOOT, [(f"P{i}_{j}.JPG", b"z" * 50) for j in range(5)], max_bytes=10**6)
    threads = [threading.Thread(target=send, args=(i,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(list((root / SHOOT).glob("*.jpg"))) == 30
    assert not list((root / SHOOT).glob("*.part"))


def test_the_cap_refuses_a_write_and_stores_nothing(root):
    store.store_photos(SHOOT, _photos(), max_bytes=400)          # 303 bytes
    with pytest.raises(store.StoreFull):
        store.store_photos(OTHER, _photos(), max_bytes=400)
    assert not (root / OTHER).exists()
    # Replacing the same photos doesn't count them twice.
    store.store_photos(SHOOT, _photos(), max_bytes=400)


def test_nothing_is_added_to_a_shoot_that_is_due_to_go(root):
    store.store_photos(SHOOT, _photos(), max_bytes=10**6)
    _backdate(root / SHOOT, store.EXPIRE_AFTER_S + 1)
    store.store_photos(SHOOT, _photos(1, tag=b"n"), max_bytes=10**6)
    assert len(list((root / SHOOT).glob("*.jpg"))) == 1
    assert time.time() - (root / SHOOT / ".created").stat().st_mtime < 60


def test_bad_ids_are_refused():
    with pytest.raises(ValueError):
        store.store_photos("../etc", _photos(), max_bytes=10**6)
    with pytest.raises(ValueError):
        store.delete_shoot("ABC")


# --- deleting --------------------------------------------------------------

def test_delete_removes_the_whole_shoot(root):
    store.store_photos(SHOOT, _photos(), max_bytes=10**6)
    store.store_photos(OTHER, _photos(), max_bytes=10**6)
    assert store.delete_shoot(SHOOT) is True
    assert not (root / SHOOT).exists() and (root / OTHER).is_dir()
    assert store.delete_shoot(SHOOT) is False


def test_delete_never_creates_the_store(root):
    assert store.delete_shoot(SHOOT) is False
    assert not root.exists()


def test_the_store_fails_closed_without_its_parent(tmp_path, monkeypatch):
    monkeypatch.setenv("PHOTORANK_SHOOT_STORE", str(tmp_path / "missing" / "shoots"))
    with pytest.raises(store.StoreUnavailable):
        store.store_photos(SHOOT, _photos(), max_bytes=10**6)
    with pytest.raises(store.StoreUnavailable):
        store.sweep()
    assert not (tmp_path / "missing").exists()


def test_a_loose_root_is_tightened_to_0700(root):
    root.mkdir(mode=0o755)
    root.chmod(0o755)
    store.sweep()
    assert _mode(root) == 0o700


# --- the sweep -------------------------------------------------------------

def test_never_on_disk_at_7_days_even_if_one_hourly_sweep_is_missed():
    assert store.RETENTION_S == 7 * 24 * 3600
    assert store.EXPIRE_AFTER_S + 2 * 3600 <= store.RETENTION_S


def test_sweep_deletes_expired_shoots_and_keeps_the_rest(root):
    store.store_photos(SHOOT, _photos(), max_bytes=10**6)
    store.store_photos(OTHER, _photos(), max_bytes=10**6)
    _backdate(root / SHOOT, store.EXPIRE_AFTER_S + 1)
    _backdate(root / OTHER, store.EXPIRE_AFTER_S - 60)

    assert store.sweep() == {"deleted": 1, "kept": 1, "wiped": 0}
    assert not (root / SHOOT).exists() and (root / OTHER).is_dir()
    assert store.last_sweep_age() < 5 and _mode(root / ".last_sweep") == 0o600


def test_a_shoot_without_created_is_deleted(root):
    store.sweep()
    (root / SHOOT).mkdir()
    (root / SHOOT / "a.jpg").write_bytes(b"x")
    assert store.sweep()["deleted"] == 1 and not (root / SHOOT).exists()


def test_sweep_removes_half_written_files_over_an_hour_old(root):
    store.store_photos(SHOOT, _photos(1), max_bytes=10**6)
    old, new = root / SHOOT / ".a.jpg.1234.part", root / SHOOT / ".b.jpg.5678.part"
    old.write_bytes(b"x")
    new.write_bytes(b"x")
    then = time.time() - store.TMP_STALE_S - 60
    os.utime(old, (then, then))
    store.sweep()
    assert not old.exists() and new.exists()


def test_sweep_leaves_what_it_does_not_own(root):
    root.mkdir()
    (root / "notes.txt").write_text("x")
    (root / "not-a-shoot").mkdir()
    store.sweep()
    assert (root / "notes.txt").exists() and (root / "not-a-shoot").is_dir()


def test_another_layout_version_wipes_the_store(root):
    store.sweep()
    store.store_photos(SHOOT, _photos(), max_bytes=10**6)
    (root / ".store_version").write_text("0")
    assert store.sweep()["wiped"] == 1
    assert not (root / SHOOT).exists()
    assert (root / ".store_version").read_text() == store.STORE_VERSION
    store.store_photos(SHOOT, _photos(), max_bytes=10**6)
    assert store.sweep() == {"deleted": 0, "kept": 1, "wiped": 0}


def test_a_failed_sweep_leaves_last_sweep_alone(root, monkeypatch):
    store.sweep()
    stamp = (root / ".last_sweep").stat().st_mtime
    store.store_photos(SHOOT, _photos(), max_bytes=10**6)
    _backdate(root / SHOOT, store.EXPIRE_AFTER_S + 1)

    def broken(path, *a, **k):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(store.shutil, "rmtree", broken)
    with pytest.raises(PermissionError):
        store.sweep(now=time.time() + 10)
    assert (root / ".last_sweep").stat().st_mtime == stamp


def test_sweep_due_and_fresh(root):
    assert store.sweep_due() and not store.sweep_fresh()
    store.sweep()
    now = time.time()
    assert not store.sweep_due(now) and store.sweep_fresh(now)
    assert store.sweep_due(now + store.SWEEP_DUE_S + 1) and store.sweep_fresh(now + store.SWEEP_DUE_S + 1)
    assert not store.sweep_fresh(now + store.SWEEP_STALE_S + 1)


def test_status_reports_counts_only(root):
    store.store_photos(SHOOT, _photos(), max_bytes=10**6)
    store.sweep()
    st = store.status()
    assert st["shoots"] == 1 and st["photos"] == 3 and st["bytes"] == 303 and st["mode"] == "0o700"
    assert SHOOT not in str(st) and "DSC" not in str(st)


# --- the command the timer runs --------------------------------------------

def _run(*args, env_store):
    env = {"PATH": os.environ["PATH"], "PHOTORANK_SHOOT_STORE": str(env_store)}
    return subprocess.run([sys.executable, "-m", "api.shoot_store", *args], cwd=REPO, env=env,
                          capture_output=True, text=True, timeout=60, check=False)


def test_the_sweep_command_runs_without_the_app_or_secrets(root):
    store.store_photos(SHOOT, _photos(), max_bytes=10**6)
    _backdate(root / SHOOT, store.EXPIRE_AFTER_S + 1)
    out = _run("sweep", env_store=root)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "photorank sweep: deleted 1 shoot(s), kept 0"
    assert not (root / SHOOT).exists()

    heavy = "('fastapi', 'starlette', 'PIL', 'google.genai', 'cv2', 'numpy', 'dotenv')"
    probe = subprocess.run(
        [sys.executable, "-c", ("import sys, api.shoot_store; "
                                f"print(sorted(m for m in {heavy} if m in sys.modules))")],
        cwd=REPO, capture_output=True, text=True, timeout=60, check=False)
    assert probe.stdout.strip() == "[]"


def test_the_sweep_command_fails_loudly(tmp_path):
    out = _run("sweep", env_store=tmp_path / "missing" / "shoots")
    assert out.returncode == 1 and "FAILED: StoreUnavailable" in out.stderr
    assert _run("nonsense", env_store=tmp_path).returncode == 2
