"""
Full shoot's state logic on the phone (frontend/src/lib/shoot.js), run under
Node: picks and de-duplication, upload names, re-pick matching, versions,
expiry, the storage need, sets and the boundary fingerprint.
"""

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest

SHOOT_JS = Path(__file__).resolve().parent.parent / "frontend" / "src" / "lib" / "shoot.js"

NODE_SCRIPT = """
const s = await import(process.argv[1]);
const f = (name, size, lastModified, type = "image/jpeg") => ({ name, size, lastModified, type });
const a = [f("DSC1.JPG", 100, 1), f("DSC2.JPG", 200, 2), f("IMG.HEIC", 300, 3, "image/heic")];
const first = s.addPicks([], a);
// A second pick: one repeat, one new photo with a name already used, one with no type.
const second = s.addPicks(first.files, [f("DSC2.JPG", 200, 2), f("DSC1.JPG", 999, 9), f("x.jpeg", 5, 5, "")]);
const shoot = s.newShoot(second.files, 1000, "ab".repeat(16));
shoot.files[0].status = "prepared";
// The re-pick gives DSC2 a new date, as Android's picker does: still the same photo.
const repick = s.matchRepick(shoot, [f("DSC1.JPG", 100, 1), f("DSC2.JPG", 200, 77), f("other.jpg", 1, 1), f("DSC2.JPG", 200, 2)]);
const resume = s.resumeState(shoot, (name) => repick.handles.has(name));
// A pick with every date new still de-duplicates against the earlier one.
const again = s.addPicks(first.files, [f("DSC1.JPG", 100, 50), f("DSC2.JPG", 200, 51)]);
const grouping = { groups: [
  { photo_ids: ["a", "b"], boundary_before: { reason: "start" } },
  { photo_ids: ["c"], boundary_before: { reason: "time_gap", dt_s: 142.3 } },
  { photo_ids: ["d", "e"], boundary_before: { reason: "time+visual", dt_s: 18.4 } },
] };
const timeOf = (id) => ({ a: 1000, c: 143300 })[id] ?? null; // d has no capture time
const old = { ...shoot, format_version: 0 };
const newer = { ...shoot, format_version: 2 };
const regrouped = { ...shoot, grouping_version: "1" };
console.log(JSON.stringify({
  first: { names: first.files.map((x) => [x.upload_name, x.status]), added: first.added, notJpeg: first.notJpeg },
  second: { names: second.files.map((x) => x.upload_name), added: second.added, duplicates: second.duplicates },
  id: s.newShootId(), shoot: { status: shoot.status, v: shoot.format_version, gv: shoot.grouping_version },
  counts: s.counts(shoot),
  repick: { names: [...repick.handles.keys()], picked: repick.picked, matched: repick.matched, pending: repick.pending,
            prepared: repick.prepared, other: repick.other, newDates: repick.newDates,
            others: repick.others.map((x) => x.name) },
  resume, again: { added: again.added, duplicates: again.duplicates },
  entryKeys: Object.keys(first.files[0]).sort(), stats: Object.keys(shoot.stats).sort(),
  versions: [s.versionProblem(shoot), s.versionProblem(old), s.versionProblem(newer), s.versionProblem(regrouped)],
  messages: [s.versionMessage("older"), s.versionMessage("newer")],
  expired: [s.isExpired(shoot, 1000 + 7 * 864e5 - 1, 7 * 864e5), s.isExpired(shoot, 1000 + 7 * 864e5, 7 * 864e5)],
  need: s.storageNeed(second.files, 1000, 20),
  sets: s.setsFromGrouping(grouping).map((x) => x.set_id),
  text: s.boundaryText(grouping, timeOf),
  fingerprint: await s.boundaryFingerprint(grouping, timeOf),
  labels: grouping.groups.map((g) => s.reasonLabel(g.boundary_before)),
  timing: s.timingStats([30, 10, 20, 100]),
  stages: s.stageCounts([{ failures: [{ stage: "Decode" }, { stage: "Decode" }, { stage: "Strip" }] }, { failures: [{ stage: "Decode" }] }]),
  plain: [s.plainError(new DOMException("gone", "NotReadableError")), s.plainError("truncated"), s.plainError(undefined)],
  // Pick 2 (12 s ago) still reads, pick 1 (3 min ago) doesn't; listed oldest first.
  access: s.accessRecord({ prepared: 0, cause: "read", focusLost: true, now: 200_000, probes: [
    { pick: 2, pickedAt: 188_000, readable: true }, { pick: 1, pickedAt: 20_000, readable: false },
    { pick: 1, pickedAt: 20_000, readable: false }, { pick: 2, pickedAt: 188_000, readable: true }] }),
  left: s.accessSummary(s.accessRecord({ prepared: 49, cause: "left", focusLost: true, now: 60_000,
    probes: [{ pick: 1, pickedAt: 15_000, readable: false }] })),
  none: s.accessSummary(s.accessRecord({ prepared: 3, cause: "read", focusLost: false, now: 0, probes: [] })),
  focus: s.accessSummary(s.accessRecord({ prepared: 0, cause: "read", focusLost: true, now: 300_000, probes: [
    { pick: 1, pickedAt: 0, readable: false }, { pick: 2, pickedAt: 290_000, readable: true }] })),
}));
"""


@pytest.fixture(scope="module")
def js():
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    proc = subprocess.run(["node", "--input-type=module", "-e", NODE_SCRIPT, SHOOT_JS.as_uri()],
                          capture_output=True, text=True, check=True, timeout=60)
    return json.loads(proc.stdout)


def test_picks_are_deduplicated_and_names_stay_put(js):
    assert js["first"] == {"names": [["DSC1.JPG", "pending"], ["DSC2.JPG", "pending"],
                                     ["IMG.HEIC", "not_jpeg"]], "added": 3, "notJpeg": 1}
    # The repeat is skipped; a different file with a used name gets "_1"; the
    # first pick's names never change.
    assert js["second"] == {"names": ["DSC1.JPG", "DSC2.JPG", "IMG.HEIC", "DSC1_1.JPG", "x.jpeg"],
                            "added": 2, "duplicates": 1}


def test_a_new_shoot(js):
    assert len(js["id"]) == 32 and all(c in "0123456789abcdef" for c in js["id"])
    assert js["shoot"] == {"status": "preparing", "v": 1, "gv": "2"}
    assert js["counts"] == {"total": 5, "jpegs": 4, "prepared": 1, "pending": 3, "leftOut": 1}


def test_a_repick_matches_by_name_and_size_whatever_the_date(js):
    # DSC1 is prepared, DSC2 still to prepare; DSC2 came back with a new date.
    # other.jpg isn't in the shoot: the screen offers to add it (the owner, 2026-12-03).
    assert js["repick"] == {"names": ["DSC1.JPG", "DSC2.JPG"], "picked": 4, "matched": 2, "pending": 1,
                            "prepared": 1, "other": 1, "newDates": 1, "others": ["other.jpg"]}
    # Still to prepare: DSC2 (picked again), DSC1_1 and x.jpeg (not).
    assert js["resume"] == {"jpegs": 4, "prepared": 1, "ready": 1, "missing": 2}
    assert js["again"] == {"added": 0, "duplicates": 2}


def test_what_a_shoot_stores(js):
    assert js["entryKeys"] == ["lastModified", "name", "size", "status", "type", "upload_name"]
    assert js["stats"] == ["access_lost", "checked", "decoders", "largest_original", "passed", "picks",
                           "prepare_ms", "repicks", "segments", "stops"]


def test_versions_and_expiry(js):
    assert js["versions"] == [None, "older", "newer", "older"]
    assert js["messages"] == ["This shoot was saved by an older version", "This shoot was saved by a newer version"]
    assert js["expired"] == [False, True]


def test_storage_need_counts_jpegs_and_room_for_20_originals(js):
    assert js["need"] == 4 * 1000 + 20 * 999


def test_sets_and_the_boundary_fingerprint(js):
    assert js["sets"] == ["s01", "s02", "s03"]
    # One line per set: its size, then its first photo's capture time (ms), or
    # its name without one. Never names alone (Android renames photos).
    assert js["text"] == "2 1000\n1 143300\n2 d"
    assert js["fingerprint"] == hashlib.sha256(b"2 1000\n1 143300\n2 d").hexdigest()[:8]
    assert js["labels"] == ["First set", "Time gap · 2 min 22 s", "Time + visual · 18 s"]


def test_debug_summaries(js):
    assert js["timing"] == {"count": 4, "mean": 40, "median": 25, "max": 100}
    assert js["stages"] == [["Decode", 2], ["Strip", 1]]
    assert js["plain"] == [{"name": "NotReadableError", "message": "gone"}, "truncated", None]


def test_what_debug_keeps_when_access_is_lost(js):
    # Counts and ages by pick, oldest first: no names, no file details.
    assert js["access"] == {"prepared": 0, "cause": "read", "focus_lost": True,
                            "picks": [{"age_s": 180, "readable": 0, "of": 2}, {"age_s": 12, "readable": 2, "of": 2}]}
    assert js["left"] == "after 49 prepared, off screen; on return, readable: 0 of 1 picked 45 s before"
    assert js["none"] == "after 3 prepared, on screen; readable: none to check"
    assert js["focus"] == "after 0 prepared, on screen (focus lost first); readable: 0 of 1 picked 5 min before, 1 of 1 picked 10 s before"
