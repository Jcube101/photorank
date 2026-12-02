"""
Phone-path parity (docs/V2-PLAN.md §12.5): does the phone find the same sets
as the CLI on a real shoot?

Runs every original through the real app in headless Chromium (Full shoot,
step B2a: the same decode, canvas, fingerprint and grouping code the phone
runs), picked as on the owner's phone: 100 at a time, each pick prepared
before "Add more photos" picks the next (--pick). It reads the features it stored, and compares them with the CLI's
(core/group.py on ingest()'s copies). Reports whether the boundaries are
identical, how far the two sets of distances differ, and the boundary
fingerprint the phone's Debug section should show.

Usage (repo root; needs node, frontend/node_modules and Chromium):
  PYTHONPATH=. ./venv/bin/python scripts/phone_parity.py --input input/wat_arun

No Gemini calls. Nothing is uploaded: the app runs against a local server.
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"
DRIVER = ROOT / "tests" / "e2e" / "full_shoot.mjs"


def boundary_text(grouping: dict, features: list[dict]) -> str:
    """
    What the phone's Debug "Boundary fingerprint" hashes (lib/shoot.js
    boundaryText): one line per set, its size and its first photo's capture
    time in ms, or that photo's name when it has none. Capture times, not
    names, so a shoot picked on Android (1000312108.jpg) and on the Pi
    (DSC00005.JPG) gives the same fingerprint.
    """
    times = {f["photo_id"]: f["captured_at_ms"] for f in features}
    lines = []
    for g in grouping["groups"]:
        first = g["photo_ids"][0]
        ms = times.get(first)
        lines.append(f"{len(g['photo_ids'])} {first if ms is None else ms}")
    return "\n".join(lines)


def boundary_fingerprint(grouping: dict, features: list[dict]) -> str:
    """The phone's Debug "Boundary fingerprint": SHA-256 of boundary_text(), first 8 hex."""
    return hashlib.sha256(boundary_text(grouping, features).encode()).hexdigest()[:8]


def cli_features(paths: list[Path]) -> list[dict]:
    from core.group import extract_features
    from core.ingest import cleanup, ingest

    photos, tmp = ingest([str(p) for p in paths])
    try:
        return extract_features(photos)
    finally:
        cleanup(tmp)


def phone_features(paths: list[Path], timeout_s: int, pick: int) -> tuple[list[dict], dict]:
    import uvicorn

    from api.main import _SpaStaticFiles
    from tests.test_results_photos_e2e import _free_port

    with tempfile.TemporaryDirectory() as dist:
        subprocess.run(["node", "node_modules/vite/bin/vite.js", "build", "--outDir", dist,
                        "--emptyOutDir", "--logLevel", "warn"],
                       cwd=FRONTEND, check=True, timeout=300, env=dict(os.environ))
        port = _free_port()
        server = uvicorn.Server(uvicorn.Config(_SpaStaticFiles(directory=dist, html=True),
                                               host="127.0.0.1", port=port, log_level="warning"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        while not server.started:
            time.sleep(0.05)
        try:
            parts = [[str(p) for p in paths[i:i + pick]] for i in range(0, len(paths), pick)]
            spec = {"url": f"http://127.0.0.1:{port}/", "scenario": "run",
                    "files": parts[0], "batches": parts[1:], "timeoutMs": timeout_s * 1000}
            proc = subprocess.run(["node", str(DRIVER)], input=json.dumps(spec), capture_output=True,
                                  text=True, timeout=timeout_s + 120, check=False)
        finally:
            server.should_exit = True
            thread.join(timeout=10)
    if proc.returncode != 0:
        raise SystemExit(f"the browser run failed:\n{proc.stderr[-2000:]}")
    out = json.loads(proc.stdout)
    if "skip" in out:
        raise SystemExit(f"Chromium unavailable: {out['skip']}")
    keys = ("photo_id", "captured_at_ms", "time_source", "dhash", "hist")
    return [{k: p[k] for k in keys} for p in out["stored"]["photos"]], out


def compare(cli: list[dict], phone: list[dict]) -> dict:
    from core.group import group_photos, hamming, hist_distance

    g_cli, g_phone = group_photos(cli), group_photos(phone)
    sets_cli = [g["photo_ids"] for g in g_cli["groups"]]
    sets_phone = [g["photo_ids"] for g in g_phone["groups"]]
    by_cli = {f["photo_id"]: f for f in cli}
    by_phone = {f["photo_id"]: f for f in phone}
    same_ids = sorted(by_cli) == sorted(by_phone)
    per_photo = []
    for pid in sorted(by_cli):
        a, b = by_cli[pid], by_phone.get(pid)
        if not b:
            continue
        per_photo.append({
            "photo_id": pid,
            "time_equal": (a["captured_at_ms"], a["time_source"]) == (b["captured_at_ms"], b["time_source"]),
            "dhash_bits": hamming(a["dhash"], b["dhash"]),
            "hist_dc": hist_distance(a["hist"], b["hist"]),
        })
    pairs = []
    for pc, pp in zip(g_cli["pairs"], g_phone["pairs"], strict=False):
        pairs.append({"a": pc["a"], "b": pc["b"], "dh": (pc["dh"], pp["dh"]), "dc": (pc["dc"], pp["dc"]),
                      "cli": pc["final_boundary"], "phone": pp["final_boundary"],
                      "order_same": (pc["a"], pc["b"]) == (pp["a"], pp["b"])})
    return {"same_ids": same_ids, "sets_cli": sets_cli, "sets_phone": sets_phone,
            "identical": sets_cli == sets_phone, "per_photo": per_photo, "pairs": pairs,
            "fingerprint_cli": boundary_fingerprint(g_cli, cli), "fingerprint_phone": boundary_fingerprint(g_phone, phone)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", type=Path, required=True)
    ap.add_argument("--limit", type=int, default=0, help="only the first N photos (0 = all)")
    ap.add_argument("--timeout", type=int, default=1800, help="seconds for the browser run")
    ap.add_argument("--pick", type=int, default=100,
                    help="photos a pick, as Android's picker allows (default 100); each pick is prepared before the next")
    ap.add_argument("--json", type=Path, help="also write the full comparison here")
    args = ap.parse_args()

    paths = sorted(p for p in args.input.iterdir() if p.suffix.lower() in (".jpg", ".jpeg"))
    if args.limit:
        paths = paths[: args.limit]
    print(f"{len(paths)} photos from {args.input}")
    t0 = time.monotonic()
    cli = cli_features(paths)
    print(f"CLI features: {time.monotonic() - t0:.0f} s")
    t0 = time.monotonic()
    phone, run = phone_features(paths, args.timeout, args.pick)
    debug = run["grouped"]["debug"]
    print(f"phone features (headless Chromium): {time.monotonic() - t0:.0f} s; picks: {debug.get('Picks')}; "
          f"prepare: {debug.get('Prepare time')}; decoders: {debug.get('Decoders')}")

    r = compare(cli, phone)
    times = sum(p["time_equal"] for p in r["per_photo"])
    bits = [p["dhash_bits"] for p in r["per_photo"]]
    dcs = [p["hist_dc"] for p in r["per_photo"]]
    print(f"same photos: {r['same_ids']}; capture times equal: {times} of {len(r['per_photo'])}")
    print(f"dhash, phone vs CLI, same photo: bits differ max {max(bits)}, mean {sum(bits) / len(bits):.2f}; "
          f"photos with any difference {sum(b > 0 for b in bits)}")
    print(f"histogram, phone vs CLI, same photo: dc max {max(dcs):.4f}, mean {sum(dcs) / len(dcs):.4f}")
    flipped = [p for p in r["pairs"] if p["cli"] != p["phone"]]
    print(f"sets: CLI {len(r['sets_cli'])}, phone {len(r['sets_phone'])}; identical: {r['identical']}; "
          f"pairs decided differently: {len(flipped)}")
    for p in flipped:
        print(f"  {p['a']} | {p['b']}: CLI {'boundary' if p['cli'] else 'same set'} (dh {p['dh'][0]}, dc "
              f"{p['dc'][0]:.4f}), phone {'boundary' if p['phone'] else 'same set'} (dh {p['dh'][1]}, dc {p['dc'][1]:.4f})")
    print(f"boundary fingerprint: CLI {r['fingerprint_cli']}, phone {r['fingerprint_phone']} "
          f"(the phone's Debug section shows {debug.get('Boundary fingerprint')})")
    if args.json:
        args.json.write_text(json.dumps(r, indent=1))
    return 0 if r["identical"] else 1


if __name__ == "__main__":
    sys.exit(main())
