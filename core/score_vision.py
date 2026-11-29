"""
Gemini semantic scorer.

Scores only the three attributes that require visual understanding:
  expression    Weighted aggregate of per-subject expression scores (see below)
  composition   Framing, rule of thirds, visual balance, background
  subject_focus Prominence and separation of the main subject

Technical axes (sharpness, exposure) are computed deterministically in
score_tech.py and never sent to Gemini. Keeping the two layers separate
prevents Gemini from being asked to differentiate near-identical burst shots
on technical grounds — a task it cannot reliably perform.

Expression is scored per-subject for multi-person shots. Gemini returns
subject_1_expression and subject_2_expression (null when fewer than two
people). Python then computes expression as a weighted average biased toward
the lower score: lower * 0.65 + upper * 0.35. A single bad expression
significantly drags the result down rather than being masked by a good one.

Gemini also returns a relative_rank (1 = best) used as a tiebreaker in rank.py
when final_score values are equal.

Usage:
  from core.score_vision import score_photos
  scores = score_photos(paths, photo_ids=ids, profile="family")
"""

import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import httpx
from dotenv import load_dotenv
from google import genai
from google.genai import errors as genai_errors
from google.genai import types

load_dotenv()

GEMINI_MODEL  = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
# Gemini 3 models think by default, which adds latency. Scoring is a
# structured rating task, so pin thinking low. Set to an empty value to omit
# the thinking config (needed for models without thinking levels, e.g. 2.x).
GEMINI_THINKING_LEVEL = os.getenv("GEMINI_THINKING_LEVEL", "low").strip()
_THINKING_LEVELS = {"minimal", "low", "medium", "high"}
if GEMINI_THINKING_LEVEL and GEMINI_THINKING_LEVEL.lower() not in _THINKING_LEVELS:
    raise ValueError(
        f"GEMINI_THINKING_LEVEL={GEMINI_THINKING_LEVEL!r} is invalid. "
        f"Use one of {sorted(_THINKING_LEVELS)}, or leave it empty to omit."
    )
BATCH_SIZE    = 8
# Gemini batches are independent and dominated by network wait, so we run them
# concurrently. Cap parallelism to stay well within rate limits (20 photos →
# 3 batches max). Override via MAX_CONCURRENCY in .env.
MAX_CONCURRENCY = int(os.getenv("MAX_CONCURRENCY", "4"))
AXES_SEMANTIC = ["expression", "composition", "subject_focus"]

# Gemini refuses a request deadline under 10 s (400 INVALID_ARGUMENT, "Minimum
# allowed deadline is 10s"): google-genai sends the timeout as the server's
# deadline (X-Server-Timeout) as well as using it on the connection. Measured
# 2026-11-29: an attempt past its deadline comes back as a 504
# DEADLINE_EXCEEDED ServerError just before the timeout.
MIN_ATTEMPT_S = 10


class GeminiTimeout(RuntimeError):
    """A Gemini attempt ran out of time, or no attempt fitted in the time left."""

_SCORE_SCHEMA = """{
  "photo_id": "<filename>",
  "subject_1_expression": <1-10>,
  "subject_2_expression": <1-10, or null if fewer than two people>,
  "camera_engagement": <1-10>,
  "composition": <1-10>,
  "subject_focus": <1-10>,
  "relative_rank": <integer, 1=best overall>,
  "notes": "<one specific sentence — the single most important thing about this photo>"
}"""

_PROMPT_HEAD = """\
You are a professional photo editor scoring photos for a mobile ranking tool.

Score ONLY semantic and aesthetic attributes. Do NOT assess technical sharpness
or exposure — those are measured separately by computer vision tools and are
not your concern here.

"""

# The forced-spread block. Set mode always uses it (see LEARNINGS: Gemini
# clusters at 5-7 without it). Shoot mode can switch it off for evaluation,
# because inside one tight set it may invent differences (V2-PLAN Q6).
_SPREAD_BLOCK = """\
CRITICAL: You are ranking these photos AGAINST EACH OTHER, not against an
abstract standard. Your scores MUST spread across the full 1–10 range:
  - At least one photo must score 8 or higher on each axis
  - At least one photo must score below 5 on each axis
  - Do NOT cluster scores in the 5–7 range — clustering defeats the purpose
    of ranking and makes results useless for selecting the best photo
  - Think of the best photo in the set as your 8–10 anchor, and score the
    rest relative to it

"""

_NO_SPREAD_BLOCK = """\
You are ranking these photos AGAINST EACH OTHER, not against an abstract
standard. Use the best photo in the set as your anchor and score the rest
relative to it:
  - Where photos genuinely differ on an axis, let the scores show it clearly
  - Where photos are equivalent on an axis, give them the same score
  - Do NOT invent differences that are not visible in the photos

"""

_PROMPT_BODY = """\
Score each photo using the following fields, 1–10:

  subject_1_expression  Score the primary subject's expression independently.
                        subject_2_expression scores the second subject (null
                        if fewer than two people are present).

                        For each person, look specifically for:
                          - Eyes fully open vs partially closed or blinking
                          - Genuine smile vs neutral or forced expression
                          - Engaged with camera or moment vs distracted or
                            looking away unintentionally

                        For photos without people: score subject_1_expression
                        as overall emotional impact, atmosphere, or sense of
                        life / stillness. Set subject_2_expression to null.

                        (1 = flat / lifeless / eyes closed,
                         10 = compelling / fully engaged / genuine)

                        Do NOT average the two subjects yourself. Return each
                        score independently — the final expression value is
                        computed separately and weighted toward the lower score.
                        A bad expression on one person significantly drags the
                        result down; do not let a strong expression on one
                        subject mask a weak or closed-eye expression on the other.

  camera_engagement How directly and intentionally all subjects engage the
                camera with their gaze.
                STRICT RULE: if any subject is not looking at the camera,
                the score cannot exceed 6. If all subjects are looking
                directly at the camera, start from 8 and adjust for the
                quality of eye contact (10 = locked in, genuine connection;
                8 = looking at camera but distracted or glancing).
                For single-subject shots: score based on direct eye contact
                vs looking away.
                  - All subjects at camera → 8–10
                  - One subject not at camera → 1–6
                  - No subjects at camera → 1–3

  composition   Framing, rule of thirds, leading lines, visual balance,
                background cleanliness, horizon alignment.
                (1 = poorly framed or distracting background,
                 10 = expertly composed)

  subject_focus How prominently and unambiguously the intended subject
                occupies the frame; visual separation from background.
                (1 = subject lost in the scene,
                 10 = subject dominant and unmistakable)

Include a relative_rank field: rank all photos from best to worst across all
axes combined (1 = best overall, 2 = second best, etc.). Each photo must
have a unique rank. Break ties by which photo you would choose to keep if you
could only keep one.

For notes: write exactly one sentence identifying the single most important
strength or flaw. Be specific and actionable:
  Good: "subject's eyes are in shadow, flattening the emotional impact"
  Bad:  "expression could be better"

Return ONLY a valid JSON array, one object per photo, no markdown fences,
no commentary, no trailing text. Schema:
""" + _SCORE_SCHEMA

_SYSTEM_PROMPT = _PROMPT_HEAD + _SPREAD_BLOCK + _PROMPT_BODY

_SHOOT_ADDENDUM = (
    "These photos are consecutive frames of a single set from one portrait "
    "shoot: the same subject, location and outfit. Rank them against each other. "
    "Focus on the differences that matter between frames of one set: expression, "
    "eyes, pose, hands, gaze, and framing."
)

PROMPT_MODES = ("default", "shoot")


_PROFILE_HINTS: dict[str, str] = {
    "travel": (
        "This is a travel portrait. The background scenery is intentionally "
        "part of the composition — do not penalise photos for having a prominent "
        "background. Score composition highly when the subject and background "
        "work together harmoniously. Expression is less important — the subject "
        "looking away or at the scenery is acceptable and often desirable."
    ),
}


def _load_api_key() -> str:
    key = os.getenv("GEMINI_API_KEY")
    if not key:
        raise EnvironmentError("GEMINI_API_KEY not set. Add it to your .env file.")
    return key


def _image_part(path: str | Path) -> types.Part:
    p    = Path(path)
    mime = {
        ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
        ".png": "image/png",  ".webp": "image/webp",
        ".heic": "image/heic",
    }.get(p.suffix.lower(), "image/jpeg")
    return types.Part.from_bytes(data=p.read_bytes(), mime_type=mime)


def _build_batch_prompt(
    image_paths: list[str | Path],
    photo_ids: list[str],
) -> list:
    """
    Build Gemini content parts with interleaved labels and image data.
    photo_ids are used as labels so Gemini returns the original filenames,
    not the compressed-file names.
    """
    parts = []
    for i, (path, photo_id) in enumerate(zip(image_paths, photo_ids)):
        parts.append(f"Photo {i + 1} — photo_id: {photo_id}")
        parts.append(_image_part(path))
    parts.append("\nScore all photos above. Return a JSON array with one object per photo.")
    return parts


def _check_ids(parsed: list[dict], expected_ids: list[str]) -> None:
    """Raise ValueError unless the reply names each expected photo exactly once."""
    got = [item.get("photo_id") for item in parsed]
    if sorted(map(str, got)) != sorted(expected_ids):
        missing    = [pid for pid in expected_ids if pid not in got]
        unexpected = [pid for pid in got if pid not in expected_ids]
        raise ValueError(
            f"Reply names the wrong photos: {len(got)} objects for {len(expected_ids)} photos, "
            f"missing {missing}, unexpected {unexpected}"
        )


def _parse_scores(raw: str, expected_count: int, expected_ids: list[str] | None = None) -> list[dict]:
    cleaned = re.sub(r"```(?:json)?", "", raw).strip().rstrip("`").strip()
    start   = cleaned.find("[")
    end     = cleaned.rfind("]")
    if start == -1 or end == -1:
        raise ValueError(f"No JSON array found in response:\n{raw[:500]}")

    parsed = json.loads(cleaned[start : end + 1])

    # expression is not in the Gemini schema — it's computed here from per-subject fields.
    gemini_required  = {"photo_id", "subject_1_expression", "subject_2_expression",
                        "camera_engagement", "composition", "subject_focus",
                        "relative_rank", "notes"}
    axes_from_gemini = ["camera_engagement", "composition", "subject_focus"]

    for item in parsed:
        missing = gemini_required - set(item.keys())
        if missing:
            raise ValueError(f"Score object missing fields {missing}: {item}")

        for axis in axes_from_gemini:
            v = item[axis]
            if not isinstance(v, (int, float)) or not (1 <= v <= 10):
                raise ValueError(f"Score out of range for {axis}: {v} in {item}")

        s1 = item["subject_1_expression"]
        if not isinstance(s1, (int, float)) or not (1 <= s1 <= 10):
            raise ValueError(f"subject_1_expression out of range: {s1} in {item}")

        s2 = item["subject_2_expression"]
        if s2 is not None:
            if not isinstance(s2, (int, float)) or not (1 <= s2 <= 10):
                raise ValueError(f"subject_2_expression out of range: {s2} in {item}")
            # Weight toward the lower score — a bad expression on one person
            # should not be masked by a strong expression on the other.
            lower, upper   = min(s1, s2), max(s1, s2)
            item["expression"] = round(lower * 0.65 + upper * 0.35, 2)
        else:
            item["expression"] = round(float(s1), 2)

        rr = item["relative_rank"]
        if not isinstance(rr, int) or rr < 1 or rr > expected_count:
            raise ValueError(f"relative_rank out of range: {rr} in {item}")

    if expected_ids is not None:
        _check_ids(parsed, expected_ids)
    return parsed


def _generation_config(system_instruction: str) -> types.GenerateContentConfig:
    thinking = (
        types.ThinkingConfig(thinking_level=GEMINI_THINKING_LEVEL)
        if GEMINI_THINKING_LEVEL else None
    )
    return types.GenerateContentConfig(
        system_instruction=system_instruction,
        thinking_config=thinking,
        # No tools are passed; disabling AFC skips its loop and log warning.
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
    )


def _attempt_timeout(full_s: float, deadline: float | None, first: bool) -> float | None:
    """
    The timeout for the next attempt, or None if none may start. A retry runs
    only if a full attempt still fits before `deadline` (time.monotonic());
    the first attempt may be shorter, but not under MIN_ATTEMPT_S.
    """
    if deadline is None:
        return full_s
    left = deadline - time.monotonic()
    if left >= full_s:
        return full_s
    if first and left >= MIN_ATTEMPT_S:
        return left
    return None


def _is_timeout(exc: Exception) -> bool:
    return (isinstance(exc, genai_errors.APIError) and exc.code == 504) or isinstance(
        exc, httpx.TimeoutException)


def _error_summary(exc: Exception) -> str:
    """
    A parse error's kind, for the log, without the reply: its text describes
    the photos (privacy rule 2). "Score out of range for composition: 11 in
    {...}" becomes "Score out of range for composition".
    """
    return str(exc).split(":", 1)[0].splitlines()[0][:80] if str(exc) else type(exc).__name__


def _score_batch(
    client: genai.Client,
    config: types.GenerateContentConfig,
    image_paths: list[str | Path],
    photo_ids: list[str],
    retries: int = 2,
    strict_ids: bool = False,
    attempt_timeout_s: float | None = None,
    deadline: float | None = None,
) -> list[dict]:
    """
    One Gemini request, retried on a reply that cannot be parsed. With
    strict_ids, a reply that does not name each photo_id exactly once also
    counts as unparseable and is retried.

    With attempt_timeout_s (Full shoot's API, V2-PLAN §10.1), each attempt
    has that timeout and a retry starts only if a full attempt still fits
    before `deadline` (a time.monotonic() value). An attempt that times out
    raises GeminiTimeout and is not retried here. Without it, nothing changes.
    """
    parts         = _build_batch_prompt(image_paths, photo_ids)
    expected_ids  = list(photo_ids) if strict_ids else None
    last_error    = None
    last_response = ""
    attempts      = 0

    for attempt in range(retries + 1):
        call_config = config
        timeout_s = None
        if attempt_timeout_s is not None:
            timeout_s = _attempt_timeout(attempt_timeout_s, deadline, first=attempt == 0)
            if timeout_s is None:
                if attempt == 0:
                    raise GeminiTimeout("No time left for a Gemini attempt")
                break
            call_config = config.model_copy(
                update={"http_options": types.HttpOptions(timeout=int(timeout_s * 1000))})
        attempts += 1
        try:
            response      = client.models.generate_content(
                model=GEMINI_MODEL, contents=parts, config=call_config,
            )
            # .text excludes thought parts; None when no text came back.
            last_response = response.text or ""
            return _parse_scores(last_response, len(image_paths), expected_ids)
        except (ValueError, json.JSONDecodeError) as e:
            last_error = e
            if attempt < retries:
                print(f"  [score_vision] parse error on attempt {attempt + 1}, retrying: "
                      f"{_error_summary(e)}")
                time.sleep(1)
        except Exception as e:
            if timeout_s is not None and _is_timeout(e):
                raise GeminiTimeout(f"Gemini attempt timed out after {timeout_s:.0f} s") from None
            raise

    raise RuntimeError(
        f"Gemini scoring failed after {attempts} attempts: {last_error}\n"
        f"Last response: {last_response[:500]}"
    )


# A label Gemini sees in place of a filename; notes may mention one.
_LABEL = re.compile(r"\bphoto_\d+\b")


def _score_labelled_batch(
    client: genai.Client,
    config: types.GenerateContentConfig,
    image_paths: list[str | Path],
    photo_ids: list[str],
    attempt_timeout_s: float | None = None,
    deadline: float | None = None,
) -> list[dict]:
    """
    Score one batch, shown to Gemini as photo_1 ... photo_k (positions within
    this batch), never by filename, and map the reply back to photo_ids.

    With filenames as labels, Gemini has written a photo's position into its
    name (DSC00003.JPG for photo 3 of DSC00005-DSC00009), which loses photos.
    A label that IS the position cannot be mixed up that way. A reply that
    still names the wrong photos is retried (strict_ids) and, if it never
    comes right, raises: no photo is ever dropped.

    Returns one row per photo, in input order, with photo_id set to the
    caller's id. Labels mentioned in notes are replaced with the photo_id.
    """
    labels = [f"photo_{i}" for i in range(1, len(photo_ids) + 1)]
    names  = dict(zip(labels, photo_ids, strict=True))
    timing = ({} if attempt_timeout_s is None
              else {"attempt_timeout_s": attempt_timeout_s, "deadline": deadline})
    rows   = {r["photo_id"]: r for r in _score_batch(client, config, image_paths, labels,
                                                     strict_ids=True, **timing)}
    if sorted(rows) != sorted(labels):
        raise RuntimeError(
            f"Gemini returned scores for {len(set(rows) & set(labels))} of {len(labels)} photos"
        )
    out = []
    for label in labels:
        row = dict(rows[label])
        row["photo_id"] = names[label]
        row["notes"] = _LABEL.sub(lambda m: names.get(m.group(0), m.group(0)), row["notes"])
        out.append(row)
    return out


def build_system_instruction(
    profile: str = "family",
    prompt_mode: str = "default",
    force_spread: bool = True,
) -> str:
    """
    Assemble the system prompt.

    "default" is the set-mode prompt, unchanged: forced spread plus the profile
    context and any profile hint. "shoot" swaps the profile context for the
    shoot addendum and lets the caller drop the forced-spread rule.
    """
    if prompt_mode not in PROMPT_MODES:
        raise ValueError(f"prompt_mode must be one of {PROMPT_MODES}, got {prompt_mode!r}")

    if prompt_mode == "shoot":
        spread = _SPREAD_BLOCK if force_spread else _NO_SPREAD_BLOCK
        return _PROMPT_HEAD + spread + _PROMPT_BODY + f"\n\n{_SHOOT_ADDENDUM}"

    if not force_spread:
        raise ValueError("force_spread=False is only supported with prompt_mode='shoot'")
    system_instruction = _SYSTEM_PROMPT + f"\n\nScoring profile context: {profile}"
    profile_hint = _PROFILE_HINTS.get(profile, "")
    if profile_hint:
        system_instruction += f"\n\n{profile_hint}"
    return system_instruction


def score_photos(
    image_paths: list[str | Path],
    photo_ids: list[str] | None = None,
    profile: str = "family",
    batch_size: int | None = None,
    prompt_mode: str = "default",
    force_spread: bool = True,
    attempt_timeout_s: float | None = None,
    deadline: float | None = None,
) -> list[dict]:
    """
    Score images via Gemini for semantic attributes only.

    Args:
        image_paths: Paths to compressed image files (output of ingest).
        photo_ids:   Original filenames, parallel to image_paths. Each returned
                     row carries its photo's id from here. Gemini itself only
                     sees positions (photo_1 ... photo_k within a batch), never
                     filenames. Defaults to the filename portion of each image_path.
        profile:     Scoring profile name passed as context in the prompt.
        batch_size:  Images per Gemini request. Defaults to BATCH_SIZE (8).
                     Shoot mode passes the group size so one set is one call.
        prompt_mode: "default" (set mode) or "shoot" (adds the shoot addendum
                     in place of the profile context).
        force_spread: Keep the forced score-spread rule. Only shoot mode may
                     turn it off; set mode always forces spread.
        attempt_timeout_s, deadline: Full shoot's API only (V2-PLAN §10.1).
                     Each Gemini attempt times out after attempt_timeout_s
                     (at least MIN_ATTEMPT_S), and a retry starts only if a
                     full attempt fits before deadline (time.monotonic()).
                     Unset, as for /rank and the CLI, nothing times out.

    Returns:
        One dict per photo, in input order: photo_id, subject_1_expression,
        subject_2_expression, expression (computed weighted average),
        camera_engagement, composition, subject_focus, relative_rank, notes.
        relative_rank is within the photo's batch.

    Raises:
        EnvironmentError: GEMINI_API_KEY not set.
        RuntimeError:     Gemini's reply could not be parsed, or never named
                          every photo exactly once, after retries. Never a
                          partial result.
        GeminiTimeout:    (a RuntimeError) an attempt timed out, or none fitted
                          in the time left. Only with attempt_timeout_s.
    """
    if not image_paths:
        return []

    resolved_ids = photo_ids if photo_ids is not None else [Path(p).name for p in image_paths]

    size = BATCH_SIZE if batch_size is None else batch_size
    if size < 1:
        raise ValueError(f"batch_size must be at least 1, got {size}")
    if attempt_timeout_s is not None and attempt_timeout_s < MIN_ATTEMPT_S:
        raise ValueError(f"attempt_timeout_s must be at least {MIN_ATTEMPT_S}, got {attempt_timeout_s}")
    timing = ({} if attempt_timeout_s is None
              else {"attempt_timeout_s": attempt_timeout_s, "deadline": deadline})
    system_instruction = build_system_instruction(profile, prompt_mode, force_spread)

    client = genai.Client(api_key=_load_api_key())
    config = _generation_config(system_instruction)

    batches = [
        (image_paths[i : i + size], resolved_ids[i : i + size])
        for i in range(0, len(image_paths), size)
    ]
    n = len(batches)

    def _run(batch_num: int, batch_paths, batch_ids) -> list[dict]:
        t0 = time.perf_counter()
        print(f"  [perf] gemini batch {batch_num}/{n} ({len(batch_paths)} photos) START", file=sys.stderr)
        scores = _score_labelled_batch(client, config, batch_paths, batch_ids, **timing)
        print(f"  [perf] gemini batch {batch_num}/{n} END  {time.perf_counter() - t0:.2f}s", file=sys.stderr)
        return scores

    if n == 1:
        return _run(1, *batches[0])

    # Batches are independent and dominated by network wait — run concurrently.
    # _score_batch keeps its own retry logic; a batch that ultimately fails
    # raises, and that exception propagates here (no silent default scores).
    # Results are reassembled in batch order so output is deterministic.
    results: list[list[dict]] = [None] * n
    with ThreadPoolExecutor(max_workers=min(n, MAX_CONCURRENCY)) as pool:
        futures = {
            pool.submit(_run, i + 1, bp, bi): i
            for i, (bp, bi) in enumerate(batches)
        }
        for fut in as_completed(futures):
            results[futures[fut]] = fut.result()

    all_scores: list[dict] = []
    for r in results:
        all_scores.extend(r)
    return all_scores


if __name__ == "__main__":
    import sys
    from core.ingest import ingest, cleanup

    if len(sys.argv) < 2:
        print("Usage: python score_vision.py <directory_or_file> [--profile family]")
        sys.exit(1)

    profile = "family"
    if "--profile" in sys.argv:
        profile = sys.argv[sys.argv.index("--profile") + 1]

    photos, tmp = ingest(sys.argv[1])
    try:
        results = score_photos(
            [p["path"] for p in photos],
            photo_ids=[p["photo_id"] for p in photos],
            profile=profile,
        )
        print(json.dumps(results, indent=2))
    finally:
        cleanup(tmp)
