# PhotoRank Technical Specification

This document is the implementation contract for every layer of PhotoRank.
It is precise enough to implement any layer independently.

---

## 0. Two Scoring Modes

PhotoRank operates in two modes selected via `--mode` in rank.py:

| Mode | Flag | Use case | Gemini? | Speed |
|---|---|---|---|---|
| burst | `--mode burst` | 2–6 near-identical photos, same moment | No | Fast, zero API cost |
| set | `--mode set` (default) | 7+ photos, varied content | Yes | ~2–5 s/photo |

**Burst mode** uses only deterministic signals from `core/score_burst.py`:
full-image sharpness and exposure (from `score_tech.py`) plus face-region
sharpness and exposure via OpenCV Haar cascade face detection. BURST_WEIGHTS
are fixed: `face_sharpness 0.50 / sharpness 0.20 / face_exposure 0.20 / exposure 0.10`.

**Set mode** uses the full two-layer pipeline: deterministic scores
(sharpness, exposure) then Gemini semantic scoring, combined with profile
weights. Every readable photo is scored and ranked: neither mode has a blur
gate (§3.1).

In the CLI, the mode is selected explicitly via `--mode`. In the API (`POST /rank`),
the `mode` field is optional: when omitted, the API auto-detects burst mode if ≤6
photos are uploaded and all their capture times (EXIF `DateTimeOriginal`) fall within
10 seconds of each other. Each photo's time comes from the `capture_times` field the
PWA sends (§6.1, §9.2), else from the uploaded file's own EXIF (Exif IFD). If any
time is absent or unparseable, auto-detection falls back to set mode.

---

## 1. Accepted Image Formats

| Format | MIME type | Notes |
|---|---|---|
| JPEG | `image/jpeg` | `.jpg`, `.jpeg` |
| PNG | `image/png` | |
| WebP | `image/webp` | |
| HEIC | `image/heic` | Common iPhone format |

**Max file size per image:** 10 MB (enforced at the API layer in Phase 2).
**Client-side compression:** The Phase 3 PWA downscales each image to ~1.5 MP
and re-encodes JPEG before upload (see Section 9). The API still accepts raw
files, so the CLI and direct API callers are unaffected.
**Deletion policy:** Every image file on the server must be deleted immediately
after scoring completes — success or failure. This is non-negotiable. No temp
files, no caches, no logs of image content.

---

## 2. Scoring Axes

All axes produce scores in the range **1–10** (float, rounded to 2 decimal
places). Higher is always better.

| Axis | Layer | Type | Null possible? |
|---|---|---|---|
| `sharpness` | deterministic | float | No |
| `exposure` | deterministic | float | No |
| `expression` | gemini (computed) | float | No |
| `camera_engagement` | gemini | int | No |
| `composition` | gemini | int | No |
| `subject_focus` | gemini | int | No |

`expression` is computed by Python from `subject_1_expression` and
`subject_2_expression` returned by Gemini. See Section 4.4.

`camera_engagement` is scored strictly: any subject not looking at the camera
caps the score at 6. All subjects at camera starts at 8. It carries weight
only in the `family` profile (0.20); other profiles include it at weight 0.00
so it is always returned but never affects their final score.

`eye_openness` has been removed from all profiles. MediaPipe is not available
on Raspberry Pi ARM64. Original weights have been redistributed proportionally.
See LEARNINGS.md for candidate replacements.

---

## 3. Deterministic Scoring Layer

**Module:** `core/score_tech.py`
**Dependencies:** OpenCV, MediaPipe (optional — degrades gracefully)
**Cost:** Zero. Runs entirely local.

### 3.1 Sharpness

Two measures combined to resist false positives:

**Laplacian variance**
```python
gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
lap  = cv2.Laplacian(gray, cv2.CV_64F).var()
```

**Tenengrad** (mean squared Sobel gradient)
```python
gx  = cv2.Sobel(gray, cv2.CV_64F, 1, 0, ksize=3)
gy  = cv2.Sobel(gray, cv2.CV_64F, 0, 1, ksize=3)
ten = np.mean(gx**2 + gy**2)
```

**Normalization** (log scale, calibrated for sharp phone photos at ~1.5 MP):
```
lap_score = 1.0 + 9.0 * log1p(lap) / log1p(2000)
ten_score = 1.0 + 9.0 * log1p(ten) / log1p(12000)
sharpness = clamp((lap_score + ten_score) / 2, 1.0, 10.0)
```

Reference calibration:
| Laplacian var | Tenengrad mean | Expected sharpness |
|---|---|---|
| ~20 | ~80 | ~2–3 (blurry) |
| ~200 | ~1000 | ~5–6 (acceptable) |
| ~800 | ~5000 | ~7–8 (sharp) |
| ~2000+ | ~12000+ | ~9–10 (very sharp) |

`blur_raw` (raw Laplacian variance, unscaled) is also returned. **No mode has
a blur gate:** every readable photo is scored and ranked. Sharpness is already
a weighted axis, so a soft photo ranks low without being dropped. A fixed
absolute cut (`blur_raw < 100`, removed from burst mode and then set mode on
2026-11-27) does not transfer across lighting, scene and image size:

| What changes | Effect on `blur_raw` |
|---|---|
| Camera and scene | The Sony A7 III's Wat Arun frames run 78–3556 (median 329). A Samsung daylight burst runs 681–1867. |
| Lighting | An indoor selfie burst had fine frames at 59, 69 and 99. |
| Image size | One photo measures 2084 at 0.75 MP, 1722 at 1.5 MP and 736 at 6 MP. |

See LEARNINGS 2026-11-27.

**Burst mode flags far-softer frames instead.** A frame is
flagged `softer_than_top: true` ("Noticeably softer than №1") when its
`blur_raw < 0.2 × №1's blur_raw` (`core/rank.py:BURST_SOFTER_RATIO`). The ratio
comes from data (LEARNINGS 2026-11-27):
- **Natural variation:** in 37 real near-identical sets (166 frames), the
  lowest ratio to the sharpest was 0.36, on a frame that isn't visibly softer.
- **Your own picks:** the owner's answer-key picks go down to 0.50.
- **Visible blur:** a real frame blurred just visibly (Gaussian σ 0.75 px at
  1.5 MP) falls to 0.09–0.16.

The threshold is measured against №1, so the label is always true. Set mode
has no such flag: its photos may be different scenes, so their sharpness is
not comparable. A request is only rejected when no image could be scored at
all (corrupt or unreadable).

### 3.2 Exposure

```python
gray           = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
mean           = np.mean(gray)                         # 0–255
std            = np.std(gray)
highlight_clip = np.sum(gray > 245) / gray.size        # fraction
shadow_clip    = np.sum(gray < 10)  / gray.size        # fraction
```

Scoring:
```
brightness_score = clamp(10.0 - abs(mean - 125) / 125 * 7.0,  1.0, 10.0)
contrast_score   = clamp(1.0 + 9.0 * min(std, 70) / 70,       1.0, 10.0)
clip_penalty     = (highlight_clip + shadow_clip) * 40.0
exposure         = clamp(brightness_score*0.5 + contrast_score*0.5 - clip_penalty, 1.0, 10.0)
```

### 3.3 Output Format (single image)

```json
{
  "photo_id":      "IMG_4821.jpg",
  "path":          "/tmp/upload/IMG_4821.jpg",
  "sharpness":     7.43,
  "exposure":      6.18,
  "blur_raw":      218.44,
  "tenengrad_raw": 4821.33
}
```

`blur_raw` (Laplacian variance) is the input to burst mode's softer flag
(§3.1); it gates nothing. `tenengrad_raw` is logged for diagnostic visibility
when investigating sharpness scores.

---

## 3b. Burst Mode Scoring Layer

**Module:** `core/score_burst.py`
**Used by:** `--mode burst` only
**Dependencies:** OpenCV (Haar cascade, already a dependency)

Extends the deterministic layer with face-region signals. Face detection uses
`haarcascade_frontalface_default.xml` (bundled with `opencv-python-headless`).

### Face Detection

```python
cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
faces   = cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(30, 30))
face    = max(faces, key=lambda f: f[2] * f[3])  # largest face by area
```

If no face is detected, `face_sharpness` and `face_exposure` fall back to their
full-image equivalents. `face_detected: false` is set in the output.

### Face Sharpness

Laplacian variance on the face crop only (no Tenengrad — crop is small):

```
face_blur_raw  = cv2.Laplacian(face_gray, cv2.CV_64F).var()
face_sharpness = clamp(1.0 + 9.0 * log1p(face_blur_raw) / log1p(2000), 1.0, 10.0)
```

### Face Exposure

Full `score_exposure` formula applied to the face crop (grayscale crop passed
to the same function used for full-image exposure).

### Burst Weights (fixed, not profile-configurable)

| Axis | Weight |
|---|---|
| `face_sharpness` | 0.50 |
| `sharpness` | 0.20 |
| `face_exposure` | 0.20 |
| `exposure` | 0.10 |

### Burst Output Format (per photo)

```json
{
  "photo_id":       "IMG_4821.jpg",
  "sharpness":      7.43,
  "exposure":       6.18,
  "blur_raw":       218.44,
  "tenengrad_raw":  4821.33,
  "face_detected":  true,
  "face_sharpness": 8.12,
  "face_exposure":  6.54,
  "face_blur_raw":  312.7,
  "final_score":    7.84,
  "final_rank":     1,
  "score_breakdown": {
    "face_sharpness": {"raw": 8.12, "weight": 0.50, "contribution": 4.06, "source": "deterministic (face crop)"},
    "sharpness":      {"raw": 7.43, "weight": 0.20, "contribution": 1.49, "source": "deterministic"},
    "face_exposure":  {"raw": 6.54, "weight": 0.20, "contribution": 1.31, "source": "deterministic (face crop)"},
    "exposure":       {"raw": 6.18, "weight": 0.10, "contribution": 0.62, "source": "deterministic"}
  }
}
```

### Top-Level Burst Output

```json
{
  "mode":          "burst",
  "burst_weights": {"face_sharpness": 0.50, "sharpness": 0.20, "face_exposure": 0.20, "exposure": 0.10},
  "softer_ratio":  0.2,
  "total_photos":  4,
  "scored_photos": 4,
  "ranked":        [/* per-photo objects sorted by final_rank, each with softer_than_top */],
  "left_out":      []
}
```

Burst output has no blur-gate fields: every readable photo is ranked. Each
ranked photo carries `softer_than_top` (§3.1); №1's is always `false`.

---

## 4. Gemini Semantic Scoring Layer

**Module:** `core/score_vision.py`
**Model:** `gemini-3.8-flash` (override via `GEMINI_MODEL` env var)
**SDK:** `google-genai` (`client.models.generate_content`)
**Thinking:** `ThinkingConfig(thinking_level=GEMINI_THINKING_LEVEL)`, default `low`
**Auth:** `GEMINI_API_KEY` environment variable
**Batch size:** Up to 8 images per request

**Concurrency:** Batches are independent and network-bound, so they are
dispatched concurrently via a `ThreadPoolExecutor`; total Gemini time is the
slowest single batch rather than the sum (e.g. 20 photos ≈ 40s instead of
~125s). Results are reassembled in batch order, so output stays deterministic.

| Env var | Default | Controls |
|---|---|---|
| `MAX_CONCURRENCY` | `4` | Maximum concurrent Gemini batch calls. Override by setting `MAX_CONCURRENCY=N` in `.env`. |
| `GEMINI_THINKING_LEVEL` | `low` | Thinking level for every scoring call: `minimal`, `low`, `medium` or `high`. Any other non-empty value raises `ValueError` on import. Empty omits the thinking config (needed for 2.x models). |

At the current 20-photo upload limit a batch set is at most 3 (`ceil(20/8)`),
so values above 3 have no effect today — the cap matters only if `BATCH_SIZE`
or the photo limit changes.

### 4.1 What Gemini Scores

Gemini scores **only** the three axes it can reliably judge from a visual
description. It is explicitly told not to assess technical quality:

| Axis | What it measures |
|---|---|
| `expression` | Emotional quality, mood, facial engagement (or emotional impact for non-people shots) |
| `composition` | Framing, rule of thirds, leading lines, visual balance, background cleanliness |
| `subject_focus` | How prominently and clearly the intended subject occupies the frame |

### 4.2 System Prompt Template

```
You are a professional photo editor scoring photos for a mobile ranking tool.

Score ONLY semantic and aesthetic attributes. Do NOT assess technical sharpness
or exposure — those are measured separately by computer vision tools and are
not your concern here.

Score each photo on three axes, 1–10:

  expression    For photos with people: emotional quality, mood, facial
                engagement, authenticity of expression.
                For photos without people: overall emotional impact,
                atmosphere, sense of life or stillness.
                (1 = flat / lifeless, 10 = compelling / resonant)

  composition   Framing, rule of thirds, leading lines, visual balance,
                background cleanliness, horizon alignment.
                (1 = poorly framed or distracting background,
                 10 = expertly composed)

  subject_focus How prominently and unambiguously the intended subject
                occupies the frame; visual separation from background.
                (1 = subject lost in the scene,
                 10 = subject dominant and unmistakable)

For notes: write exactly one sentence identifying the single most important
strength or flaw. Be specific and actionable:
  Good: "subject's eyes are in shadow, flattening the emotional impact"
  Bad:  "expression could be better"

Return ONLY a valid JSON array, one object per photo, no markdown fences,
no commentary, no trailing text. Schema:
{
  "photo_id": "<filename>",
  "expression": <1-10>,
  "composition": <1-10>,
  "subject_focus": <1-10>,
  "notes": "<one specific sentence>"
}

Scoring profile context: <profile_name>
```

### 4.3 Request Construction

Images are sent as base64-encoded inline data. Each batch is a single
`generate_content` call with interleaved text labels and image parts:

```
"Photo 1 — photo_id: IMG_4821.jpg"
<inline_data: image/jpeg, base64...>
"Photo 2 — photo_id: IMG_4822.jpg"
<inline_data: image/jpeg, base64...>
"Score all photos above. Return a JSON array with one object per photo."
```

### 4.4 Response Contract

Gemini must return a JSON array. Each element:

```json
{
  "photo_id":             "IMG_4821.jpg",
  "subject_1_expression": 8,
  "subject_2_expression": 5,
  "camera_engagement":    4,
  "composition":          6,
  "subject_focus":        9,
  "relative_rank":        1,
  "notes":                "subject 2's eyes are partially closed and neither subject is looking at the camera"
}
```

`subject_2_expression` is `null` when fewer than two people are present.

**`expression` is not returned by Gemini.** `_parse_scores` computes it from the per-subject values:
- Single subject: `expression = subject_1_expression`
- Two subjects: `expression = min(s1, s2) * 0.65 + max(s1, s2) * 0.35`

The 65/35 weighting biases toward the weaker score — a closed-eye or flat expression on one person
significantly drags the result rather than being masked by a strong expression on the other.

**`camera_engagement` strict scoring rule (enforced in the Gemini prompt):**
- Any subject not looking at camera → score ≤ 6
- All subjects at camera → start from 8, adjust for eye-contact quality

**Validation rules:**
- All seven keys must be present (`subject_2_expression` may be null)
- `subject_1_expression` must be int/float in [1, 10]
- `subject_2_expression` must be int/float in [1, 10] or null
- `camera_engagement`, `composition`, `subject_focus` must be int/float in [1, 10]
- `relative_rank` must be a unique integer in [1, batch_size] — 1 = best overall
- `notes` must be a non-empty string
- `photo_id` must match a filename in the batch

### 4.5 Error Handling

| Failure | Behaviour |
|---|---|
| JSON parse failure | Strip markdown fences, re-extract array, retry once with a 1s delay |
| After 2 retries | Raise `RuntimeError` with the raw response — do not silently assign scores |
| API error (rate limit, network) | Surface immediately — do not silently assign scores |
| Missing field in one item | Raise `ValueError` — reject the entire batch response |
| Score out of [1, 10] | Raise `ValueError` — reject the entire batch response |

**Never assign default scores on failure.** The user must know when scoring
failed. Partial results (some photos scored, some not) are not acceptable —
fail the batch.

---

## 5. Ranker — Merge and Weight Layer

**Module:** `core/rank.py` (profiles in `core/profiles.py`)

### 5.1 Scoring Profiles

All six axes must be present in every profile. Weights must sum to 1.0
(tolerance ±0.001). Raise `ValueError` on load if violated.

`camera_engagement` is a full axis in `ALL_AXES` but carries weight `0.00` in
profiles that don't use it. Gemini scores it on every run; it simply contributes
zero to the final score in those profiles.

| Profile | sharpness | exposure | expression | camera_engagement | composition | subject_focus |
|---|---|---|---|---|---|---|
| `family`  | 0.19 | 0.06 | 0.25 | 0.20 | 0.10 | 0.20 |
| `portrait`| 0.27 | 0.16 | 0.27 | 0.00 | 0.10 | 0.20 |
| `event`   | 0.17 | 0.16 | 0.17 | 0.00 | 0.28 | 0.22 |
| `travel`  | 0.20 | 0.15 | 0.05 | 0.00 | 0.35 | 0.25 |
| `custom`  | user-supplied — all six axes required | | | | | |

**travel profile:** For landscape and travel portrait shots where the background
is intentionally part of the composition. Composition is the dominant axis (0.35).
Expression is minimal (0.05) — the subject looking away or at the scenery is
acceptable and often desirable. The Gemini system prompt for this profile includes
an additional hint: do not penalise prominent backgrounds; reward subject-background
harmony; treat off-camera gaze as a positive.

### 5.2 Final Score

```
final_score = sum(score[axis] * weight[axis] for axis in ALL_AXES)
```

Rounded to 3 decimal places. When two photos have equal `final_score`,
`relative_rank` (from Gemini) is used as a tiebreaker — lower is better.

### 5.3 Output Format (per photo)

```json
{
  "photo_id":      "IMG_4821.jpg",
  "sharpness":     7.43,
  "exposure":      6.18,
  "expression":    8,
  "composition":   6,
  "subject_focus": 9,
  "relative_rank": 1,
  "notes":         "warm light catches the subject's left cheek, creating strong depth",
  "final_score":   7.973,
  "final_rank":    1,
  "score_breakdown": {
    "sharpness":    {"raw": 7.43, "weight": 0.19, "effective_weight": 0.19, "contribution": 1.412, "source": "deterministic"},
    "exposure":     {"raw": 6.18, "weight": 0.10, "effective_weight": 0.10, "contribution": 0.618, "source": "deterministic"},
    "expression":   {"raw": 8,   "weight": 0.31, "effective_weight": 0.31, "contribution": 2.48,  "source": "gemini"},
    "composition":  {"raw": 6,   "weight": 0.15, "effective_weight": 0.15, "contribution": 0.90,  "source": "gemini"},
    "subject_focus":{"raw": 9,   "weight": 0.25, "effective_weight": 0.25, "contribution": 2.25,  "source": "gemini"}
  }
}
```

### 5.4 Top-Level Output

```json
{
  "mode":          "set",
  "profile":       "family",
  "weights":       {"sharpness": 0.15, "...": "..."},
  "total_photos":  24,
  "scored_photos": 23,
  "ranked":        [/* array of per-photo objects, sorted by final_rank */],
  "left_out":      [{"photo_id": "IMG_4830.jpg", "reason": "unreadable"}]
}
```

---

## 6. FastAPI API Contract (Phase 2)

**Local port:** `8007`
**Production base URL:** `https://photorank.job-joseph.com` (Cloudflare Tunnel)
**Auth:** Cloudflare Access — live; email OTP, 24h session, enforced at the edge
across the whole domain incl. `/rank` (no app code; see ROADMAP Phase 4)

### 6.1 POST /rank

Rank a batch of photos.

**Request** — `multipart/form-data`:

| Field | Type | Required | Notes |
|---|---|---|---|
| `files` | file[] | Yes | 2–20 images in accepted formats |
| `profile` | string | No | `family` (default), `portrait`, `event`, `travel`, or `custom` |
| `mode` | string | No | `burst` or `set`. When omitted, auto-detected from capture times |
| `weights` | string (JSON) | If `custom` | JSON object with all six axes summing to 1.0 |
| `capture_times` | string (JSON) | No | `{"<filename>": "YYYY:MM:DD HH:MM:SS"}`: each photo's EXIF `DateTimeOriginal`, keyed by its upload filename. The PWA reads it before compression strips EXIF. |
| `orientations` | string (JSON) | No | `{"<filename>": 6}`: the EXIF Orientation (1–8) of a photo uploaded with its metadata stripped. Ingest turns that photo's pixels upright before scoring, ignoring any orientation left in the file, so it is never turned twice. Other values and malformed JSON are ignored. Never logged, returned or stored. These two fields are the only EXIF values ever sent. |

**Auto-detection rule (when `mode` is omitted):** If ≤6 photos are uploaded and
all their capture times are within 10 seconds of each other, burst mode is used.
Otherwise set mode. A photo's capture time is its entry in `capture_times`, else
the `DateTimeOriginal` in its own EXIF (Exif IFD, 0x8769; for uploads of original
files). Falls back to set mode if any time is absent or unparseable, and a
malformed `capture_times` field is ignored. Capture times are never logged,
returned or stored.

**Response 200** — application/json:

The full ranker output (see Section 5.4). All uploaded files are deleted
before the response is returned, regardless of success or failure.

**`photo_id`** is each upload's filename **exactly as sent**: same case, no
extension added or changed (`1000330417.JPG` and a bare `1000330417` come back
as is). Only two cases change: a missing filename becomes `image.jpg`, and a
repeated name gets `_N` before its extension, using the lowest `N` not already
taken in the batch (`a.jpg`, `a.jpg` → `a.jpg`, `a_1.jpg`). The PWA finds each
result's preview by `photo_id`, so this is a contract (`api/main.py:_photo_ids`).

**`left_out`**: every uploaded photo comes back **exactly once**, in `ranked` or
in `left_out` (in upload order), so the app can name it. Each entry is
`{"photo_id", "reason"}`, where `reason` is:

| `reason` | Meaning |
|---|---|
| `unreadable` | Ingest couldn't decode it. |
| `unscorable` | Scoring raised on it. |

Nothing is left out for blur: neither mode has a blur gate (§3.1).
(`api/main.py:_left_out`. A 5-photo burst once came back as 2 ranked photos
and a bare count, so the app could not say which 3 were dropped.)

**Error responses:**

| Status | Condition |
|---|---|
| 422 | Fewer than 2 or more than 20 images; invalid profile or mode; malformed or invalid weights; no image could be scored (all corrupt/unreadable) |
| 500 | Gemini API key not set; Gemini returned no scoreable results |
| 502 | Gemini API failure after retries |

Every 4xx/5xx on `/rank` logs its status and reason to journald (counts,
profile, mode, blur numbers only — never image content). All errors return
structured JSON: `{"detail": "<message>"}`. Raw stack traces are never exposed
to the client.

**Note:** soft photos are never a 422 and never dropped. With no blur gate,
every readable photo is scored and ranked (§3.1).

**Cleanup guarantee:** Two nested `try/finally` blocks guarantee both the upload
directory and the ingest temp directory are deleted even when scoring fails
mid-flight.

### 6.2 GET /health

```json
{"status": "ok", "version": "1.0", "gemini_key_set": true}
```

Returns 200 if the service is up. `gemini_key_set` reflects whether
`GEMINI_API_KEY` is set — does not validate the key.

### 6.3 Full shoot: `/shoot/...` (v2 Phase B)

The full contract is `docs/V2-PLAN.md` §10; the router is `api/shoot.py`.
Step B1 serves three routes (B3 adds `/photos` and `/final`):

| Route | Does | Returns |
|---|---|---|
| `POST /shoot/{shoot_id}/sets/{set_id}` | Stores one set's 1–20 shrunk copies, then scores them where they are: face signals and one Gemini call, `SHOOT_WEIGHTS` (V2-PLAN §10.2). | The set's ranked photos with breakdowns, its `top3`, the weights and Gemini's latency. |
| `DELETE /shoot/{shoot_id}` | Deletes everything stored for the shoot. Writes to it are refused (410) for an hour after. | 204, also when nothing was stored. |
| `GET /shoot/limits` | Nothing (no side effects). The phone's pre-flight check and sign-in probe. | The limits below and `sweep_ok`. |

- **IDs:** `shoot_id` is 32 lowercase hex characters (random, from the phone); `set_id` is `s` and 2–3 digits; each file part's filename is its `photo_id`, at most 255 bytes, no `/` or NUL, unique in the request.
- **Uploads:** multipart, field `files` only; any other field is a 422. Each file must be a shrunk copy (`api/shrunk_jpeg.py`): at most 1.5 MiB, 1,470,000–1,530,000 pixels, and only the JPEG segments a decoder needs, with nothing after the image (no EXIF, XMP, ICC, IPTC, comments or JFIF thumbnail). One bad file fails the request (422 `not_shrunk`, `photo_ids` naming them) and nothing is stored. Over 32 MB is a 413.
- **Time:** 85 s per request; each Gemini attempt times out at 45 s, and a retry runs only if a full attempt still fits.
- **Errors:** `{"detail": {"code", "message"}}`: `bad_request`, `not_shrunk` (422); `too_large` (413); `deleted` (410); `config`, `internal`, `delete_failed` (500); `gemini_failed` (502); `sweep_failed` (503); `deadline` (504); `store_full` (507).
- **Every response** has `Cache-Control: no-store`. Logs carry status, code, counts and timings only.

---

## 7. Image Handling Rules

These rules apply in every phase and cannot be relaxed:

1. **No persistence.** Images may only exist on disk during the scoring
   pipeline. Delete immediately after use — before the response is sent.
   **Except Full shoot's shrunk copies** (§6.3; CLAUDE.md privacy rule 6):
   the phone's 1.5 MP JPEGs, which carry no metadata, kept in
   `/var/lib/photorank/shoots/` (directories 0700, files 0600, named by a
   hash of their IDs, never a filename) until `DELETE /shoot/{id}` or the
   hourly sweep at 6 days 22 hours (`deploy/README.md`). Nothing else is
   stored with them, and no endpoint returns them.
2. **No logging of image content.** Do not log filenames, file sizes, EXIF
   data, or any metadata that could identify a photo or its subject.
3. **No caching.** Do not cache image data, scores, or any derivative in
   a database, file system, or in-memory store between requests. The only
   exception is Full shoot's shrunk copies (rule 1). Scores, notes and
   results are never stored, there or anywhere.
4. **Temp directory only.** In Phase 2+, uploaded files go to a
   `tempfile.mkdtemp()` directory, not the project tree. The service has a
   private `/tmp` (`PrivateTmp=true`), which no other service can see and
   systemd empties whenever it stops.
5. **EXIF stripping.** Strip EXIF before sending to Gemini. Phone photos
   contain GPS coordinates; they must never leave the device.

---

## 8. Environment Variables

| Variable | Required | Notes |
|---|---|---|
| `GEMINI_API_KEY`  | Yes | Gemini API key |
| `GEMINI_MODEL`    | No  | Model name (default: `gemini-3.8-flash`) |
| `GEMINI_THINKING_LEVEL` | No | Thinking level for scoring calls (default: `low`; see §4) |
| `MAX_CONCURRENCY` | No  | Max concurrent Gemini batch calls (default: `4`; see §4) |
| `STATE_DIRECTORY` | Set by systemd | `StateDirectory=photorank` sets it to `/var/lib/photorank`; Full shoot's store is its `shoots/` subdirectory (§6.3). Never set it by hand. |
| `PHOTORANK_SHOOT_STORE` | No | Overrides the store's directory, for tests and a test instance. Its parent must exist. |

Loaded via `python-dotenv` from `.env` in the project root. Never hardcoded,
never committed. `.env` is in `.gitignore`.

---

## 9. Frontend PWA (Phase 3)

**Location:** `frontend/`
**Stack:** React 18 + Vite, plain CSS (no UI framework). Mobile-first, 390px base.
**Build:** `npm run build` → `frontend/dist`. Dev: `npm run dev`.
**API base:** `VITE_API_BASE` env var, default `https://photorank.job-joseph.com`.

### 9.1 Screens

A single state machine (`src/App.jsx`): `upload → loading → results`, plus a
graceful `error` state.

1. **Upload** — tagline, drag/drop or tap picker, file-count validation
   (2–20, inline error), profile selector (`family` / `portrait` / `travel` /
   `event`), primary "Rank N photos" action.
2. **Loading** — animated stage progress mirroring the backend pipeline
   (`Decoding photos` → `Detecting subjects` → `Scoring axes` → `Ranking`).
   Because `/rank` is a single blocking call, the bar eases toward ~92% while
   in flight and completes when the response lands. `Scoring axes` (Gemini) is
   omitted when ≤6 files are selected — a cosmetic burst guess; the server
   still makes the authoritative burst/set decision. Subtitle: "Scoring via
   PhotoRank AI".
3. **Results** — hero №1 card (photo, `final_score`, profile, `notes` in
   quotes) and runners-up cards that expand to the full score breakdown.

### 9.2 Request

`POST {API_BASE}/rank`, `multipart/form-data`:
- `files` — the compressed images (field name exactly `files`).
- `profile` — the selected profile id.
- `mode` is **omitted** so the server auto-detects (Section 0).
- `capture_times` — `{upload name: "YYYY:MM:DD HH:MM:SS"}`, only for photos that
  have one; the field is left out when none do. `src/lib/captureTime.js` reads
  EXIF `DateTimeOriginal` (tag 0x9003, via the Exif-IFD pointer 0x8769) from the
  first 128 KB of the **original** file, before compression strips EXIF. It reads
  no other tag and never follows the GPS pointer. JPEG only: HEIC and anything
  unreadable send no time, so the server falls back to set mode.
- `orientations` — `{upload name: 2–8}`, only for photos uploaded with their
  metadata stripped (§9.3) whose EXIF Orientation (tag 0x0112, IFD0, read by
  the same reader) is not 1. A compressed photo never sends it: the browser
  applies the orientation when decoding, so it is upright already. Left out
  when empty.

### 9.3 Client-side compression

Each image is downscaled to ≤ ~1.5 MP (`COMPRESS_MAX_PIXELS = 1_500_000`) and
re-encoded as JPEG at quality 0.85 via `<canvas>`. Each file is **uploaded under
its original filename** (case and extension unchanged), made unique first by
the same `_N` rule as §6.1 (`src/lib/uploadNames.js`), so the server never
renames it and the response `photo_id` maps back to the local preview. The same
compressed blob is both uploaded and shown on screen, so the user sees exactly
what was scored. HEIC is converted in the process (it is otherwise unrenderable
in most browsers). Decoding uses `createImageBitmap`, and an `<img>` if that
rejects (Android Chrome has rejected camera JPEGs it displays fine). The
original is **never** uploaded as-is. If the photo can't be re-encoded:

- **JPEG:** every metadata segment is cut out of its bytes, without decoding
  (`src/lib/stripJpeg.js`), and that is uploaded and previewed. It keeps only
  SOI, SOFn, DHT, DAC, DQT, DRI, DNL, SOS with its entropy-coded data, EOI, and
  a standard 12-byte Adobe APP14 (colour transform). Everything else goes:
  every other APPn (JFIF, EXIF and XMP, ICC and MPF, IPTC, …), COM, unknown
  markers, and all bytes after the first EOI (gain maps, Motion Photo
  trailers). The pixels are unchanged. The EXIF orientation goes with the
  rest, so the app sends it in `orientations` (§9.2) and the server turns the
  photo upright before scoring. The preview is the original, which the phone
  shows upright.
- **Anything else** (e.g. a HEIC the browser can't decode, or a file the
  browser can't read at all) is not uploaded. The results screen names it:
  "Couldn't prepare IMG_0042.HEIC for upload, so it wasn't ranked." If fewer
  than 2 photos are left, nothing is sent and the error screen names them.

**Details line.** Under that notice, and under the error screen's message, a
collapsible "Details" line (closed by default; `components/PrepDetails.jsx`)
shows for each photo that couldn't be prepared: its MIME type and size, and
every stage that failed, in order, with the browser's own error
(`name: message`) or the stripper's reason. Stages: "Read capture time (first
128 KB)" (only if that read failed), "Decode (createImageBitmap)", "Decode
(<img>)", "Resize and re-encode (canvas)", "Read the file", "Strip metadata"
(e.g. "not a JPEG: the file starts like HEIC/HEIF (brand heic)", "no
end-of-image marker (file truncated?)"). Then one line for the browser: its
name and major version, the OS family and `navigator.deviceMemory`. It exists
so a failure seen only on a phone can be read off its screen, without USB
debugging. It stays on the phone: never sent, logged or stored (it is in
memory only, so a result restored from sessionStorage has none).

The capture time is read from the original before any of this. A card whose
image won't load shows the gradient placeholder.

### 9.4 Score breakdown rendering (the transparency contract)

The breakdown is rendered **dynamically from the response `score_breakdown`** —
never hardcoded — so both modes work (set mode: 6 axes, including zero-weight
`camera_engagement`; burst mode: `face_sharpness` / `sharpness` /
`face_exposure` / `exposure`).

Per row:
- **Bar width = contribution.** Scaled so the heaviest axis at a perfect 10
  (`maxContrib = max(weight) × 10`) fills the track:
  `widthPct = contribution / maxContrib × 100`.
- **Dashed cap = the axis's own maximum** on the same scale:
  `capPct = (weight × 10) / maxContrib × 100`.
- The explicit math is shown: `raw × weight = contribution`
  (e.g. `9.0 × 0.15 = 1.35`), using `effective_weight` so the identity holds.
- Legend: "Bar width = weight × raw score · Dashed = axis max".
- Gemini-sourced axes are tinted with the accent colour; zero-weight axes are
  shown muted (scored but not counted for this profile).

Burst mode has no `notes`. Each photo without one gets a note that compares
it with the others in the result (`src/lib/notes.js`), using raw values at the
one decimal the breakdown shows, so every note is true for its photo:

- №1: the axis it leads by the most (weight × margin) — "Sharpest face in this
  set." If it only ties, "Joint …"; if it leads none, "Best combined score in
  this set." With photos left out (unreadable or unscorable; set mode's blur
  gate too), "in this set" becomes "of the N ranked".
- Every other photo, against №1: the axis where it loses the most weighted
  points, and the one where it gains the most, if any — "Sharper overall than
  №1, but softer face." / "Softer face than №1." / "Level with №1 on every
  measure."

Only №1 is ever called the best at anything.

### 9.4a Photos left out

The results screen shows every photo the user picked: ranked as a card, or
named as left out (`src/lib/leftOut.js`). Left out are: photos the phone
couldn't prepare (never sent, §9.3), the server's `left_out` (§6.1), and, as a
safety net, any uploaded name the server returned in neither list ("Not
returned by the server"). They are named in a notice at the top ("The server
couldn't read a.jpg.") and listed under **Left out** after the runners-up,
each with its photo and reason ("The server couldn't read this photo."). Results
saved before 2026-11-27 may still carry `blurry` entries; the app still words
those ("Too blurry to rank: blur check 42, needs 100."). The header count is
ranked + left out, so it always matches
what is on screen. The app stores the names it uploaded with the result, so
this survives a restore. Burst results say "Burst" / "Burst mode", never a
profile (burst mode uses none).

### 9.4b Burst results and the full-screen viewer

**Burst line.** A burst result shows one line where the profile switcher would
be: "Burst: near-identical shots ranked on sharpness and exposure only." The
switcher stays hidden. A runner-up with `softer_than_top` shows "Noticeably
softer than №1" under its note.

**Viewer** (`src/components/PhotoViewer.jsx`). Tapping №1's photo, or any
runner-up or left-out thumbnail, opens it full screen:
- **Gestures:** pinch to zoom (up to 5×), drag to pan when zoomed, double-tap
  to zoom. Swipe left and right through every photo in rank order (left-out
  last). Swipe down or × closes.
- **Overlay:** "№2 · 7.8/10" (or "Left out"), the note or reason, the photo
  name, and "2 / 5". A softer frame also shows its flag.
- **Keyboard and focus:** Escape closes; ← and → navigate; ‹ and › buttons do
  the same. It is a modal dialog: focus moves to × and returns to the opener
  on close.
- **Image source:** each slide shows the **original** file when the app still
  holds it (full resolution, for judging focus), through an object URL made
  for that slide and revoked when it changes. Only one is decoded at a time.
  It falls back to the compressed preview if the original can't be displayed.
  The originals live in memory only and never leave the phone.
- **Restored results:** a result restored from sessionStorage has no photos.
  Nothing on it opens the viewer.

### 9.5 Error handling

`src/api.js` maps HTTP status to user-facing copy — raw server detail and
stack traces are never surfaced:

| Condition | Shown to user |
|---|---|
| `navigator.onLine === false` at submit | "You're offline. Connect to the internet to score your photos." |
| 422 | "Those photos couldn't be accepted. Use 2–20 images in JPEG, PNG, WebP, or HEIC." |
| 500 | "Scoring is temporarily unavailable. Please try again in a moment." |
| 502 | "The scoring engine didn't respond. Please try again in a moment." |
| network / parse / empty `ranked` | Generic "please try again" message |
| every photo that couldn't be prepared failed with `NotReadableError` (nothing sent) | "Android lost access to these photos — pick them again." The button, "Pick photos again", opens the photo picker, and the new pick opens on the upload screen. |

### 9.6 PWA requirements

- `public/manifest.webmanifest` — name, `theme_color`/`background_color`
  `#f6f4ef`, 192 & 512 icons (`any maskable`), `display: standalone`.
- **Installable behind Cloudflare Access:** the manifest link must be
  `<link rel="manifest" href="/manifest.webmanifest" crossorigin="use-credentials">`.
  Browsers fetch a manifest without cookies by default, so Access answers with
  its login page and Chrome reports "This app cannot be installed" with a
  generic letter icon. `sw.js` (same-origin), the favicon and the installer's
  icon download already carry the cookie. Access itself stays as it is: no
  path is exempted. Test: `tests/test_pwa_install.py`.
- `public/sw.js` — caches the app shell (HTML, hashed assets, icons, fonts)
  so the **upload screen works offline**; an offline banner and the offline
  error state prompt the user to connect to score. **The `/rank` API is never
  cached** (the SW bypasses the `job-joseph.com` host and all non-GET requests).
  On any host it never handles an API path (`/rank`, `/health`, `/robots.txt`,
  `/shoot/…`), even opened as a page, and it saves a navigation as the
  offline shell only if it is a 200 HTML page.
- **Updates:** the API serves every static file outside `assets/` (`index.html`,
  `sw.js`, manifest, icons) with `Cache-Control: no-cache`, so a new build
  reaches an installed PWA on its next online launch. `assets/` files are
  content-hashed and need no header.
- Add-to-Home-Screen prompt is offered after the first successful ranking
  (`beforeinstallprompt` on Chrome/Android; a manual hint on iOS Safari).

**New deploys reach an open app.** Android keeps an installed PWA alive in
memory, so reopening it does not reload the page, and the no-cache shell never
gets fetched. When the app comes to the front, and whenever it returns to the
upload screen, it fetches `/` (`cache: "no-store"`) and checks that the shell
still loads the same `/assets/index-<hash>.js` as the running page
(`src/lib/freshness.js`). If not, it reloads, but only on the upload screen with
no photos picked; on a result it waits for "New batch". Anything it can't read
(offline, an Access login redirect) never triggers a reload. The service worker
passes every `no-store` request straight to the network, so it can never
answer this check from its cached shell.

### 9.7 Client-side privacy

Previews are in-memory object URLs, revoked on reset. No history, no accounts,
no persistence — consistent with the Section 7 image-handling rules.
**Except Full shoot** (§9.8): its shrunk copies are kept in IndexedDB for up
to 7 days (CLAUDE.md privacy rule 6).

### 9.8 Full shoot on the phone (v2 Phase B, step B2a)

The full design is `docs/V2-PLAN.md` §9; this is the contract the phone keeps.

- **Pick:** 2–300 JPEGs (JPEG by type, or by `.jpg`/`.jpeg` when the picker
  gives no type), in as many picks as needed, **each prepared before the
  picker opens again**: preparing starts on the first pick (at least 2
  JPEGs), and the sets screen offers "Add more photos" for the next, which is
  prepared at once and regroups the shoot. Photos still to prepare are never
  held across a visit to the picker (a second pick can make Android take
  back the first; LEARNINGS 2026-12-03). A repeat, by `(name, size)`
  (`lib/shoot.js:fileKey`; not `lastModified`, which Android's picker can
  change from pick to pick), is skipped; a non-JPEG is listed as left out.
  Upload names come from `lib/uploadNames.js` and never change once given.
  Android's picker takes at most 100 a pick (`SHOOT.PICK_MAX`): the pick and
  re-pick screens say "Up to 100 at a time; add more after."
- **Room:** before preparing a pick, `navigator.storage.estimate()` must show
  300 KB a new photo plus 20 times the largest original free; then
  `navigator.storage.persist()` is asked for (a refusal goes to Details), and
  again on "Add more photos" and "Continue preparing". Debug shows Chrome's own state,
  `navigator.storage.persisted()`, read when the screen opens.
- **Prepare** (`lib/shootPrepare.js`), one photo at a time, each stored before
  the next: the first 128 KB gives `DateTimeOriginal`, `SubSecTimeOriginal`,
  `Orientation` and the SOF frame size, nothing else (an SOF past 128 KB is
  found by reading only segment markers and lengths); a frame over 200 MP is
  never decoded ("Too large to prepare on this phone"); any other known frame
  decodes straight to its 1.5 MP size (`createImageBitmap` resize, upright),
  and only if that fails, up to 50 MP, a full decode, then an `<img>`; no
  frame size, a full decode. If the page goes hidden during a run, the run
  waits after the photo in progress and, once the page is visible again,
  checks which photos it can still read (below) and carries on; the
  preparing screen says "Stay on this screen; if you leave, you may need to
  pick the photos again to continue." The wake lock is taken again after
  any drop. The canvas is
  `round(w·s) × round(h·s)` with `s = √(1,500,000 / (w·h))`, smoothing
  "high", JPEG quality 0.85, then `stripJpegMetadata()`, then the Pi's own
  allowlist (`lib/shrunkCheck.js`, identical reasons to `api/shrunk_jpeg.py`).
  A copy that fails is never stored. A `NotReadableError` means Android took
  back access. After one, and back on screen, the run reads one byte of each
  photo still to prepare (`lib/shootPrepare.js:readableFiles`, 8 at a time,
  3 s each), drops those it can't read (and a photo whose read just failed,
  whatever its byte says) and carries on with the rest; it asks for the
  dropped ones at the end.
- **Re-pick** (after a kill, lost access, or photos not picked again): the
  screen shows how many are prepared and why it stopped; a pick is matched
  by `(name, size)` and the screen says how many it matched, how many are
  ready and how many still to prepare weren't picked; nothing starts until
  "Continue preparing", the only way on while photos are ready (no picker).
  Photos in the pick that aren't in the shoot are offered ("Add the 16 new
  photos to this shoot?") and join it, as a pick would, if accepted.
  The shoot's `stats` keep, for the Debug section only, how many photos each
  pick added (`picks`), each re-pick's counts (`repicks`: picked, matched,
  how many came back with a new date, not in the shoot, added), each stop
  (`stops`: photos prepared, on screen or in the background, whether Chrome
  discarded the page) and each access check (`access_lost`: photos prepared,
  `left` or `read`, whether the window lost focus first, and for each pick
  how long ago it was made and how many of its photos still to prepare could
  be read; no names). Shoots saved by PR #34 also hold `paused`, which
  nothing reads; older shoots lack `picks`. Where the page last was during a run is one word and
  a time in `localStorage` (`photorank_shoot_seen`, `lib/lastSeen.js`),
  nothing about any photo.
- **Stored** (IndexedDB `photorank-shoot` v1): `shoot`/"current" (the record,
  `lib/shoot.js`) and `photos` keyed by upload name: the shrunk JPEG, a 320 px
  thumbnail, width, height, bytes, `captured_at_ms`, `time_source`, `dhash`,
  `hist`, the segment summary, the decoder and the prepare time. Nothing else:
  no other EXIF value and no original.
- **Group:** `lib/group.js` on the stored features, after every photo of
  each pick is prepared (the whole shoot again after each); sets are `s01`,
  `s02`, ... in shooting order.
- **Versions:** a stored shoot whose `format_version` or `grouping_version`
  differs from the build's is never read: "This shoot was saved by an older
  (newer) version · Start new" deletes it.
- **Lifetime:** cleared once `created_at` is 7 days old, checked at launch and
  on the upload screen; New shoot deletes it at once.
- **Nothing is sent** in B2a: no request but the app's own files
  (`tests/test_full_shoot_e2e.py`).
