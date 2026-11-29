"""
Full shoot's API (docs/V2-PLAN.md §10), mounted at /shoot.

  POST   /shoot/{shoot_id}/sets/{set_id}   store one set's shrunk copies and score it (§10.2)
  DELETE /shoot/{shoot_id}                 delete the shoot's copies (§10.5)
  GET    /shoot/limits                     the phone's limits and sign-in probe (§10.6)

Step B3 adds POST /shoot/{id}/photos and /shoot/{id}/final.

The rules (§10.1):
- Every upload must be a shrunk copy (api/shrunk_jpeg.py), or the request is a
  422 and nothing from it is stored.
- Copies are stored (api/shoot_store.py) and scored where they are, with no
  ingest() copy. Quick pick (/rank) is unchanged and stores nothing.
- A request has an 85 s budget (Cloudflare gives up at 100 s); each Gemini
  attempt times out at 45 s, and a retry runs only if a full attempt fits.
- Errors are {"detail": {"code", "message"}}, plus "photo_ids" where the phone
  needs a list to act on.
- Logs carry the route, status, code, counts and timings only: never a photo
  ID, set membership, a Gemini reply or a note (privacy rule 2).
- Every response is sent with Cache-Control: no-store.
"""

import contextlib
import logging
import os
import re
import threading
import time
import traceback
from collections import Counter
from collections.abc import AsyncIterator

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response
from google.genai import errors as genai_errors
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from api import shoot_store, shrunk_jpeg
from core.profiles import SHOOT_WEIGHTS
from core.score_vision import GeminiTimeout
from core.shoot import group_result, rank_group, score_group

MAX_SET_PHOTOS        = 20
MAX_FINAL_PHOTOS      = 60            # B3
SMALL_SHOOT_MAX       = 40            # B3: a shoot this small skips the set round
MAX_REQUEST_BYTES     = 32 * 1024 * 1024
REQUEST_BUDGET_S      = 85
SET_ATTEMPT_TIMEOUT_S = 45
DELETED_HOLD_S        = 3600          # a deleted shoot refuses writes this long
SHOOT_STORE_MAX_BYTES = 2 * 1024 ** 3
RETENTION_DAYS        = shoot_store.RETENTION_S // 86400

_SET_ID   = re.compile(r"s[0-9]{2,3}")
_NO_STORE = {"Cache-Control": "no-store"}

logger = logging.getLogger("photorank.shoot")
router = APIRouter(prefix="/shoot")

# shoot_id -> time.monotonic() of its DELETE. In memory: one uvicorn worker.
_deleted: dict[str, float] = {}
# Held while checking _deleted and writing, and while deleting, so a write
# can never land in a shoot that is being deleted.
_write_lock = threading.Lock()
# Set when a sweep from this process fails; GET /shoot/limits reports it.
_sweep_failed = False


def _fail(route: str, status: int, code: str, message: str,
          photo_ids: list[str] | None = None, log: str = "") -> HTTPException:
    logger.warning("shoot %s: %d %s%s", route, status, code, f" ({log})" if log else "")
    detail: dict = {"code": code, "message": message}
    if photo_ids is not None:
        detail["photo_ids"] = photo_ids
    return HTTPException(status, detail=detail, headers=_NO_STORE)


def _where(exc: BaseException) -> str:
    """An exception's type and innermost line, for the log: never its message."""
    frames = traceback.extract_tb(exc.__traceback__)
    at = f" at {os.path.basename(frames[-1].filename)}:{frames[-1].lineno}" if frames else ""
    return f"{type(exc).__name__}{at}"


def _recently_deleted(shoot_id: str) -> bool:
    now = time.monotonic()
    for sid, at in list(_deleted.items()):
        if now - at > DELETED_HOLD_S:
            _deleted.pop(sid, None)
    return shoot_id in _deleted


def _check_shoot_id(shoot_id: str, route: str) -> None:
    if not shoot_store.SHOOT_ID.fullmatch(shoot_id):
        raise _fail(route, 422, "bad_request", "shoot_id must be 32 lowercase hex characters.")


def _valid_photo_id(photo_id: str) -> bool:
    try:
        size = len(photo_id.encode())
    except UnicodeEncodeError:
        return False
    return 0 < size <= 255 and "/" not in photo_id and "\x00" not in photo_id


# ---------------------------------------------------------------------------
# The sweep (V2-PLAN §9.4): hourly from photorank-sweep.timer, at startup,
# and before an upload when the last one is over an hour old.
# ---------------------------------------------------------------------------

def _run_sweep(when: str) -> None:
    global _sweep_failed
    try:
        counts = shoot_store.sweep()
    except Exception as exc:
        _sweep_failed = True
        logger.error("shoot sweep (%s) FAILED: %s", when, _where(exc))
        raise
    _sweep_failed = False
    logger.info("shoot sweep (%s): deleted %d shoot(s), kept %d%s", when, counts["deleted"],
                counts["kept"], f", wiped {counts['wiped']} (older layout)" if counts["wiped"] else "")


def startup_sweep() -> None:
    """Called once when the API starts. Never stops Quick pick from starting."""
    # Logged by _run_sweep; uploads fail closed until a sweep succeeds.
    with contextlib.suppress(Exception):
        _run_sweep("startup")


def _ensure_swept(route: str) -> None:
    if not _sweep_failed and not shoot_store.sweep_due():
        return
    try:
        _run_sweep("request")
    except Exception:  # noqa: BLE001 - logged by _run_sweep
        raise _fail(route, 503, "sweep_failed",
                    "Photo cleanup on the Pi is failing, so nothing new is stored.") from None


# ---------------------------------------------------------------------------
# Uploads
# ---------------------------------------------------------------------------

class _TooLarge(MultiPartException):
    """A MultiPartException, so Starlette's parser closes its temporary files."""

    def __init__(self) -> None:
        super().__init__("request too large")


async def _capped(stream: AsyncIterator[bytes], cap: int) -> AsyncIterator[bytes]:
    total = 0
    async for chunk in stream:
        total += len(chunk)
        if total > cap:
            raise _TooLarge()
        yield chunk


async def _read_uploads(request: Request, route: str, max_files: int) -> list[tuple[str, bytes]]:
    """
    The request's photos as [(photo_id, bytes)], in the order sent. Only the
    `files` field is accepted: no capture times, orientations or anything else.
    The body is capped while it streams, so a request without Content-Length
    can't get past the limit either.
    """
    if not request.headers.get("content-type", "").lower().startswith("multipart/form-data"):
        raise _fail(route, 422, "bad_request", "Send the photos as multipart/form-data.")
    length = request.headers.get("content-length")
    if length is not None:
        if not length.isdigit():
            raise _fail(route, 422, "bad_request", "Bad Content-Length.")
        if int(length) > MAX_REQUEST_BYTES:
            raise _fail(route, 413, "too_large", "At most 32 MB a request.")

    parser = MultiPartParser(request.headers, _capped(request.stream(), MAX_REQUEST_BYTES),
                             max_files=max_files, max_fields=0)
    try:
        form = await parser.parse()
    except _TooLarge:
        raise _fail(route, 413, "too_large", "At most 32 MB a request.") from None
    except MultiPartException as exc:
        if exc.message.startswith("Too many files"):
            raise _fail(route, 422, "bad_request", f"At most {max_files} photos a request.") from None
        if exc.message.startswith("Too many fields"):
            raise _fail(route, 422, "bad_request", "Send only the photos, in the files field.") from None
        raise _fail(route, 422, "bad_request", "The upload couldn't be read.") from None

    try:
        uploads: list[tuple[str, bytes]] = []
        for key, value in form.multi_items():
            if key != "files" or not isinstance(value, UploadFile):
                raise _fail(route, 422, "bad_request", "Send only the photos, in the files field.")
            if not _valid_photo_id(value.filename or ""):
                raise _fail(route, 422, "bad_request",
                            "Each photo needs its upload name: at most 255 bytes, with no / or NUL.")
            uploads.append((value.filename, await value.read()))
    finally:
        await form.close()

    if not uploads:
        raise _fail(route, 422, "bad_request", "No photos were sent.")
    if len({photo_id for photo_id, _ in uploads}) != len(uploads):
        raise _fail(route, 422, "bad_request", "A photo was sent twice in one request.")
    return uploads


def _validate(uploads: list[tuple[str, bytes]], route: str) -> None:
    bad = [(photo_id, reason) for photo_id, data in uploads
           if (reason := shrunk_jpeg.problem(data))]
    if bad:
        kinds = ", ".join(f"{reason} ({n})" for reason, n in Counter(r for _, r in bad).most_common())
        raise _fail(route, 422, "not_shrunk",
                    f"{len(bad)} of {len(uploads)} photo(s) aren't shrunk copies: {kinds}.",
                    photo_ids=[photo_id for photo_id, _ in bad], log=kinds)


def _store(shoot_id: str, uploads: list[tuple[str, bytes]], route: str) -> list:
    with _write_lock:
        if _recently_deleted(shoot_id):
            raise _fail(route, 410, "deleted", "This shoot was deleted.")
        try:
            return shoot_store.store_photos(shoot_id, uploads, SHOOT_STORE_MAX_BYTES)
        except shoot_store.StoreFull:
            raise _fail(route, 507, "store_full", "The Pi's photo store is full.") from None
        except shoot_store.StoreUnavailable as exc:
            raise _fail(route, 503, "sweep_failed", "Photo storage on the Pi isn't set up.",
                        log=_where(exc)) from None
        except OSError as exc:
            if exc.errno == 28:  # ENOSPC
                raise _fail(route, 507, "store_full", "The Pi's disk is full.") from None
            raise _fail(route, 500, "internal", "Couldn't store the photos.", log=_where(exc)) from None


def _score(shoot_id: str, photos: list[dict], deadline: float, route: str) -> dict:
    """Score a stored set in place. Every failure is the whole set's (Development Rule 3)."""
    try:
        return score_group(photos, force_spread=False,
                           attempt_timeout_s=SET_ATTEMPT_TIMEOUT_S, deadline=deadline)
    except GeminiTimeout:
        raise _fail(route, 504, "deadline", "Scoring took too long. Send the set again.") from None
    except RuntimeError as exc:
        # Its text carries Gemini's reply, which describes the photos: never
        # log or return it.
        if _recently_deleted(shoot_id):
            raise _fail(route, 410, "deleted", "This shoot was deleted.") from None
        raise _fail(route, 502, "gemini_failed", "Gemini couldn't score this set. Send it again.",
                    log=type(exc).__name__) from None
    except (genai_errors.APIError, httpx.HTTPError) as exc:
        raise _fail(route, 502, "gemini_failed", "Gemini couldn't score this set. Send it again.",
                    log=f"{type(exc).__name__} {getattr(exc, 'code', '')}".strip()) from None
    except Exception as exc:  # noqa: BLE001 - any other failure fails the set, never silently
        if _recently_deleted(shoot_id):
            raise _fail(route, 410, "deleted", "This shoot was deleted.") from None
        if isinstance(exc, OSError) and not os.getenv("GEMINI_API_KEY"):
            raise _fail(route, 500, "config", "Scoring is unavailable.") from None
        raise _fail(route, 500, "internal", "Scoring failed on the Pi.", log=_where(exc)) from None


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@router.get("/limits")
def limits() -> JSONResponse:
    """The limits the phone works to, and whether cleanup is running. No side effects."""
    return JSONResponse({
        "status":           "ok",
        "max_set_photos":   MAX_SET_PHOTOS,
        "max_final_photos": MAX_FINAL_PHOTOS,
        "small_shoot_max":  SMALL_SHOOT_MAX,
        "target_pixels":    shrunk_jpeg.TARGET_PIXELS,
        "pixel_tolerance":  shrunk_jpeg.PIXEL_TOLERANCE,
        "max_file_bytes":   shrunk_jpeg.MAX_FILE_BYTES,
        "retention_days":   RETENTION_DAYS,
        "sweep_ok":         shoot_store.sweep_fresh() and not _sweep_failed,
    }, headers=_NO_STORE)


@router.post("/{shoot_id}/sets/{set_id}")
async def score_set(shoot_id: str, set_id: str, request: Request) -> JSONResponse:
    route = "set"
    t0 = time.monotonic()
    deadline = t0 + REQUEST_BUDGET_S
    _check_shoot_id(shoot_id, route)
    if not _SET_ID.fullmatch(set_id):
        raise _fail(route, 422, "bad_request", "set_id must be s and 2-3 digits.")
    if _recently_deleted(shoot_id):
        raise _fail(route, 410, "deleted", "This shoot was deleted.")
    await run_in_threadpool(_ensure_swept, route)
    if not os.getenv("GEMINI_API_KEY"):
        raise _fail(route, 500, "config", "Scoring is unavailable.")

    uploads = await _read_uploads(request, route, MAX_SET_PHOTOS)
    await run_in_threadpool(_validate, uploads, route)
    paths = await run_in_threadpool(_store, shoot_id, uploads, route)
    photos = [{"photo_id": photo_id, "path": str(path)}
              for (photo_id, _), path in zip(uploads, paths, strict=True)]
    del uploads
    scored = await run_in_threadpool(_score, shoot_id, photos, deadline, route)
    if _recently_deleted(shoot_id):
        raise _fail(route, 410, "deleted", "This shoot was deleted.")

    result = group_result(set_id, rank_group(scored["photos"]))
    body = {
        "shoot_id":            shoot_id,
        "set_id":              set_id,
        "status":              result["status"],
        "photo_count":         result["photo_count"],
        "face_detected_count": result["face_detected_count"],
        "winner_photo_id":     result["winner_photo_id"],
        "top3":                [r["photo_id"] for r in result["ranked"][:3]],
        "weights":             SHOOT_WEIGHTS,
        "gemini_latency_s":    scored["gemini_latency_s"],
        "ranked":              result["ranked"],
    }
    logger.info("shoot set: 200 scored, %d photo(s), gemini %.1fs, total %.1fs",
                len(photos), scored["gemini_latency_s"], time.monotonic() - t0)
    return JSONResponse(body, headers=_NO_STORE)


@router.delete("/{shoot_id}")
def delete_shoot(shoot_id: str) -> Response:
    """204 whether or not anything was stored. Writes to it are refused for an hour."""
    route = "delete"
    _check_shoot_id(shoot_id, route)
    with _write_lock:
        _deleted[shoot_id] = time.monotonic()
        try:
            existed = shoot_store.delete_shoot(shoot_id)
        except OSError as exc:
            raise _fail(route, 500, "delete_failed", "Couldn't delete the shoot on the Pi.",
                        log=_where(exc)) from None
    logger.info("shoot delete: 204 (%s)", "deleted" if existed else "nothing stored")
    return Response(status_code=204, headers=_NO_STORE)
