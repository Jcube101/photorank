"""
The PWA's capture-time reader (frontend/src/lib/captureTime.js), run under Node.

It must return EXIF DateTimeOriginal from the first 128 KB of a JPEG and
nothing else: no other tag, never GPS. The same fixtures are checked against
the server's reader (core/group.py:read_capture_time), so both ends agree.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from core.group import read_capture_time
from tests.exif_jpeg import jpeg

READER = Path(__file__).resolve().parent.parent / "frontend" / "src" / "lib" / "captureTime.js"
TIME = "2026:05:13 11:03:27"

# name -> (jpeg bytes, what the phone should read)
CASES = {
    "android_ii": (jpeg(dto=TIME, byteorder="<"), TIME),
    "iphone_mm": (jpeg(dto=TIME, byteorder=">"), TIME),
    "xmp_before_exif": (jpeg(dto=TIME, xmp_first=True), TIME),
    "no_gps": (jpeg(dto=TIME, gps=False), TIME),
    # A GPS pointer far outside the file: following it would fail the read, so
    # getting the time back proves the reader never touches the GPS IFD.
    "gps_pointer_unreadable": (jpeg(dto=TIME, gps_pointer=0x7FFFFF00), TIME),
    "no_exif": (jpeg(exif=False), None),
    "exif_without_time": (jpeg(dto=None), None),
    "blank_time": (jpeg(dto="    :  :     :  :  "), None),
    "time_only_in_ifd0": (jpeg(dto=TIME, dto_in_ifd0=True), None),
    "exif_past_128kb": (jpeg(dto=TIME, pad_kb=130), None),
    "truncated": (jpeg(dto=TIME)[:60], None),
    "not_a_jpeg": (b"\x89PNG\r\n\x1a\n" + b"\0" * 64, None),
}

NODE_SCRIPT = """
const { readCaptureTime } = await import(process.argv[1]);
const fs = await import("node:fs");
const files = JSON.parse(fs.readFileSync(0, "utf8"));
const out = {};
for (const [name, path] of Object.entries(files)) {
  out[name] = await readCaptureTime(new Blob([fs.readFileSync(path)]));
}
console.log(JSON.stringify(out));
"""


@pytest.fixture(scope="module")
def phone_reads(tmp_path_factory):
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    tmp = tmp_path_factory.mktemp("exif")
    paths = {}
    for name, (data, _) in CASES.items():
        paths[name] = str(tmp / f"{name}.jpg")
        Path(paths[name]).write_bytes(data)
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", NODE_SCRIPT, READER.as_uri()],
        input=json.dumps(paths), capture_output=True, text=True, timeout=60, check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


@pytest.mark.parametrize("name", CASES)
def test_phone_reads_only_date_time_original(phone_reads, name):
    assert phone_reads[name] == CASES[name][1]


@pytest.mark.parametrize("byteorder", ["<", ">"])
def test_server_reads_the_same_time_from_the_exif_ifd(tmp_path, byteorder):
    path = tmp_path / "photo.jpg"
    path.write_bytes(jpeg(dto=TIME, byteorder=byteorder))
    ms, source = read_capture_time(path)
    assert source == "exif_subsec"
    assert ms == 1778670207000 + 420  # 2026-05-13 11:03:27.42, as if UTC


# --- Orientation (sent only for photos uploaded with their metadata stripped) ---

TAGS_SCRIPT = """
const { readPhotoTags } = await import(process.argv[1]);
const fs = await import("node:fs");
const files = JSON.parse(fs.readFileSync(0, "utf8"));
const out = {};
for (const [name, path] of Object.entries(files)) {
  out[name] = await readPhotoTags(new Blob([fs.readFileSync(path)]));
}
console.log(JSON.stringify(out));
"""

# name -> (jpeg bytes, {time, orientation} the phone should read)
TAG_CASES = {
    "android_ii": (jpeg(dto=TIME, orientation=6), {"time": TIME, "orientation": 6}),
    "iphone_mm": (jpeg(dto=TIME, orientation=8, byteorder=">"), {"time": TIME, "orientation": 8}),
    "upright": (jpeg(dto=TIME, orientation=1), {"time": TIME, "orientation": 1}),
    "no_orientation": (jpeg(dto=TIME), {"time": TIME, "orientation": None}),
    "orientation_without_time": (jpeg(dto=None, orientation=3), {"time": None, "orientation": 3}),
    "out_of_range": (jpeg(dto=TIME, orientation=9), {"time": TIME, "orientation": None}),
    "zero": (jpeg(dto=TIME, orientation=0), {"time": TIME, "orientation": None}),
    "gps_pointer_unreadable": (jpeg(dto=TIME, orientation=6, gps_pointer=0x7FFFFF00),
                               {"time": TIME, "orientation": 6}),
    "no_exif": (jpeg(exif=False), {"time": None, "orientation": None}),
    "not_a_jpeg": (b"\x89PNG\r\n\x1a\n" + b"\0" * 64, {"time": None, "orientation": None}),
}


@pytest.fixture(scope="module")
def phone_tags(tmp_path_factory):
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    tmp = tmp_path_factory.mktemp("tags")
    paths = {}
    for name, (data, _) in TAG_CASES.items():
        paths[name] = str(tmp / f"{name}.jpg")
        Path(paths[name]).write_bytes(data)
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", TAGS_SCRIPT, READER.as_uri()],
        input=json.dumps(paths), capture_output=True, text=True, timeout=60, check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


@pytest.mark.parametrize("name", TAG_CASES)
def test_phone_reads_only_orientation_and_time(phone_tags, name):
    # Exactly these two keys: the reader returns nothing else from EXIF.
    assert phone_tags[name] == TAG_CASES[name][1]


# --- Full shoot: sub-second time and frame size, kept on the phone ---------

SHOOT_SCRIPT = """
const t = await import(process.argv[1]);
const fs = await import("node:fs");
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const files = {};
for (const [name, path] of Object.entries(input.files)) {
  const tags = await t.readShootTags(new Blob([fs.readFileSync(path)]));
  files[name] = { tags, ms: t.captureMs(tags.time, tags.subsec) };
}
const times = input.times.map(([time, subsec]) => t.captureMs(time, subsec));
// Every read the reader makes of a file whose frame header lies past 128 KB.
const reads = [];
const data = new Blob([fs.readFileSync(input.files.exif_past_128kb)]);
const logged = { size: data.size, slice: (a, b) => { reads.push([a, b]); return data.slice(a, b); } };
const walked = await t.readShootTags(logged);
console.log(JSON.stringify({ files, times, reads, walked }));
"""

SHOOT_CASES = {
    "android_ii": jpeg(dto=TIME, orientation=6),
    "iphone_mm": jpeg(dto=TIME, orientation=8, byteorder=">", width=400, height=300),
    "no_orientation": jpeg(dto=TIME, width=1500, height=1000),
    "gps_pointer_unreadable": jpeg(dto=TIME, gps_pointer=0x7FFFFF00),
    "no_exif": jpeg(exif=False, width=640, height=480),
    "exif_past_128kb": jpeg(dto=TIME, pad_kb=140),
    "progressive": jpeg(dto=TIME, progressive=True, width=500, height=375),
    "not_a_jpeg": b"\x89PNG\r\n\x1a\n" + b"\0" * 64,
}
# (time, subsec) -> what core/group.py would make of it
TIMES = [(TIME, "42"), (TIME, "5"), (TIME, "345678"), (TIME, ""), (TIME, None), (TIME, "4a"),
         ("2026:02:30 10:00:00", None), ("0000:00:00 00:00:00", None), ("2024:02:29 23:59:59", "9"),
         ("2026:05:13 24:00:00", None), (None, "42")]


@pytest.fixture(scope="module")
def shoot_tags(tmp_path_factory):
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    tmp = tmp_path_factory.mktemp("shoot_tags")
    paths = {}
    for name, data in SHOOT_CASES.items():
        paths[name] = str(tmp / f"{name}.jpg")
        Path(paths[name]).write_bytes(data)
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", SHOOT_SCRIPT, READER.as_uri()],
        input=json.dumps({"files": paths, "times": TIMES}),
        capture_output=True, text=True, timeout=60, check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return paths, json.loads(proc.stdout)


def test_shoot_tags_are_exactly_four_values(shoot_tags):
    _, out = shoot_tags
    for name, got in out["files"].items():
        assert set(got["tags"]) == {"time", "subsec", "orientation", "frame"}, name


def test_shoot_tags_read_subsec_and_the_frame_size(shoot_tags):
    _, out = shoot_tags
    f = out["files"]
    assert f["android_ii"]["tags"] == {"time": TIME, "subsec": "42", "orientation": 6,
                                       "frame": {"width": 320, "height": 240}}
    assert f["iphone_mm"]["tags"]["frame"] == {"width": 400, "height": 300}
    assert f["iphone_mm"]["tags"]["orientation"] == 8
    assert f["no_orientation"]["tags"]["frame"] == {"width": 1500, "height": 1000}
    assert f["progressive"]["tags"]["frame"] == {"width": 500, "height": 375}
    assert f["no_exif"]["tags"] == {"time": None, "subsec": None, "orientation": None,
                                    "frame": {"width": 640, "height": 480}}
    # Past the first 128 KB no tag is read, but the frame size is still found.
    assert f["exif_past_128kb"]["tags"] == {"time": None, "subsec": None, "orientation": None,
                                            "frame": {"width": 320, "height": 240}}
    assert f["not_a_jpeg"]["tags"]["frame"] is None


def test_past_128_kb_only_segment_headers_are_read(shoot_tags):
    # The first 128 KB, then each later segment's marker and length (4 of the
    # 9 bytes asked for), up to the frame header: never a segment's contents.
    _, out = shoot_tags
    reads = out["reads"]
    assert reads[0] == [0, 131072]
    assert len(reads) > 1 and all(b - a == 9 for a, b in reads[1:])
    assert reads[1][0] >= 131072 - 1024 and reads[-1][0] > 140 * 1024
    assert out["walked"]["frame"] == {"width": 320, "height": 240}


def test_shoot_capture_times_match_the_cli(shoot_tags):
    paths, out = shoot_tags
    for name, path in paths.items():
        ms, source = read_capture_time(path)
        got = out["files"][name]["ms"]
        if name == "exif_past_128kb":   # the CLI reads the whole file; the phone only 128 KB
            assert got == {"captured_at_ms": None, "time_source": "none"}
            continue
        assert (got["captured_at_ms"], got["time_source"]) == (ms, source), name


def test_capture_ms_parses_as_the_cli_does(shoot_tags):
    _, out = shoot_tags
    from datetime import UTC, datetime
    for (time, subsec), got in zip(TIMES, out["times"], strict=True):
        try:
            base = int(datetime.strptime(time, "%Y:%m:%d %H:%M:%S").replace(tzinfo=UTC).timestamp()) * 1000
        except (TypeError, ValueError):
            assert got == {"captured_at_ms": None, "time_source": "none"}, time
            continue
        if subsec and subsec.isdigit():
            assert got == {"captured_at_ms": base + int(subsec.ljust(3, "0")[:3]), "time_source": "exif_subsec"}
        else:
            assert got == {"captured_at_ms": base, "time_source": "exif"}
