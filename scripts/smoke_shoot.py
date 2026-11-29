"""
Smoke test for Full shoot step B1 (docs/V2-PLAN.md §11.2, gate item 3): run
it on the Pi, against the live API or a test instance, with real Gemini calls.

  1. GET /shoot/limits.
  2. Shrink the first N sets of a labelled shoot to a fixed 1.5 MP (as the
     phone will) and POST them, three at a time. Prints each set's top 3.
  3. Lists what the Pi stored: modes, sizes and names, and checks every file
     is 0600 in a 0700 directory, named by hash, the exact bytes sent, and a
     valid JPEG with no metadata.
  4. Sends set 1 again: the same files, and the shoot's age unchanged.
  5. DELETE: nothing left, and a late upload is refused (410).
  6. Back-dates a second shoot by 7 days and checks the sweep deletes it:
     run by this script (--sweep module) or by photorank-sweep.timer
     (--sweep timer, which waits up to 65 minutes for the next hourly run).

Usage (repo root):
  PYTHONPATH=. ./venv/bin/python scripts/smoke_shoot.py \\
      --input input/wat_arun --key eval/wat_arun/answer_key.json --sweep timer

Makes N + 2 Gemini calls. Leaves nothing behind: both shoots are deleted.
Photo names are printed here, on the terminal, never logged by the Pi.
"""

import argparse
import hashlib
import io
import json
import os
import secrets
import stat
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
from PIL import Image, ImageOps

from api import shoot_store, shrunk_jpeg

TARGET = shrunk_jpeg.TARGET_PIXELS


def shrink(path: Path) -> bytes:
    """A fixed 1.5 MP JPEG at quality 85 with no metadata, as the phone sends."""
    with Image.open(path) as im:
        # draft() lets the decoder skip straight to a size at least this big.
        s = (TARGET / (im.width * im.height)) ** 0.5
        im.draft("RGB", (round(im.width * s), round(im.height * s)))
        im = ImageOps.exif_transpose(im).convert("RGB")
        w, h = im.size
        k = (TARGET / (w * h)) ** 0.5                # <= 1: only ever scaled down
        im = im.resize((round(w * k), round(h * k)), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=85)
    data = buf.getvalue()
    reason = shrunk_jpeg.problem(data)
    if reason:
        raise SystemExit(f"{path.name}: the shrunk copy fails the Pi's check: {reason}")
    return data


def key_sets(input_dir: Path, key_path: Path, n: int) -> list[list[Path]]:
    key = json.loads(key_path.read_text())
    photos = sorted(p for p in input_dir.iterdir() if p.suffix.lower() in (".jpg", ".jpeg"))
    by_stem = {p.stem: i for i, p in enumerate(photos)}
    return [photos[by_stem[s["first"]] : by_stem[s["last"]] + 1] for s in key["sets"][:n]]


class Checks:
    def __init__(self):
        self.results: list[tuple[bool, str]] = []

    def __call__(self, ok, name, detail=""):
        self.results.append((bool(ok), name))
        print(f"  {'PASS' if ok else 'FAIL'}  {name}{'' if ok or not detail else '  -> ' + str(detail)}")
        return ok


def listing(store: Path, shoot_id: str) -> list[tuple[str, int, int, str]]:
    """[(name, mode, size, sha256)] for a shoot's directory, sorted by name."""
    d = store / shoot_id
    return sorted((p.name, stat.S_IMODE(p.stat().st_mode), p.stat().st_size,
                   hashlib.sha256(p.read_bytes()).hexdigest()) for p in d.iterdir())


def print_ls(store: Path, shoot_id: str) -> None:
    d = store / shoot_id
    for p in [store, d, *sorted(d.iterdir())]:
        st = p.stat()
        print(f"    {stat.filemode(st.st_mode)}  {st.st_size:>8}  "
              f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(st.st_mtime))}  {p}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", type=Path, required=True)
    ap.add_argument("--key", type=Path, required=True)
    ap.add_argument("--base", default="http://127.0.0.1:8007")
    ap.add_argument("--store", type=Path, default=Path("/var/lib/photorank/shoots"))
    ap.add_argument("--sets", type=int, default=3)
    ap.add_argument("--sweep", choices=("module", "timer", "skip"), default="module")
    args = ap.parse_args()
    check = Checks()
    http = httpx.Client(base_url=args.base, timeout=100)

    print("1. GET /shoot/limits")
    limits = http.get("/shoot/limits")
    print(f"    {limits.status_code} {limits.json()}")
    check(limits.status_code == 200 and limits.headers.get("cache-control") == "no-store",
          "limits answers, not cached")
    check(limits.json().get("sweep_ok") is True, "sweep_ok is true")

    sets = key_sets(args.input, args.key, args.sets)
    print(f"\n2. Shrinking {sum(map(len, sets))} photos in {len(sets)} sets to 1.5 MP")
    shrunk = [[(p.name, shrink(p)) for p in s] for s in sets]
    shoot_a = secrets.token_hex(16)

    def post(shoot_id, i, photos):
        t0 = time.monotonic()
        r = http.post(f"/shoot/{shoot_id}/sets/s{i:02d}",
                      files=[("files", (name, data, "image/jpeg")) for name, data in photos])
        return r, time.monotonic() - t0

    with ThreadPoolExecutor(max_workers=3) as pool:
        replies = list(pool.map(lambda a: post(shoot_a, *a), enumerate(shrunk, 1)))
    for i, (r, took) in enumerate(replies, 1):
        body = r.json()
        if r.status_code == 200:
            print(f"    s{i:02d}: {body['photo_count']} photos, top 3 {body['top3']}, "
                  f"gemini {body['gemini_latency_s']:.1f}s, request {took:.1f}s")
        else:
            print(f"    s{i:02d}: {r.status_code} {body}")
    check(all(r.status_code == 200 for r, _ in replies), "every set scored")

    print(f"\n3. What the Pi stored for shoot {shoot_a}")
    print_ls(args.store, shoot_a)
    stored = listing(args.store, shoot_a)
    sent = {shoot_store.photo_key(shoot_a, name) + ".jpg": data for s in shrunk for name, data in s}
    jpgs = [row for row in stored if row[0].endswith(".jpg")]
    check(stat.S_IMODE((args.store / shoot_a).stat().st_mode) == 0o700
          and stat.S_IMODE(args.store.stat().st_mode) == 0o700, "directories are 0700")
    check({row[0] for row in stored} == set(sent) | {".created"},
          "one file per photo, named by hash, plus .created")
    check(all(mode == 0o600 for _, mode, _, _ in stored), "every file is 0600")
    check(all(hashlib.sha256(sent[name]).hexdigest() == sha for name, _, _, sha in jpgs),
          "each file is the exact bytes sent")
    files_ok = []
    for name, *_ in jpgs:
        data = (args.store / shoot_a / name).read_bytes()
        with Image.open(io.BytesIO(data)) as im:
            files_ok.append(shrunk_jpeg.problem(data) is None and "exif" not in im.info
                            and "icc_profile" not in im.info)
    check(all(files_ok), "each is a valid 1.5 MP JPEG with no metadata")
    names = " ".join(p.name for p in args.store.rglob("*"))
    check(not any(Path(n).stem in names for s in shrunk for n, _ in s), "no filename anywhere in the store")

    print("\n4. Sending set 1 again")
    created = (args.store / shoot_a / ".created").stat().st_mtime
    r, took = post(shoot_a, 1, shrunk[0])
    print(f"    {r.status_code}, top 3 {r.json().get('top3')}, {took:.1f}s")
    check(r.status_code == 200 and listing(args.store, shoot_a) == stored,
          "a set sent twice leaves the same files")
    check((args.store / shoot_a / ".created").stat().st_mtime == created, "the shoot's age is unchanged")

    print("\n5. DELETE")
    r = http.delete(f"/shoot/{shoot_a}")
    print(f"    {r.status_code}; directory exists afterwards: {(args.store / shoot_a).exists()}")
    check(r.status_code == 204 and not (args.store / shoot_a).exists(), "DELETE leaves nothing")
    r, _ = post(shoot_a, 1, shrunk[0][:1])
    check(r.status_code == 410 and not (args.store / shoot_a).exists(),
          "a late upload to the deleted shoot is refused (410) and stores nothing")

    if args.sweep != "skip":
        print(f"\n6. Sweep ({args.sweep})")
        shoot_b = secrets.token_hex(16)
        smallest = min(shrunk, key=len)
        r, _ = post(shoot_b, 1, smallest)
        check(r.status_code == 200, "a second shoot stored")
        then = time.time() - shoot_store.RETENTION_S
        os.utime(args.store / shoot_b / ".created", (then, then))
        print(f"    back-dated {shoot_b}/.created to {time.strftime('%Y-%m-%d %H:%M', time.localtime(then))}")
        before = (args.store / ".last_sweep").stat().st_mtime
        if args.sweep == "module":
            out = subprocess.run([sys.executable, "-m", "api.shoot_store", "sweep"],
                                 env={**os.environ, "PHOTORANK_SHOOT_STORE": str(args.store)},
                                 capture_output=True, text=True, check=False)
            print(f"    {out.stdout.strip() or out.stderr.strip()}")
        else:
            print("    waiting for photorank-sweep.timer (it runs on the hour)...", flush=True)
            deadline = time.time() + 65 * 60
            while (args.store / ".last_sweep").stat().st_mtime == before and time.time() < deadline:
                time.sleep(20)
            log = subprocess.run(["journalctl", "-u", "photorank-sweep", "-n", "4", "--no-pager", "-o", "short"],
                                 capture_output=True, text=True, check=False)
            print("    " + "\n    ".join(log.stdout.strip().splitlines()))
        check((args.store / ".last_sweep").stat().st_mtime > before, "the sweep ran")
        gone = not (args.store / shoot_b).exists()
        check(gone, "the back-dated shoot was swept")
        if not gone:
            http.delete(f"/shoot/{shoot_b}")

    failed = [name for ok, name in check.results if not ok]
    print(f"\n{len(check.results) - len(failed)} of {len(check.results)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
