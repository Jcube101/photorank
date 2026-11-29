"""
The Pi's check that an upload is a shrunk copy (api/shrunk_jpeg.py, V2-PLAN
§10.1). Full shoot keeps these files for up to 7 days, so anything that could
carry metadata must be refused: EXIF, XMP, ICC, comments, a JFIF thumbnail,
unknown segments and anything after the image.
"""

import io

import pytest
from PIL import Image

from api.shrunk_jpeg import MAX_FILE_BYTES, problem
from tests.exif_jpeg import jpeg as exif_jpeg


def shrunk(w=1500, h=1000, **save) -> bytes:
    """A JPEG as Pillow writes it: SOI, plain JFIF APP0, tables, frame, scan, EOI."""
    im = Image.linear_gradient("L").resize((w, h)).convert("RGB")
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=85, **save)
    return buf.getvalue()


def _insert_after_soi(data: bytes, segment: bytes) -> bytes:
    return data[:2] + segment + data[2:]


def _segment(marker: int, payload: bytes) -> bytes:
    return bytes([0xFF, marker]) + (len(payload) + 2).to_bytes(2, "big") + payload


def test_a_plain_shrunk_jpeg_passes():
    assert problem(shrunk()) is None


def test_progressive_and_optimised_pass():
    # Several scans, with Huffman tables between them.
    assert problem(shrunk(progressive=True, optimize=True)) is None


def test_the_standard_adobe_header_passes():
    adobe = _segment(0xEE, b"Adobe" + bytes([0, 100, 0, 0, 0, 0, 1]))
    assert problem(_insert_after_soi(shrunk(), adobe)) is None


@pytest.mark.parametrize("w,h,ok", [
    (1500, 1000, True),
    (1485, 990, True),      # 1,470,150 px: just inside -2%
    (1484, 990, False),     # 1,469,160 px
    (1514, 1010, True),     # 1,529,140 px: just inside +2%
    (1515, 1010, False),    # 1,530,150 px
])
def test_pixel_count_must_be_1_5_mp_within_2_percent(w, h, ok):
    assert (problem(shrunk(w, h)) is None) is ok


def test_a_full_size_photo_is_refused():
    assert problem(shrunk(3000, 2000)) == "not 1.5 MP"


def test_exif_is_refused():
    exif = Image.Exif()
    exif[0x010F] = "SONY"                          # Make
    assert problem(shrunk(exif=exif.tobytes())) == "metadata segment (APP1)"


def test_a_phone_original_with_gps_xmp_iptc_and_a_trailer_is_refused():
    reason = problem(exif_jpeg(width=1500, height=1000, dto="2026:05:13 11:03:27", all_metadata=True, blur=4))
    assert reason is not None and reason.startswith("metadata segment")


def test_an_icc_profile_is_refused():
    from PIL import ImageCms
    icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    assert problem(shrunk(icc_profile=icc)) == "metadata segment (APP2)"


def test_a_comment_is_refused():
    assert problem(shrunk(comment=b"Wat Arun")) == "metadata segment (comment)"


def test_a_jfif_thumbnail_is_refused():
    data = shrunk()
    assert data[2:4] == b"\xff\xe0"
    length = int.from_bytes(data[4:6], "big")
    thumb_app0 = _segment(0xE0, data[6:6 + 12] + bytes([1, 1]) + b"\x80\x80\x80")
    assert problem(data[:2] + thumb_app0 + data[4 + length:]) == "metadata segment (APP0)"


def test_jfxx_or_any_other_app0_is_refused():
    data = shrunk()
    length = int.from_bytes(data[4:6], "big")
    jfxx = _segment(0xE0, b"JFXX\x00\x10" + b"\x00" * 8)
    assert problem(data[:2] + jfxx + data[4 + length:]) == "metadata segment (APP0)"


def test_anything_after_the_image_is_refused():
    assert problem(shrunk() + b"MotionPhoto_Data") == "data after the image"
    assert problem(shrunk() + b"\xff\xd9") == "data after the image"


def test_an_unknown_segment_is_refused():
    assert problem(_insert_after_soi(shrunk(), _segment(0xF0, b"hello"))) == "segment 0xF0 not allowed"


@pytest.mark.parametrize("data,reason", [
    (b"", "not a JPEG"),
    (b"\x89PNG\r\n\x1a\n" + b"\x00" * 20, "not a JPEG"),
    (b"\xff\xd8\xff\xd9", "no image data"),
])
def test_not_a_jpeg(data, reason):
    assert problem(data) == reason


def test_a_truncated_file_is_refused():
    data = shrunk()
    assert problem(data[: len(data) // 2]) == "truncated"
    assert problem(data[:-2]) == "truncated"


def test_corrupt_image_data_does_not_decode():
    data = bytearray(shrunk())
    sos = data.index(b"\xff\xda")
    data[sos + 2 : sos + 4] = (2).to_bytes(2, "big")   # a scan header with no components
    assert problem(bytes(data)) is not None


def test_over_1_5_mb_is_refused_before_anything_else():
    assert problem(b"\xff\xd8" + b"\x00" * MAX_FILE_BYTES) == "over 1.5 MB"


def test_reasons_name_no_content():
    # The phone shows the reason in Details; the Pi logs the kinds. Neither
    # may echo anything from the file.
    reasons = {problem(shrunk(comment=b"secret")), problem(shrunk() + b"secret")}
    assert not any("secret" in r for r in reasons)
