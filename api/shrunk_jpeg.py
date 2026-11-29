"""
Is an upload a shrunk copy as Full shoot's phone sends it (V2-PLAN §10.1)?

The Pi keeps these files for up to 7 days, so it accepts only what the phone
makes: a canvas re-encode at a fixed 1.5 MP with no metadata. Anything else is
refused before it is stored. This is what lets CLAUDE.md privacy rule 6 say
that no EXIF value leaves the phone in Full shoot: a file that carries any
cannot get in.

The segment check is an allowlist, the same one `frontend/src/lib/stripJpeg.js`
keeps, plus the plain JFIF header a canvas writes:
  SOI; APP0 only as the 16-byte JFIF header with no thumbnail; APP14 only as
  the 12-byte Adobe header; exactly one SOFn; DHT, DAC, DQT, DRI, DNL; SOS
  and its entropy-coded data (RSTn inside it); EOI, as the last two bytes.
So EXIF and XMP (APP1), ICC (APP2), IPTC (APP13), comments, a JFIF thumbnail,
any marker we haven't heard of and anything after the image are all refused.
Then it must decode, at 1.5 MP within 2%.
"""

import io

from PIL import Image

TARGET_PIXELS   = 1_500_000
PIXEL_TOLERANCE = 0.02
MAX_FILE_BYTES  = 1_572_864          # 1.5 MiB; the phone's are about 230 KB
MIN_PIXELS      = round(TARGET_PIXELS * (1 - PIXEL_TOLERANCE))
MAX_PIXELS      = round(TARGET_PIXELS * (1 + PIXEL_TOLERANCE))

_SOF    = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
_TABLES = {0xC4, 0xCC, 0xDB, 0xDD, 0xDC}   # DHT, DAC, DQT, DRI, DNL
_SOS, _EOI, _APP0, _APP14 = 0xDA, 0xD9, 0xE0, 0xEE

# Keys Pillow sets when it finds metadata. The segment check already refuses
# every segment that carries them; this is a second line.
_METADATA_KEYS = ("exif", "icc_profile", "comment", "xmp", "photoshop", "mp", "mpinfo")


def problem(data: bytes) -> str | None:
    """
    Why `data` isn't a shrunk copy, in a few words that name no content, or
    None if it is one.
    """
    if len(data) > MAX_FILE_BYTES:
        return "over 1.5 MB"
    reason = _segment_problem(data)
    if reason:
        return reason
    try:
        with Image.open(io.BytesIO(data)) as im:
            if im.format != "JPEG":
                return "not a JPEG"
            w, h = im.size
            if not MIN_PIXELS <= w * h <= MAX_PIXELS:
                return "not 1.5 MP"
            im.load()
            if any(key in im.info for key in _METADATA_KEYS):
                return "carries metadata"
    except Exception:  # noqa: BLE001 - any decoder failure is just "doesn't decode"
        return "doesn't decode"
    return None


def _segment_problem(b: bytes) -> str | None:
    """Walk the JPEG's segments. None if every one is on the allowlist."""
    if len(b) < 4 or b[0] != 0xFF or b[1] != 0xD8:
        return "not a JPEG"
    frames = scans = 0
    i = 2
    while i + 1 < len(b):
        if b[i] != 0xFF:
            return "malformed"
        m = b[i + 1]
        if m == 0xFF:                       # fill byte
            i += 1
            continue
        if m == _EOI:
            if not scans:
                return "no image data"
            if i + 2 != len(b):
                return "data after the image"
            return None if frames == 1 else "more than one frame"
        if i + 4 > len(b):
            return "truncated"
        length = (b[i + 2] << 8) | b[i + 3]
        if length < 2 or i + 2 + length > len(b):
            return "truncated"
        seg = b[i : i + 2 + length]
        i += 2 + length

        if m in _SOF:
            frames += 1
        elif m in _TABLES:
            pass
        elif m == _APP0:
            # "JFIF\0", version, units, densities, and a 0 x 0 thumbnail
            if not (length == 16 and seg[4:9] == b"JFIF\x00" and seg[16] == 0 and seg[17] == 0):
                return "metadata segment (APP0)"
        elif m == _APP14:
            if not (length == 14 and seg[4:9] == b"Adobe"):
                return "metadata segment (APP14)"
        elif m == _SOS:
            if not frames:
                return "malformed"
            scans += 1
            # Entropy-coded data runs to the next marker: 0xFF followed by
            # anything but 0x00 (a stuffed byte) or RST0-7.
            while True:
                j = b.find(b"\xff", i)
                if j == -1 or j + 1 >= len(b):
                    return "truncated"
                n = b[j + 1]
                if n == 0x00 or 0xD0 <= n <= 0xD7:
                    i = j + 2
                    continue
                i = j
                break
        elif 0xE1 <= m <= 0xEF:
            return f"metadata segment (APP{m - 0xE0})"
        elif m == 0xFE:
            return "metadata segment (comment)"
        else:
            return f"segment 0x{m:02X} not allowed"
    return "truncated"
