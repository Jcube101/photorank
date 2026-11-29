"""
Full shoot's photo store on the Pi (docs/V2-PLAN.md §9.4, CLAUDE.md privacy
rule 6).

The only place PhotoRank keeps a photo after a request ends. It holds the
phone's shrunk 1.5 MP JPEGs, byte for byte, and nothing else: no scores,
notes, filenames or metadata. Quick pick (POST /rank) never uses it.

    <root>/                  0700; /var/lib/photorank/shoots under systemd
      .store_version         this layout's version; any other value wipes the store
      .last_sweep            its mtime is the last successful sweep
      .lock                  flock'd by every change, from the API and the sweep
      <shoot_id>/            0700; 32 hex characters, made by the phone
        .created             its mtime is the shoot's first upload: the shoot's age
        <key>.jpg            0600; key = sha256(shoot_id + "/" + photo_id)[:32]

A file is named by a hash of its IDs, so no filename is ever written to disk;
the API recomputes the key from the IDs in each request.

A shoot is deleted by DELETE /shoot/{id}, or by the sweep once it is
EXPIRE_AFTER_S old (6 days 22 hours). The sweep runs hourly from
photorank-sweep.timer (`python -m api.shoot_store sweep`), at API startup, and
before an upload when the last sweep is over an hour old. Expiring two hours
early means no copy is still on disk at 7 days, even if one hourly run is
missed.

Standard library only, so the sweep starts fast and needs no secrets.
"""

import fcntl
import hashlib
import os
import re
import secrets
import shutil
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

# Bump when the layout above changes. The first sweep after a deploy that
# finds another version deletes every stored shoot: the phone then gets a 404
# and sends its photos again (V2-PLAN §10.4), instead of the API misreading an
# old layout.
STORE_VERSION = "1"

RETENTION_S    = 7 * 24 * 3600            # the promise: never on disk at 7 days
EXPIRE_AFTER_S = RETENTION_S - 2 * 3600   # what the sweep deletes (6 d 22 h)
SWEEP_DUE_S    = 3600                     # an upload sweeps first after this
SWEEP_STALE_S  = 2 * 3600                 # GET /shoot/limits says sweep_ok: false after this
TMP_STALE_S    = 3600                     # a half-written file older than this is removed

SHOOT_ID = re.compile(r"[0-9a-f]{32}")
_TMP_SUFFIX = ".part"


class StoreUnavailable(RuntimeError):
    """The store's directory can't be opened (its parent is missing, or no access)."""


class StoreFull(RuntimeError):
    """Storing these photos would take the store over its cap."""


def store_root() -> Path:
    """
    PHOTORANK_SHOOT_STORE if set (tests, development); else `shoots` in
    systemd's StateDirectory ($STATE_DIRECTORY, which photorank.service and
    photorank-sweep.service both set to /var/lib/photorank); else
    /var/lib/photorank/shoots.
    """
    explicit = os.environ.get("PHOTORANK_SHOOT_STORE")
    if explicit:
        return Path(explicit)
    state = os.environ.get("STATE_DIRECTORY")
    base = Path(state.split(":")[0]) if state else Path("/var/lib/photorank")
    return base / "shoots"


def photo_key(shoot_id: str, photo_id: str) -> str:
    """The stored file's name, without .jpg: no filename ever reaches the disk."""
    return hashlib.sha256(f"{shoot_id}/{photo_id}".encode()).hexdigest()[:32]


def _open_root() -> Path:
    """
    The store's directory, created 0700 if missing. Its parent is never
    created here: under systemd, StateDirectory= makes it (0700, owned by the
    service user), and without it the store fails closed.
    """
    root = store_root()
    if not root.parent.is_dir():
        raise StoreUnavailable(f"{root.parent} does not exist")
    try:
        root.mkdir(mode=0o700, exist_ok=True)
        if root.stat().st_mode & 0o777 != 0o700:
            root.chmod(0o700)
        # An empty store is in this layout. A store holding shoots with no
        # marker is left for the sweep, which wipes it (_check_version).
        marker = root / ".store_version"
        if not marker.exists() and not _shoot_dirs(root):
            _write_file(marker, STORE_VERSION.encode())
    except OSError as exc:
        raise StoreUnavailable(f"can't open {root}: {exc.strerror}") from None
    return root


@contextmanager
def _locked(root: Path) -> Iterator[None]:
    """
    One change at a time, across threads and processes (the API and the
    sweep service). Each call opens the lock file itself, so flock excludes
    threads of one process too. Closing the descriptor releases it.
    """
    fd = os.open(root / ".lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _write_file(path: Path, data: bytes) -> None:
    """Write `data` to `path` (0600) through a temporary name, so a reader never sees half a file."""
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}{_TMP_SUFFIX}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _touch(path: Path, when: float | None = None) -> None:
    """Create `path` (0600) if needed and set its mtime to `when` (default now)."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT, 0o600)
    os.close(fd)
    os.utime(path, None if when is None else (when, when))


def _shoot_dirs(root: Path) -> list[Path]:
    return [e for e in root.iterdir()
            if SHOOT_ID.fullmatch(e.name) and e.is_dir() and not e.is_symlink()]


def _age(shoot: Path, now: float) -> float | None:
    """Seconds since the shoot's first upload, or None if it has no `.created`."""
    try:
        return now - (shoot / ".created").stat().st_mtime
    except FileNotFoundError:
        return None


def _store_bytes(root: Path) -> int:
    return sum(f.stat().st_size for shoot in _shoot_dirs(root) for f in shoot.iterdir()
               if f.is_file())


def store_photos(shoot_id: str, photos: list[tuple[str, bytes]], max_bytes: int,
                 now: float | None = None) -> list[Path]:
    """
    Store a set's photos under their keys, replacing any already stored with
    the same IDs (sending a set again is always safe). Creates the shoot, and
    its `.created`, at its first upload. A shoot already past EXPIRE_AFTER_S
    is deleted first and started again, so nothing is ever added to a shoot
    that is due to go.

    Returns each photo's stored path, in order.
    Raises StoreFull (nothing written) or StoreUnavailable.
    """
    if not SHOOT_ID.fullmatch(shoot_id):
        raise ValueError("bad shoot_id")
    now = time.time() if now is None else now
    root = _open_root()
    with _locked(root):
        shoot = root / shoot_id
        if shoot.is_dir():
            age = _age(shoot, now)
            if age is None or age >= EXPIRE_AFTER_S:
                shutil.rmtree(shoot)
        dests = [shoot / f"{photo_key(shoot_id, photo_id)}.jpg" for photo_id, _ in photos]

        replaced = sum(d.stat().st_size for d in dests if d.is_file())
        incoming = sum(len(data) for _, data in photos)
        if _store_bytes(root) - replaced + incoming > max_bytes:
            raise StoreFull(f"{incoming} bytes would take the store over {max_bytes}")

        if not shoot.is_dir():
            shoot.mkdir(mode=0o700)
            _touch(shoot / ".created", now)
        for dest, (_, data) in zip(dests, photos, strict=True):
            _write_file(dest, data)
        return dests


def delete_shoot(shoot_id: str) -> bool:
    """Delete a shoot's directory. True if there was one. Never creates the store."""
    if not SHOOT_ID.fullmatch(shoot_id):
        raise ValueError("bad shoot_id")
    root = store_root()
    if not root.is_dir():
        return False
    with _locked(root):
        shoot = root / shoot_id
        if not shoot.is_dir():
            return False
        shutil.rmtree(shoot)
        return True


def _check_version(root: Path) -> int:
    """Wipe every shoot if the store was written by another layout. Returns how many."""
    marker = root / ".store_version"
    try:
        found = marker.read_text().strip()
    except FileNotFoundError:
        found = None
    if found == STORE_VERSION:
        return 0
    shoots = _shoot_dirs(root)
    for shoot in shoots:
        shutil.rmtree(shoot)
    _write_file(marker, STORE_VERSION.encode())
    return len(shoots)


def sweep(now: float | None = None) -> dict:
    """
    Delete every shoot at least EXPIRE_AFTER_S old (or with no `.created`,
    which only a crash mid-create leaves), and half-written files over an hour
    old, then stamp `.last_sweep`. Raises on any failure, leaving
    `.last_sweep` as it was, so uploads fail closed (V2-PLAN §9.4).

    Returns counts only: {"deleted", "kept", "wiped"}.
    """
    now = time.time() if now is None else now
    root = _open_root()
    with _locked(root):
        wiped = _check_version(root)
        deleted = kept = 0
        for shoot in _shoot_dirs(root):
            age = _age(shoot, now)
            if age is None or age >= EXPIRE_AFTER_S:
                shutil.rmtree(shoot)
                deleted += 1
                continue
            kept += 1
            for f in shoot.iterdir():
                if f.name.endswith(_TMP_SUFFIX) and now - f.stat().st_mtime > TMP_STALE_S:
                    f.unlink(missing_ok=True)
        _touch(root / ".last_sweep", now)
    return {"deleted": deleted, "kept": kept, "wiped": wiped}


def last_sweep_age(now: float | None = None) -> float | None:
    """Seconds since the last successful sweep, or None if there has been none."""
    now = time.time() if now is None else now
    try:
        return now - (store_root() / ".last_sweep").stat().st_mtime
    except OSError:
        return None


def sweep_due(now: float | None = None) -> bool:
    age = last_sweep_age(now)
    return age is None or age > SWEEP_DUE_S


def sweep_fresh(now: float | None = None) -> bool:
    age = last_sweep_age(now)
    return age is not None and age <= SWEEP_STALE_S


def status(now: float | None = None) -> dict:
    """Counts only, for `python -m api.shoot_store status`: never an ID or a name."""
    now = time.time() if now is None else now
    root = store_root()
    if not root.is_dir():
        return {"root": str(root), "exists": False}
    shoots = _shoot_dirs(root)
    ages = [a for a in (_age(s, now) for s in shoots) if a is not None]
    sweep_age = last_sweep_age(now)
    return {
        "root":              str(root),
        "exists":            True,
        "mode":              oct(root.stat().st_mode & 0o777),
        "shoots":            len(shoots),
        "photos":            sum(1 for s in shoots for f in s.glob("*.jpg")),
        "bytes":             _store_bytes(root),
        "oldest_shoot_h":    round(max(ages) / 3600, 1) if ages else None,
        "last_sweep_min":    None if sweep_age is None else round(sweep_age / 60, 1),
    }


def main(argv: list[str]) -> int:
    if argv[1:] == ["sweep"]:
        try:
            counts = sweep()
        except Exception as exc:  # noqa: BLE001 - reported, and the unit fails
            print(f"photorank sweep FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        print(f"photorank sweep: deleted {counts['deleted']} shoot(s), kept {counts['kept']}"
              + (f", wiped {counts['wiped']} from an older layout" if counts["wiped"] else ""))
        return 0
    if argv[1:] == ["status"]:
        for key, value in status().items():
            print(f"{key}: {value}")
        return 0
    print("usage: python -m api.shoot_store {sweep|status}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
