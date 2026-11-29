"""
The phone's boundary detection (frontend/src/lib/group.js), run under Node.

It must reproduce tests/fixtures/grouping_golden.json exactly, as core/group.py
does (tests/test_group.py), and carry the same thresholds and version
(docs/V2-PLAN.md §7.6).
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from core.group import GROUPING_VERSION, THRESHOLDS, group_photos

ROOT = Path(__file__).resolve().parent.parent
GROUP_JS = ROOT / "frontend" / "src" / "lib" / "group.js"
FIXTURE = json.loads((ROOT / "tests" / "fixtures" / "grouping_golden.json").read_text())

NODE_SCRIPT = """
const g = await import(process.argv[1]);
const fs = await import("node:fs");
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const cases = input.cases.map((c) => g.groupPhotos(c.photos, c.thresholds));
const rounding = input.rounding.map(([x, n]) => g.pyRound(x, n));
console.log(JSON.stringify({
  version: g.GROUPING_VERSION, thresholds: g.THRESHOLDS, cases, rounding,
  extra: input.extra.map((photos) => g.groupPhotos(photos)),
}));
"""

# Exact binary ties at 3 and 4 places (Python rounds them to even), and
# values just either side of one.
ROUNDING = [(0.03125, 4), (0.09375, 4), (0.15625, 4), (0.0625, 3), (0.1875, 3),
            (0.4, 4), (0.020000000000000018, 4), (120.0, 3), (1.0005, 3), (2.5, 0), (3.5, 0)]


def _shuffled_shoot():
    """A realistic shoot with every kind of pair, fed out of order."""
    import random
    rng = random.Random(7)
    photos, ms, dhash = [], 1_759_480_000_000, 0
    for i in range(60):
        ms += rng.choice([400, 900, 3000, 20_000, 95_000, 240_000])
        dhash ^= rng.getrandbits(64) if rng.random() < 0.3 else (1 << rng.randrange(64))
        t = rng.randrange(0, 200)
        photos.append({"photo_id": f"IMG_{i:04d}.JPG", "captured_at_ms": ms,
                       "time_source": rng.choice(["exif_subsec", "exif"]),
                       "dhash": f"{dhash:016x}", "hist": bytes([200 - t, t] + [0] * 126).hex()})
    rng.shuffle(photos)
    return photos


@pytest.fixture(scope="module")
def js():
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    extra = [_shuffled_shoot()]
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", NODE_SCRIPT, GROUP_JS.as_uri()],
        input=json.dumps({"cases": FIXTURE["cases"], "rounding": ROUNDING, "extra": extra}),
        capture_output=True, text=True, check=True, timeout=60,
    )
    out = json.loads(proc.stdout)
    out["extra_input"] = extra
    return out


def test_same_version_and_thresholds_as_python_and_the_fixture(js):
    assert js["version"] == GROUPING_VERSION == FIXTURE["grouping_version"]
    assert js["thresholds"] == THRESHOLDS
    assert {k: v for k, v in js["thresholds"].items() if k in FIXTURE["thresholds"]} == FIXTURE["thresholds"]


@pytest.mark.parametrize("index", range(len(FIXTURE["cases"])), ids=[c["name"] for c in FIXTURE["cases"]])
def test_golden_case(js, index):
    got, expected = js["cases"][index], FIXTURE["cases"][index]["expected"]
    assert got["order"] == expected["order"]
    assert [g["photo_ids"] for g in got["groups"]] == [g["photo_ids"] for g in expected["groups"]]
    assert [g["group_id"] for g in got["groups"]] == [g["group_id"] for g in expected["groups"]]
    assert [g["boundary_before"] for g in got["groups"]] == [g["boundary_before"] for g in expected["groups"]]
    assert len(got["pairs"]) == len(expected["pairs"])
    for pair, want in zip(got["pairs"], expected["pairs"], strict=True):
        assert (pair["a"], pair["b"]) == (want["a"], want["b"])
        assert pair["dt"] == want["dt_s"]
        assert pair["dh"] == want["dh"]
        assert pair["dc"] == pytest.approx(want["dc"], abs=1e-9)
        for key in ("boundary", "reason", "rule", "final_boundary", "final_reason"):
            assert pair[key] == want[key], key


def test_rounding_matches_python(js):
    assert js["rounding"] == [round(x, n) for x, n in ROUNDING]


def test_a_shuffled_realistic_shoot_groups_the_same_as_python(js):
    py = group_photos(js["extra_input"][0])
    got = js["extra"][0]
    assert got["order"] == py["order"]
    assert [g["photo_ids"] for g in got["groups"]] == [g["photo_ids"] for g in py["groups"]]
    assert [g["boundary_before"] for g in got["groups"]] == [g["boundary_before"] for g in py["groups"]]
    assert [p["dc"] for p in got["pairs"]] == [p["dc"] for p in py["pairs"]]   # bit for bit
