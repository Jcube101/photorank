# PhotoRank v2 — "Full shoot" Mode (Archetype 2)

**Status:** Phase A done, gate passed 2026-11-26 (§11.1). Phase B specified 2026-11-29 (§9–§11); none of it is built yet.
**Author context:** Builds on CLAUDE.md, SPECS.md, ROADMAP.md, LEARNINGS.md as of 2026-10-03. The Phase B rewrite (§9–§11) builds on them as of 2026-11-29.
**Reference shoot:** Wat Arun, 187 JPGs, about 12 MB each, Sony A7 III, 85mm f/1.4, one subject.

**Decisions, 2026-11-29** (the owner's Phase B spec, for a single user):
- **One Phase B.** The old Phase B and C are merged and rewritten: §9 is the design, §10 the API, §11.2 the build steps (B0–B6). The old text is in Appendix A.
- **A shortlist across the whole shoot.** A full shoot (about 20–300 photos, up to about 40 sets) becomes one ordered list. A dial cuts it at 5, 10 or 20 (default 10), and the shortlisted originals download to the phone as a zip. See §9.
- **Two rounds.** The set round scores each set, one synchronous request per set. The final round ranks a pool of each set's top 2 (at most 60) in one Gemini call. A shoot of 40 photos or fewer skips the set round. See §9.3.
- **The Pi keeps shrunk copies for 7 days, and the phone keeps the shoot for 7 days.** The Pi's copies are 1.5 MP, with no metadata and never originals; an hourly systemd timer deletes them at 6 days 22 hours, so none is on disk at 7 days (B1). The phone keeps the shrunk copies, the results and the shortlisted originals. A shoot can then be reopened within the week without uploading anything again. "New shoot" deletes both at once. This changes the privacy rules; see §9.4, §9.5 and §9.8. (Phone retention changed from 24 h in the PR #27 review.)
- **Out of scope:** HEIC, merge and split, profiles in shoot mode, and the rest of §9.11.

**Decisions, 2026-11-26** (from the Phase A evaluation on Wat Arun; each is also
marked where it applies):
- **Q19:** the A7 III writes no `SubSecTimeOriginal`. Capture times have 1 s resolution, and ties keep filename order. See §14.
- **Q6:** forced spread is **off** in shoot mode. See §6.2 and §14.
- **V2-REVIEW J9:** score **one set per synchronous request**, not through the jobs API. Built into §10; the jobs API is in Appendix A.9.
- **Results UI:** each set shows its **top 3** for the user to choose from, not one winner. See §9.6.
- **Phase A gate passed**, with the shoot-mode defaults set from the evaluation: `T_SOFT` 15 s, `H_LOW` 10, `C_LOW` 0.15 (`GROUPING_VERSION` 2); `SHOOT_WEIGHTS` face_sharpness 0.1, expression / subject_focus / composition 0.3 each; forced spread off. See §11.1.

---

## 1. Summary

Full shoot mode turns one long, ordered shoot (about 20–300 photos) into a
post-ready **shortlist**: about 10 photos, ranked across the whole shoot, each
with the reason it ranked where it did. The originals download to the phone as
a zip, in minutes.

The core idea in one paragraph: the phone reads each photo's capture time from
the original, shrinks it to a fixed 1.5 MP, and computes two small visual
fingerprints (a 64-bit difference hash and a colour histogram). From those it
finds **set boundaries between adjacent frames**. This is a linear pass, not
clustering. It then uploads **one set per request**, three at a time. The Pi
scores each set with **both** face-region sharpness and one Gemini call (the
**set round**, as in Phase A), and keeps the shrunk copies for up to 7 days.
The phone keeps the shoot for 7 days too, so it can be reopened within the
week.
The phone then sends a pool of each set's top 2 photos, by ID only, for one
more Gemini call that orders them by how worth posting each one is (the
**final round**). The user cuts the list with a dial, adjusts it with stars,
and downloads the originals, which never leave the phone. A shoot of 40 photos
or fewer skips the set round.

The v1 flow (Quick pick: `POST /rank`, 2–20 photos) is **not changed** in any
way.

---

## 2. What the reference shoot tells us

| Observation | Design consequence |
|---|---|
| Files are already in shooting order (DSC numbers). Sets are contiguous and never revisited. | Grouping is **boundary detection between neighbours** (N−1 decisions), not clustering. O(N), explainable, and every mistake is a single merge or split. |
| About 15–25 sets of 5–15 photos. *Labelled: 36 sets of 2–13 (median 5); the engine finds 35.* | One Gemini call per set fits easily: about 35 calls per shoot. Each set's top 2 make a 70-photo pool, which the final round's cap cuts to 60 (§9.3). |
| 85mm f/1.4, shallow depth of field. | (a) **Face-region sharpness** is a real differentiator (a missed-focus eye). (b) **Full-image sharpness is misleading**: most of each frame is intentionally out of focus, so full-image Laplacian is low on perfectly good frames. The v1 blur gate (full-image `blur_raw < 100`) would wrongly drop sharp portraits. See §6.3. |
| About 12 MB per file, 187 files. | Raw is about 2.2 GB, which can't be uploaded or held in memory. At 1.5 MP and JPEG quality 85, a file is about 230 KB (largest 570 KB; measured with OpenCV on every fifth photo, 2026-11-29), about 45 MB for the shoot; the earlier estimate was 300–500 KB, about 70 MB. Compression must be sequential and release memory each time. |
| One subject. | `subject_2_expression` will be `null`. `expression = subject_1_expression`. The two-subject logic stays in place but goes unused. |

---

## 3. Goals and non-goals

**Goals** (rewritten for Phase B, 2026-11-29)
1. A separate "Full shoot" mode on the upload screen. Quick pick (v1) stays as it is.
2. Capture time read on the phone from the original file, before compression.
3. Boundary detection on the phone, from time gap plus cheap visual similarity. No embeddings, no CLIP.
4. Every set scored with **both** face-region sharpness and Gemini, at any set size (the set round).
5. One ordered shortlist across the shoot (the final round), cut by a dial, with a reason shown for every photo.
6. One set per synchronous request. No request near Cloudflare's 100 s limit.
7. The shortlisted originals downloaded to the phone as a zip, in rank order. Originals never leave the phone.
8. A run survives Android killing the app, an expired Cloudflare Access session, and a deploy.

**Non-goals (v2)**
- Clustering of out-of-order or multi-day libraries. Sets are assumed contiguous.
- Embeddings, CLIP, or any server-side similarity model.
- Accounts, server-side history, cross-device sync, or other users.
- Uploading original-resolution files.
- Changing v1 profiles, `POST /rank`, or the v1 results screen.
- Everything listed in §9.11.

---

## 4. End-to-end flow

Phase B's flow. Each step's contract is in §9.2; the old jobs-API flow is in
Appendix A.4.

```
PHONE                                                     PI (FastAPI :8007)
─────                                                     ──────────────────
1. "Full shoot": pick photos (a second pick adds more)
2. For each photo, ONE AT A TIME:
     a. read capture time + frame size from the first 128 KB
     b. decode → canvas at a fixed 1.5 MP → JPEG (no metadata)
     c. from the same canvas: dHash64 + HSV histogram + thumbnail
     d. store it all on the phone (IndexedDB), free memory
3. Boundary detection → sets (instant, on the phone)
4. Set round (more than 40 photos), 3 requests at a time:
   POST /shoot/{s}/sets/{set}  one set's JPEGs ─────────►  validate → store (/var/lib/photorank)
                                                            face scores + 1 Gemini call
                               ◄─────────────────────────  every photo's scores, top 3
   (40 or fewer: POST /shoot/{s}/photos, store only)
5. Pool: each set's top 2, at most 60
   POST /shoot/{s}/final  photo IDs only ───────────────►  1 Gemini call over the stored copies
                               ◄─────────────────────────  ordered list + a reason each
6. Review: dial 5 / 10 / 20, stars, each set's top 3
7. Zip of the shortlisted originals, built on the phone
8. "New shoot": DELETE /shoot/{s} ──────────────────────►  delete the copies (else the timer, 7 days)
```

Boundary detection runs on the phone, not the Pi. Reasons:
- The phone already has everything it needs: the original EXIF (which the Pi never sees, because canvas compression strips it) and the decoded bitmap (so the fingerprints cost almost nothing).
- Sets exist **before** upload, so each request carries exactly one whole set and is scored at once.
- The Pi only needs photo IDs and set membership. Capture times and fingerprints never leave the phone.

A Python reference version of the same algorithm (`core/group.py`) exists for
the CLI and the evaluation harness (§12). The two implementations are kept in
sync with a shared golden-fixture test (§7.6), the same way
`PROFILE_WEIGHTS` is mirrored today.

---

## 5. Phone-side ingest

### 5.1 EXIF capture time (before compression)

Canvas re-encoding strips EXIF, so time has to be read from the original
`File` first.

- Read only `file.slice(0, 131072)`. For JPEG, APP1/EXIF sits at the start of the file. This avoids pulling 10 MB into memory just for metadata.
- Tags used:
  - `DateTimeOriginal` (0x9003): 1-second resolution.
  - `SubSecTimeOriginal` (0x9291): sub-second part, if present. Needed to order frames shot in continuous drive.
  - `OffsetTimeOriginal` (0x9011): read but not needed. Only deltas between frames matter.
- Parser: a small hand-written APP1/TIFF IFD reader (about 100 lines), or `exifr`'s lite build with `pick` limited to these tags. **Recommendation:** use `exifr` lite. It also handles HEIC for phone-camera users. Decide during build (Open question Q9). **Decided (v1, 2026-11-27):** the hand-written reader, `src/lib/captureTime.js`, JPEG only. Phase B adds `SubSecTimeOriginal` and the frame size to it (§9.2). HEIC is out of scope (§9.11).
- **GPS and every other tag are never read or stored.**
- Fallback chain, recorded per photo as `time_source`:
  1. `exif_subsec`: DateTimeOriginal plus SubSec
  2. `exif`: DateTimeOriginal only (ties broken by filename)
  3. `file_mtime`: `file.lastModified` (unreliable after transfer; flagged in the UI)
  4. `none`: grouping falls back to visual-only (§7.4)
- **Ordering:** sort by `(captured_at_ms, filename)`. Filename alone is not enough because DSC counters wrap from 09999 to 00001. Time is primary.

### 5.2 Sequential compression

The existing `compressAll()` is already sequential. Full shoot mode reuses
`compressImage()` with these additions (§9.2 step 2 is the Phase B contract):

- **A fixed 1.5 MP**, scaled up or down, so every photo in a shoot is scored at one resolution. Quick pick only scales down. No stripped-original fallback (§9.2).
- Strictly one file in flight. `await` each one, call `bitmap.close()`, and set `canvas.width = canvas.height = 0` after `toBlob` so the GPU backing store is released.
- Where supported, use `createImageBitmap(file, { resizeWidth, resizeHeight, resizeQuality: "high" })` to decode straight to target size. This avoids a 24 MP (about 96 MB RGBA) intermediate. Feature-detect it and fall back to the current path.
- Compute fingerprints (§7.2) from the **same** canvas before releasing it, using a 64×64 downscale. This adds no extra decode.
- Write each result to IndexedDB immediately (§9.5), so progress survives a kill partway through.
- Show progress as "Preparing 37 / 187". Keep the screen on with the Screen Wake Lock API where available.
- **Resume after a kill partway through compression:** original `File` handles do not survive a process kill. On resume, the app asks for the photos again. It matches them by `(name, size)` (not `lastModified`, which Android's picker changes; LEARNINGS 2026-11-30) and only compresses the missing ones (§9.5).

### 5.3 Selection limits

- Full shoot accepts **2–300** files (proposed; Q2). Selection is **additive**: "Add more photos" appends and dedupes. This is a mitigation if a phone's picker caps a single selection (Q4; Android's does, at 100, 2026-12-02). Each pick is prepared before the next opens (§9.2, 2026-12-03).
- v1 keeps its 2–20 limit.

---

## 6. Scoring each group (server)

### 6.1 Pipeline per group

```
group files (tmp dir) → ingest() (cv2 re-encode, strips anything left)
  → compute_burst_scores() per photo     # sharpness, exposure, face_sharpness, face_exposure, raws
  → score_photos(group, batch_size=len(group), prompt=SHOOT)   # ONE Gemini call per group
  → merge → rank with SHOOT_WEIGHTS
  → store result in memory, DELETE group's files (try/finally)
```

This is the CLI's pipeline (`core/shoot.py`). In Phase B's set endpoint
(§10.2) the phone's upload is validated and stored, then scored in place:
there is no `ingest()` copy, and the stored copy is kept (§9.4) instead of
deleted.

- **Both** signal families run on every group of every size. There is no burst/set split inside full shoot mode.
- `compute_burst_scores()` already returns the full-image and face-region axes. Nothing new is needed here for Phase A.
- **Gemini batch = group.** `score_vision.BATCH_SIZE` (8) becomes a parameter. A group of up to `GEMINI_GROUP_MAX` (proposed 20) photos goes in one call, so `relative_rank` and the relative-scoring instruction compare frames **within one moment**. This is what Gemini is reliably good at, and it avoids comparing scores across batches. Groups larger than `MAX_GROUP` are split before upload (§7.3), so this cap is never exceeded.
- The CLI scores groups concurrently, capped by the existing `MAX_CONCURRENCY` (default 4). In Phase B each set is its own request, and the phone sends three at a time (§9.2).

### 6.2 Shoot-mode Gemini prompt

This is the same `_SYSTEM_PROMPT` contract with a short shoot-mode addendum. It never asks about sharpness or exposure.

> These photos are consecutive frames of a single set from one portrait
> shoot: the same subject, location and outfit. Rank them against each other.
> Focus on the differences that matter between frames of one set: expression,
> eyes, pose, hands, gaze, and framing.

**Open issue (Q6):** the current prompt forces spread ("at least one 8+, one
<5 per axis"). Inside a tight set this can invent differences. The evaluation
(§12.3) runs both variants. The default is chosen from the data, not assumed.

**DECIDED (2026-11-26):** forced spread is **off** in shoot mode. With the combined
weights, spread off scored top-1 46% (44–48%) and top-3 81% against 42% and 81%
with it on. Shipped the same day: shoot mode defaults to spread off, and
`--force-spread` adds it back. Set mode always forces spread.

### 6.3 Shoot weights

The new axis set is the six set-mode axes plus `face_sharpness`:

| Axis | Weight (initial) | **Chosen 2026-11-26** | Source | Rationale |
|---|---|---|---|---|
| `face_sharpness` | **0.30** | **0.10** | deterministic (face crop) | Missed focus at f/1.4 is the most common and most objective reject. |
| `expression` | **0.30** | **0.30** | gemini | Main human differentiator between frames of one set. |
| `subject_focus` | 0.10 | **0.30** | gemini | Pose/prominence varies a little within a set. |
| `composition` | 0.10 | **0.30** | gemini | Framing varies a little within a set. |
| `camera_engagement` | 0.10 | 0.00 | gemini | Gaze matters for a portrait set. Lower than `family` because looking away is sometimes the intended look. |
| `exposure` | 0.05 | 0.00 | deterministic | Nearly constant within a set. Kept for transparency. |
| `sharpness` | 0.05 | 0.00 | deterministic | Misleading at shallow depth of field (bokeh pulls it down). Kept low on purpose. |
| `face_exposure` | 0.00 | 0.00 | deterministic (face crop) | Returned and hidden by the existing zero-weight filter. Candidate for tuning. |

The initial column held **starting values** to be tuned against the answer key
(§12.3). The chosen column is the default since 2026-11-26. On Wat Arun every
sensible round weight set scored within Gemini's run-to-run range of the others.
This one is simple (four axes), keeps a small face-sharpness guard for shoots
where focus does miss, and scored within a point of the initial weights (top-1 44%
for both, top-3 79% against 80%; §11.1).
Zero-weight axes are still scored and returned; the UI hides them.
They live in `core/profiles.py:SHOOT_WEIGHTS`, validated to sum to 1.0, and are
mirrored in `frontend/src/config.js` for on-device re-ranking (the same pattern
as `PROFILE_WEIGHTS`). In Phase A–B full shoot mode does **not** use the v1
profile selector (Q5).

**Blur gate in full shoot mode: off.** The v1 gate uses full-image
`blur_raw`, which is low on good shallow-depth-of-field portraits, so it would
drop exactly the frames we want. Gemini cost for 180 photos is about 20 calls,
which is trivial. Every photo is scored. `blur_raw` and `face_blur_raw` are
still returned for diagnostics. A face-based gate can be revisited after the
evaluation.

**Face detection caveat:** the Haar frontal cascade misses profile and strong
three-quarter faces. In that case `face_detected: false` and the face axes fall
back to full-image values (existing behaviour), which are biased low at f/1.4.
The evaluation measures how often this happens on Wat Arun (§12.4). Eye-region
sharpness (Haar eye cascade inside the face crop) is a candidate for after Phase B (§11.3).

### 6.4 Failure semantics

- A group is **atomic**: it is either fully scored or `failed`. Default scores are never assigned (Development Rule 3).
- One failed group does **not** fail the shoot. Other groups proceed. The failed group shows "Couldn't score this set. Retry". Retry sends that set again from phone storage (§10.2). The final round waits for it, or for the user to leave it out (§9.3).
- This is a deliberate reading of SPECS §4.5 ("partial results are not acceptable"). The rule applies **per Gemini batch**, which is now per group. A failed group is never hidden or given filler scores (Q12).

---

## 7. Boundary detection

### 7.1 Model

Photos are sorted by capture time: `p[0] … p[N-1]`. For each adjacent pair
`(p[i], p[i+1])` we compute three distances and make one decision:
**boundary or not**. Groups are the runs between boundaries. Every boundary
records **why** it fired. This is shown in the UI, so the rule stays
transparent like the scores.

### 7.2 Features (computed on the phone from the compressed canvas)

| Feature | Computation | Range | Captures |
|---|---|---|---|
| `dt` | `t[i+1] − t[i]` in seconds (sub-second when available) | ≥ 0 | Pauses: re-posing, walking to a new spot |
| `dh` | Hamming distance of 64-bit **dHash**: grayscale → 9×8 → compare horizontal neighbours | 0–64 | Structure/framing change (pose, angle, crop) |
| `dc` | `1 − histogram_intersection` of L1-normalised **HSV histogram**, 8 H × 4 S × 4 V = 128 bins, from the 64×64 downscale | 0–1 | Colour/location change (temple wall → river → steps) |

Both visual features cost almost nothing next to the decode already being
done. Storage per photo: 8 bytes of hash plus 128 floats, stored as
`Uint8Array` quantised.

### 7.3 Decision rule (initial thresholds)

A small decision table is used instead of a weighted score, so each boundary
has a one-line reason a person can check:

| # | Condition | Decision | `reason` |
|---|---|---|---|
| 1 | `dt ≥ T_HARD` **and not** (`dh ≤ H_SAME` and `dc ≤ C_SAME`) | boundary | `time_gap` |
| 2 | `dt ≥ T_HARD` and `dh ≤ H_SAME` and `dc ≤ C_SAME` | no boundary | (long pause, same set resumed) |
| 3 | `T_SOFT ≤ dt < T_HARD` and (`dh ≥ H_LOW` **or** `dc ≥ C_LOW`) | boundary | `time+visual` |
| 4 | `dt < T_SOFT` and `dh ≥ H_HIGH` **and** `dc ≥ C_HIGH` | boundary | `visual_change` |
| 5 | otherwise | no boundary | n/a |

In short: a long pause is a new set unless the frames look nearly identical.
A medium pause needs some visual change. A quick follow-up needs a strong
change on both signals.

**Post-pass:**
- `MIN_GROUP`: a group of 1 is merged into whichever neighbour has the smaller combined distance, **unless** `dt ≥ T_HARD` on both sides. A truly isolated frame stays a one-photo group.
- `MAX_GROUP`: a group larger than this is split at its largest internal `dh + 64·dc`, repeating until every piece fits. The split is labelled `reason: "max_size"` so the user can see it was forced.

**Tunable thresholds (initial guesses, calibrated in Phase A):**

| Name | Initial | **Chosen 2026-11-26** | Meaning |
|---|---|---|---|
| `T_SOFT` | 20 s | **15 s** | Below this, frames are presumed same-set (photographer directing between frames). |
| `T_HARD` | 90 s | 90 s | At or above this, presumed new set (moved location or changed setup). |
| `H_SAME` | 6 | 6 | dHash distance for "near-identical framing". |
| `C_SAME` | 0.08 | 0.08 | Histogram distance for "same scene colours". |
| `H_LOW` | 14 | **10** | Moderate structural change. |
| `C_LOW` | 0.20 | **0.15** | Moderate colour change. |
| `H_HIGH` | 24 | 24 | Strong structural change. |
| `C_HIGH` | 0.35 | 0.35 | Strong colour change. |
| `MIN_GROUP` | 2 | 2 | See post-pass. |
| `MAX_GROUP` | 20 | 20 | Also the Gemini one-call cap (`GEMINI_GROUP_MAX`). |

The chosen values are `GROUPING_VERSION` 2: the fixed time rule with the
combination from the Wat Arun sweep that changes the fewest initial values
(3 corrections, against 6 with the initial guesses). `FAST_RULE` stays `and`.
The adaptive time term below tied it and stays available but off.

The thresholds live in one constants block per implementation
(`core/group.py`, `frontend/src/lib/group.js`), versioned as
`GROUPING_VERSION`. Phase A delivers a histogram of `dt`, `dh`, and `dc` for
true-boundary and non-boundary pairs on Wat Arun, so the defaults are set from
data (§12.2).

**Optional, evaluated rather than shipped by default:** an *adaptive* time
term, where a pair counts as a long pause if `dt > k × median(dt over the
previous 10 pairs)`. This handles shooters whose pace varies. It is only
adopted if it beats fixed thresholds on the answer key.
*Built and evaluated 2026-11-26* as `TIME_RULE: "adaptive"` in `core/group.py`
(off by default): the pause is `max(T_MIN, ADAPT_K × median dt of the last
ADAPT_N same-set pairs)`, then rule 3's visual test. On Wat Arun it ties the
best fixed rule (3 corrections each); `eval_shoot.py --stage grouping` reports
both.

### 7.4 Missing data

- `time_source == "none"` for a pair: drop the time column. Boundary if `dh ≥ H_LOW and dc ≥ C_LOW`. Reason `visual_only`.
- `file_mtime` times are used, but the results header shows "Capture times unavailable; sets may need adjusting".
- Fingerprint failed (decode failure, original uploaded): the pair is decided on time only.

### 7.5 Output shape

```json
{
  "grouping_version": "1",
  "thresholds": { "T_SOFT": 20, "T_HARD": 90, "H_SAME": 6, "C_SAME": 0.08,
                  "H_LOW": 14, "C_LOW": 0.20, "H_HIGH": 24, "C_HIGH": 0.35,
                  "MIN_GROUP": 2, "MAX_GROUP": 20 },
  "groups": [
    {
      "group_id": "g01",
      "photo_ids": ["DSC01001.JPG", "DSC01002.JPG", "…"],
      "source": "auto",
      "boundary_before": { "reason": "start" }
    },
    {
      "group_id": "g02",
      "photo_ids": ["DSC01013.JPG", "…"],
      "source": "auto",
      "boundary_before": { "reason": "time_gap", "dt_s": 142.3, "dh": 31, "dc": 0.41 }
    }
  ]
}
```

`group_id` values are stable strings assigned at grouping time. Edits create
new IDs (`g02a`, `g02b` on split; `g02+g03` on merge) so in-flight results
can never attach to the wrong group.

### 7.6 Keeping the two implementations in sync

`tests/fixtures/grouping_golden.json` holds a list of per-photo
`{captured_at_ms, dhash, hist}` and the expected groups. Both `core/group.py`
and `frontend/src/lib/group.js` must reproduce it exactly. Feature
*extraction* differs slightly between PIL and canvas resampling. The
evaluation checks that this difference doesn't change boundaries on Wat Arun
(§12.5).

---

## 8. Data shapes

### 8.1 Per-photo result (full shoot mode)

v1's per-photo object plus face axes. One shape across all axes, so the
existing `buildBreakdown()` renders it unchanged:

```json
{
  "photo_id":             "DSC01007.JPG",
  "sharpness":            4.12,
  "exposure":             6.80,
  "blur_raw":             38.2,
  "tenengrad_raw":        610.5,
  "face_detected":        true,
  "face_sharpness":       8.41,
  "face_exposure":        6.95,
  "face_blur_raw":        402.7,
  "subject_1_expression": 8,
  "subject_2_expression": null,
  "expression":           8,
  "camera_engagement":    9,
  "composition":          7,
  "subject_focus":        8,
  "relative_rank":        1,
  "notes":                "eyes are tack-sharp and the half-smile reads natural; best of the set",
  "final_score":          7.958,
  "final_rank":           1,
  "score_breakdown": {
    "face_sharpness":    {"raw": 8.41, "weight": 0.30, "effective_weight": 0.30, "contribution": 2.523, "source": "deterministic (face crop)"},
    "expression":        {"raw": 8,    "weight": 0.30, "effective_weight": 0.30, "contribution": 2.400, "source": "gemini"},
    "subject_focus":     {"raw": 8,    "weight": 0.10, "effective_weight": 0.10, "contribution": 0.800, "source": "gemini"},
    "composition":       {"raw": 7,    "weight": 0.10, "effective_weight": 0.10, "contribution": 0.700, "source": "gemini"},
    "camera_engagement": {"raw": 9,    "weight": 0.10, "effective_weight": 0.10, "contribution": 0.900, "source": "gemini"},
    "exposure":          {"raw": 6.80, "weight": 0.05, "effective_weight": 0.05, "contribution": 0.340, "source": "deterministic"},
    "sharpness":         {"raw": 4.12, "weight": 0.05, "effective_weight": 0.05, "contribution": 0.206, "source": "deterministic"},
    "face_exposure":     {"raw": 6.95, "weight": 0.00, "effective_weight": 0.00, "contribution": 0.000, "source": "deterministic (face crop)"}
  }
}
```

### 8.2 Phone-side session: moved

Superseded by Phase B's phone storage (§9.5). The old IndexedDB shape is in
Appendix A.8.2.

### 8.3 Pi-side job state: removed

There is no job system (J9), so there is no job state. The Pi keeps only the
shrunk copies (§9.4). The old shape is in Appendix A.8.3.

---

## 9. Phase B: Full shoot

The owner's spec of 2026-11-29, written up as a design. Single user (the
owner): one Android phone running the installed PWA in Chrome, and the Pi.
This section is the design, §10 is the API contract, and §11.2 lists the
build steps with their gates. Where §5–§8 and this section differ, this
section wins.

### 9.1 Goal

A full shoot of about 20–300 photos (up to about 40 sets) becomes a
post-ready shortlist of about 10, ranked across the whole shoot, with the
originals downloaded to the phone in minutes.

| | Wat Arun (reference) | Small reference shoot (to come, §9.9) |
|---|---|---|
| Photos | 187 | about 20, all unique |
| Sets | 35 found by the engine (36 labelled) | about 20 sets of one photo |
| Path | set round, then final round | final round only (≤ 40 photos) |
| Final pool | 70 top-2 photos, cut to 60 | every photo |

### 9.2 Flow

The phone implements these steps. Numbers match §4.

**1. Pick.** The upload screen gets a segmented control: **Quick pick** (v1,
the default, unchanged) | **Full shoot**. Full shoot takes 2–300 JPEGs (HEIC
is out of scope, §9.11). Android's photo picker takes at most 100 photos in
one pick (Q4, answered on the owner's phone 2026-12-02), so a bigger shoot is
picked in parts, and the pick and re-pick screens say "Up to 100 at a time;
add more after." **Each pick is prepared before the picker opens again**
(*the owner, 2026-12-03*): a second visit to the picker can make Android take
back the first pick's files (LEARNINGS 2026-12-03). So preparing starts on
the first pick (2 JPEGs at least), and the sets screen offers **Add more
photos** for the next part, which appends, deduped by `(name, size)`, is
prepared at once, and regroups the whole shoot. Not by `lastModified`:
Android's picker can give the same photo a new date on each pick (LEARNINGS
2026-11-30). The app never holds photos still to prepare across a visit to
the picker. *Changed 2026-12-03 from "pick everything, then Prepare".*

**2. Prepare, one photo at a time.** This extends `src/compress.js` and
`src/lib/captureTime.js` (§5):
- Read the first 128 KB once: `DateTimeOriginal` and `SubSecTimeOriginal`, `Orientation`, and the frame size from the JPEG's SOF header. No other tag, and never the GPS pointer. If the SOF lies past 128 KB (large APP segments before it), it is found by reading only each later segment's marker and length, then the header itself, never a segment's contents (`lib/captureTime.js:frameAfter`; Sony's sits 103–110 KB in). *Added 2026-11-30.*
- **200 MP guard.** A photo whose frame header says more than 200 MP is not decoded: at 4 bytes a pixel it would need over 800 MB, enough to kill the tab. It is left out and named ("Too large to prepare on this phone"), with its size in Details. Every other photo with a known frame size is decoded straight to its 1.5 MP target with `createImageBitmap(file, {resizeWidth, resizeHeight, resizeQuality: "high"})`; the target is for the upright photo, so orientations 5–8 swap its sides, and a bitmap of any other size is refused. Only if that fails, and only up to 50 MP, does a full decode follow, then an `<img>`. With no frame size, the photo is decoded in full. A 200 MP phone photo (199.7 MP) is therefore decoded, at the target size. *Confirmed by the owner 2026-11-29.* *Changed 2026-11-30 from "only above 50 MP": the owner's Sony photos (24 MP) were all decoded in full. The pixels are identical either way, and in Chromium the memory peak is too, since Chrome decodes in full and scales after (LEARNINGS 2026-11-30).*
- **Shrink to a fixed 1.5 MP**, up or down: scale = √(1,500,000 ÷ (w × h)), JPEG quality 0.85, about 230 KB (§2). Every photo in a shoot is then scored at the same resolution. That matters because sharpness depends on it: one photo measures 2084 at 0.75 MP and 736 at 6 MP (LEARNINGS 2026-11-27). Quick pick keeps "at most 1.5 MP".
- **No stripped-original fallback.** If the photo can't be re-encoded, it is left out and named, with each failed stage in Details (§9.8). Quick pick's fallback uploads the original JPEG with its metadata cut out. Here that would put a full-resolution copy on the Pi for 7 days, scored at another resolution (V2-REVIEW J2). So shoot mode never needs the `orientations` field, and never sends it.
- **Strip the canvas output.** Chrome's canvas JPEG carries a 472-byte ICC profile (APP2, Google's generic "sRGB"), which the Pi's allowlist refuses (§10.1; found in B1 with headless Chromium). Every shrunk copy goes through `stripJpegMetadata()` (`src/lib/stripJpeg.js`) before it is stored or sent. That drops the profile and the JFIF header, and leaves the pixels identical (`tests/test_shoot_canvas_jpeg_e2e.py`).
- From the same canvas: the 64 × 64 downscale for the dHash and HSV histogram (§7.2), and a 320 px thumbnail for the review screen. The canvas draws with `imageSmoothingQuality: "high"`. The 64 × 64 is OpenCV's `INTER_AREA`, ported to JS and computed in float32 as OpenCV does (`lib/fingerprint.js`): on the same pixels it matches `core/group.py` exactly (`tests/test_fingerprint_js.py`). The phone's pixels come from Chrome's decoder and canvas, so §12.5 checks the sets on a real shoot.
- Store the shrunk JPEG, thumbnail, capture time and its source, and fingerprints on the phone (§9.5) before starting the next photo. Then release the bitmap and the canvas.
- **Screen wake lock** (`navigator.wakeLock`) from here until the final round returns, taken again whenever the page comes back to the front or regains focus, and a second after any drop while it's on screen. If it is refused, the run continues, the preparing screen says the screen may turn off, and Details says why.
- **Off screen: wait, then check.** If the app goes off screen during preparing (screen off, another app, a screenshot's editor, the notification shade when it hides the page), the run waits after the photo in progress, which is kept. Android may take back access to the picked photos then, or may not (LEARNINGS 2026-12-02, 2026-12-03). So back on screen the app reads one byte of each photo still to prepare, drops those it can't read, and carries on with the rest by itself (*the owner, 2026-12-03*). The same check follows any photo whose read fails with `NotReadableError`; that photo is dropped whatever its one-byte read says, so none is tried forever. Only at the end does the re-pick screen ask for the photos it couldn't read. The preparing screen says "Stay on this screen; if you leave, you may need to pick the photos again to continue." Debug's "Access checks" keeps each check's counts by pick. *Changed 2026-12-03 from "stop off screen and always pick again" (2026-12-02): on the phone, all 71 photos could still be read after going home.*
- **Originals stay on the phone.** Their `File` handles stay in memory, for the shortlist copies (§9.5).

**3. Group** on the phone with `src/lib/group.js`, a port of `core/group.py`
with the fixed rule tuned in Phase A (`GROUPING_VERSION` 2, §7.3). It must
reproduce `tests/fixtures/grouping_golden.json` exactly (§7.6), and find the
same 35 sets on Wat Arun as the CLI (§12.5). Set IDs are `s01`, `s02`, … in
shooting order. Every shoot is grouped, small ones too: the review screen's
sets view and the final round's same-set hint use it.

**4. Upload and the set round** (shoots of more than 40 photos, §9.3):
- **One set per request:** `POST /shoot/{shoot_id}/sets/{set_id}` with the set's shrunk JPEGs (§10.2). Synchronous, no job system (J9). About 45 MB for Wat Arun in all.
- **Three requests in flight** (`SHOOT_PARALLEL` = 3). Gemini is the bottleneck, not the upload. On Wat Arun's numbers (35 sets at about 7 s of Gemini each) three at a time takes about 80 s and four about 60 s, while the 45 MB upload overlaps it (about 40 s at 10 Mbit/s). Three costs about 20 s over four and buys:
  - every request stays far under 100 s on a slow uplink, since each shares it with only two others;
  - the Pi holds at most three sets of decoded photos in memory;
  - Gemini gets at most three calls at once, fewer than the four the evaluation ran without trouble (`MAX_CONCURRENCY`);
  - a backgrounded app has at most three sets to send again.

  B2 can try 4 if the run is slow.
- **Results fill in as sets return:** "Scored 12 of 35 sets", with each scored set's top 3 visible.
- A set that still fails after retries (§10.7) is shown with **Retry**. The final round waits for it (§9.3).

A shoot of 40 photos or fewer uploads with `POST /shoot/{shoot_id}/photos`
(store only, up to 20 files a request, three at a time, §10.3) instead.

**5. Final round** (§9.3, §10.4). One request with the pool's photo IDs.
Nothing is uploaded again: the photos are on the Pi already.

**6. Review** (§9.6). **7. Output** (§9.7). **8. Resume** (§9.5): reopening
mid-run continues where it stopped, and a scored set is never sent again.

**Expected time for Wat Arun** (187 photos, 35 sets):

| Step | Estimate | Basis |
|---|---|---|
| Prepare | 1.5–3 min | Unmeasured on the phone. Decoding a 24 MP JPEG dominates. B2 measures it. |
| Group | under 1 s | 186 pair decisions |
| Upload and set round | about 1.5 min | Gemini takes about 3 s + 0.8 s per photo (§11.1); 35 sets, three at a time; the upload overlaps |
| Final round | about 50–60 s | 60 photos, extrapolated from sets of up to 13 (§9.3) |
| Zip of 10 originals | seconds | about 120 MB of Sony originals, stored uncompressed (§9.7) |
| **Total** | **about 4–6 min** | Q3's budget was 8 min |

A 20-photo small shoot: about 15 s to prepare, 5 MB to upload and a final
round of about 20 s, so under a minute.

The app must stay in the foreground until the final round returns, and the
progress screen says so. A request lost because the app went to the
background is sent again (§10.7).

### 9.3 Ranking model

**Small shoot (40 photos or fewer):** no set round. Every photo goes to the
final round. The whole shoot fits in one final call, so a set round would add
time without making the pool smaller by much.

**Larger shoot:**
1. **Set round.** Each set is scored exactly as Phase A scores it (§6: face signals and one Gemini call, `SHOOT_WEIGHTS`, forced spread off). The review screen shows each set's top 3.
2. **Pool.** Each set gives its top 2; a one-photo set gives 1. If that comes to more than 60, the pool keeps 60 in this order: first every set's №1, by set score, then every set's №2, by set score. A set's **set score** is its №1's `final_score`. This way no set loses its winner to another set's runner-up. On Wat Arun the pool is all 35 №1s plus the №2s of the 25 highest-scoring sets. Set scores come from separate Gemini calls, so they compare only roughly across sets (scores are relative within a batch: LEARNINGS 2026-05-14). They only decide which №2s are cut, and only when the pool would pass 60.
3. **Final round.** One Gemini call orders the whole pool by how worth posting each photo is. The pool is sent in shooting order, not score order, so set scores can't anchor Gemini.

**Final-round prompt** (a new `prompt_mode="final"` in `core/score_vision.py`;
the set-mode prompt, pinned by its hash test, and the shoot prompt stay as they
are):

> These photos are the strongest frames from one shoot, at most two from each
> moment. Order all of them by how worth posting each one is, best first.
> Judge each as a post on its own: the moment, expression, pose, composition,
> light and setting. Photos listed as the same set are near-duplicates of each
> other: rank both high only if each is genuinely strong on its own. Do not
> judge technical sharpness or exposure. For each photo give one short reason,
> at most 15 words, that says why it is or isn't worth posting.

- Gemini sees the photos as `photo_1` … `photo_N`, their positions, never filenames (LEARNINGS 2026-11-26). The prompt adds one line per set that has two photos in the pool, such as "Same set: photo_3, photo_4", built from the request's `set_id`s.
- The reply is `{"order": [{"photo": "photo_7", "reason": "…"}, …]}` and must name every photo exactly once. Any other reply is retried like a parse failure, within the time budget (§10.4), and then fails. There is never a partial order.
- No deterministic signal is mixed in. The set round already used them, and the final round is Gemini's holistic order across moments. Each photo's transparency is its reason, plus its set-round breakdown in a larger shoot. A small shoot has no set round, so the reason line is all it shows; *the owner accepted this on 2026-11-29.*

**Timing.** Phase A measured about 3 s + 0.8 s per photo for sets of 2–13
(§11.1). For 60 photos that extrapolates to about 50 s, plus the time to
write 60 reasons: about 50–60 s. No call with more than 13 images has been
measured. **Don't split by default.** One call keeps one comparison across the
whole shoot, and 60 s fits under the 100 s limit once. So the final request
makes one 80 s attempt and does not retry inside the request, because a second
attempt could cross 100 s; the phone retries the request once instead (§10.7).
B3 measures it on Wat Arun's pool over 3 runs. If the slowest call takes more
than 70 s, first lower the image resolution sent for this call (Gemini's
`media_resolution`). Only if that is not enough, split it: two parallel calls
of up to 30 photos each (a set's two photos stay together), then one call to
order the top 12 of each.

**Changing a set's pick on review re-runs nothing.** The new pick takes the
place, in the final list, of that set's highest-ranked photo, and is marked
**Your pick**. Its reason is its set-round note. **A "Re-rank" button: later,
as you lean.** One swapped photo leaves the rest of Gemini's order valid. A
re-run costs about a minute, and because Gemini isn't deterministic it would
also reshuffle photos the user didn't touch. Add it if changing picks turns out
to be common; B4's gate shows how often it happens.

**Failed sets.** A set that still fails after retries has no top 2. The final
round doesn't start until the set is retried successfully, or until the user
taps **Rank without set 12**. The review screen then names that set as left
out. A failed set is never given default scores (Development Rule 3).

### 9.4 Pi storage

The Pi keeps the shrunk copies, and nothing else, so that the final round can
refer to photos by ID. This replaces "nothing is persisted" for Full shoot
only. Quick pick (`POST /rank`) still deletes every photo before it responds.

| | |
|---|---|
| **What** | The phone's 1.5 MP JPEGs, byte for byte, once they pass validation (§10.1): no EXIF, XMP, ICC, IPTC or comment segment, and nothing after the image. Never originals. No scores, notes, filenames or other metadata are stored with them. |
| **Where** | `/var/lib/photorank/shoots/<shoot_id>/<key>.jpg`, where `key` is the first 32 hex characters of SHA-256 of `shoot_id + "/" + photo_id`. Naming files by this hash means no filename is ever written to disk; the server recomputes it from the IDs in each request. Each shoot directory also holds `.created`, written at its first upload, whose mtime is the shoot's age. The store itself holds `.store_version`, `.last_sweep` and `.lock`, all empty but the version (`deploy/README.md` has the full layout). The API finds it through `$STATE_DIRECTORY`, which systemd sets. |
| **Permissions** | systemd `StateDirectory=photorank` with `StateDirectoryMode=0700` creates the directory, owned by the service user. `UMask=0077` makes every file 0600, and the code creates them 0700 and 0600 itself, so the modes hold without the unit too. Only the service user and root can read them. Several other services on this Pi run as the same user (checked 2026-11-29), so this does not isolate the copies from them. |
| **Disk** | About 230 KB a photo (§2; the largest seen is 570 KB). Wat Arun is about 45 MB; 300 photos, 70–170 MB. Normally one shoot at a time, because "New shoot" deletes the last one. A hard cap, `SHOOT_STORE_MAX_BYTES` = 2 GB, makes uploads fail closed with 507 beyond it. The SD card has 21 GB free (checked 2026-11-29). |
| **Lifetime** | Deleted by the first sweep after `.created` is **6 days 22 hours** old; nothing extends it. Sweeps run hourly, so no copy is on disk at 7 days, even if one run is missed. *Changed in B1: a sweep at exactly 7 days would leave copies up to an hour past it.* The phone keeps the shoot for 7 days, so it can be reopened without uploading again (§9.5). Deleted earlier by `DELETE /shoot/{id}`, which the phone sends on "New shoot". An upload to a shoot already past 6 days 22 hours deletes it and starts it again, so nothing is added to a shoot that is due to go. |
| **Sweep** | `photorank-sweep.timer` runs hourly with `Persistent=true`, so a run missed while the Pi was off happens at boot. It starts `photorank-sweep.service`, a oneshot running as the service user, which deletes every shoot whose `.created` is 6 days 22 hours old or more (or which has none, which only a crash mid-create leaves) and any half-written file over an hour old, then stamps `.last_sweep`. It is `python -m api.shoot_store sweep`: standard library only, no `.env`, and it can write only to its state directory. The API runs the same function at startup. Unit files, install and checks: `deploy/` and `deploy/README.md`. |
| **PrivateTmp** | The store is deliberately **not** in `/tmp`. The service runs with `PrivateTmp=true` (added 2026-11-29 after B1, the owner's call), so it gets its own `/tmp`, which systemd wipes on every restart and therefore on every deploy. A store in `/tmp` would lose every shoot mid-run, and the separate sweep service couldn't even see it. A `/var/lib` store is unaffected by the setting. Uploads still pass through that private `/tmp` while one request is parsed, as in v1, and are deleted in its `finally`. |
| **If the timer fails** | (1) Startup still sweeps. (2) Every upload request sweeps first when `.last_sweep` is more than an hour old: one directory listing. (3) If a sweep itself fails, uploads fail closed (503 `sweep_failed`), and `GET /shoot/limits` reports `"sweep_ok": false` (also when no sweep has succeeded for 2 hours), which the app shows as "Pi cleanup is failing". A broken timer therefore never keeps photos quietly. To check: `systemctl list-timers photorank-sweep.timer` and `journalctl -u photorank-sweep` (more in `deploy/README.md`). |
| **Layout version** | `.store_version` holds the store's layout version (`api/shoot_store.py:STORE_VERSION`, now 1). A sweep that finds another value, or shoots with no marker, deletes every stored shoot and writes the current one. The phone then gets 404 `unknown_shoot` from the final round and sends its photos again (§10.4), so the API never misreads files written in an old layout. Bump it with any change to the layout. *Added at the owner's request, 2026-11-29.* |
| **One change at a time** | Every write, delete and sweep holds an exclusive `flock` on `.lock`, across the API's threads and the sweep service. Files are written to a temporary name and renamed, so a reader never sees half a file. |
| **What "deleted" means** | An unlink on the SD card. The blocks can stay readable until they are reused; the weekly `fstrim.timer` already on this Pi discards freed blocks where the card supports it. Disk encryption is out of scope. |
| **Never served back** | No endpoint returns a stored image. |

SPECS §7 rules 1 and 3 and CLAUDE.md privacy rules 1, 3 and 6 change to allow
this; the CLAUDE.md wording is proposed with this plan, and SPECS changes in B1.

### 9.5 Phone storage

**One shoot at a time.** Starting a new shoot deletes the previous one, on the
phone and on the Pi.

**API: IndexedDB** (database `photorank-shoot`, version 1) holds everything:
state, shrunk copies, thumbnails and shortlisted originals. Why not OPFS:
- Resume has to trust that a photo's blob and its record exist together. IndexedDB writes both in one transaction. OPFS files can't be committed together with the state that names them, so every resume would first have to find and remove orphans.
- Chrome keeps large IndexedDB blobs as separate files, so blobs cost no more than they would in OPFS.
- OPFS's strength is fast in-place writes from a worker (`createSyncAccessHandle`). That matters for databases, not for photos written once.

If B2 finds IndexedDB writes slowing the prepare step, OPFS for the blobs
alone is the fallback.

| Store | Key | Holds |
|---|---|---|
| `shoot` | `"current"` | `shoot_id`, created time, format and grouping versions, status, each picked file's `(name, size, lastModified)` (matched by name and size only), the grouping, each set's status and result, the final order, the dial, stars, pick changes, and the run's Details log (§9.8) |
| `photos` | `photo_id` | shrunk JPEG, thumbnail, capture time and its source, dHash, histogram, prepare status |
| `originals` | `photo_id` | a copy of an original that has been in the shortlist |
| `meta` | `"pending_delete"` | shoot IDs whose `DELETE` hasn't reached the Pi yet. It outlives the shoot. |

**Size estimate:**

| | Wat Arun (187) | 300 photos |
|---|---|---|
| Shrunk copies (about 230 KB) | about 45 MB | about 70 MB |
| Thumbnails (about 15 KB) | about 3 MB | about 5 MB |
| State | under 1 MB | under 1 MB |
| Shortlisted originals (12 MB each, Sony) | 10: about 120 MB; 20: about 240 MB | the same |
| **Total** | **about 170–290 MB** | **about 195–315 MB** |

Phone-camera originals are smaller (Samsung: about 3–5 MB). Before a run the
app calls `navigator.storage.estimate()`, needs room for 0.3 MB per photo plus
20 times the largest picked original, and says how much is missing if there
isn't. It also calls `navigator.storage.persist()` so that Chrome won't evict
the shoot when the phone runs low on space; if that is refused, Details says
so and the run continues. Chrome lets one origin use a large share of the
disk, so the quota shouldn't bind. B2 confirms it with all 187 photos.

**Kept for 7 days**, like the Pi's copies (which go two hours sooner), so a shoot can be reopened
within the week without uploading anything again. While one is stored, the
upload screen offers it ("Your shoot from 29 Nov · 187 photos · Open").
**New shoot** deletes it at once, on the phone and, with
`DELETE /shoot/{id}`, on the Pi. A `DELETE` that fails (offline, signed out)
is kept in `pending_delete` and tried again at the next launch. After 7 days
the phone clears the shoot itself, checked at launch and whenever the app
returns to the upload screen (never mid-screen). That clear is local: the
Pi's own sweep removes its copies two hours earlier, at 6 days 22 hours
(§9.4). A shoot reopened in its last hours still opens from phone storage,
since review and the zip need nothing from the Pi; only a final round sent
again would find the copies gone, and that already sends them again (§10.4).
*Changed from 24 h in the PR #27 review.*

**Format version.** The `shoot` record holds a format version. A build that
opens a stored shoot saved with another one shows "This shoot was saved by an
older version · Start new" ("a newer version" after a rollback) instead of
failing, and **Start new** deletes it as New shoot does, on the phone and on
the Pi. It never tries to read the old one. Bump it with any change to what
the four stores hold. The Pi's store has the same idea (§9.4, Layout
version). *Added at the owner's request, 2026-11-29; built in B2.*

**Shortlisted originals are copied as they join the shortlist.** That happens
when the final round returns (the dial's default top 10), when the dial
widens, and when a photo is starred. The copy reads the bytes
(`await file.arrayBuffer()`) and stores a new Blob, so it never depends on the
picker's file handle. *Confirmed by the owner 2026-11-29.* A copy stays until
the shoot is deleted, even if its photo leaves the shortlist, so turning the
dial back up days later needs no re-pick; the zip holds only the current
shortlist. The zip therefore works even if Android has killed the app since,
and for the whole week. If the
handles are already gone when a photo joins the shortlist (the app was killed
before the final round), the review screen says "Re-select your photos to add
the originals". The re-pick is matched by `(name, size)`, and
only shortlisted originals are copied.

*Impact of 2026-12-02 on B5 (LEARNINGS 2026-12-02, 2026-12-03):* Android can
take back the handles whenever the app leaves the screen, and sometimes when
the user picks again; a shoot over 100 photos always has a later pick. The final round returns minutes after preparing ends, so the handles
will often be gone by then, not only after a kill. B5 treats the re-pick as
the usual path: before copying, it reads one byte of each shortlisted
original, and if any fails it asks for the shoot's photos again, up to 100 at
a time. Asking for the whole shoot is easier than finding 10 particular
photos in a grid of 187; only the shortlisted ones are read. B5's gate
covers it.

**Resume.** On launch, an unfinished shoot carries on where it stopped:

| Stopped during | On reopening |
|---|---|
| Prepare | "112 of 187 prepared." and why it paused: closed, or Android took back access. File handles don't survive a kill, so it asks for the shoot's photos again; after lost access, only for those it can no longer read (it prepared the rest first). After the pick it says how many it matched (by `(name, size)`), how many are already prepared, how many are ready, and any still to prepare that weren't picked; "Continue preparing" then prepares only those (*the owner, 2026-11-30*). Photos in the pick that aren't in the shoot are offered: "Add the 16 new photos to this shoot?" (*the owner, 2026-12-03*). While photos are ready, Continue is the only way on: the picker isn't offered again until they are prepared. |
| Set round | A set with a stored result is never sent again. Sets that were in flight are sent again, which is safe (§10.2). |
| Final round | The final request is sent again (photo IDs only). |
| Review, or a finished shoot reopened within the 7 days | Exactly as left: dial, stars, pick changes, and the zip. Nothing is uploaded or ranked again. |

A Web Lock (`navigator.locks`) lets only one tab run a shoot, so a second
tab, or the sign-in tab (§9.8), never sends the same sets twice.

### 9.6 Review screen

- **Ranked list:** the final order. Each card shows the rank, a thumbnail, the final round's reason in quotes, and its set ("Set 12 · 17:02"). In a larger shoot, expanding a card shows its set-round breakdown, rendered by the existing `RankCard`, `AxisBar` and `buildBreakdown()` (zero-weight axes hidden).
- **Dial:** 5 | 10 | 20, default 10. It cuts the ranked list. Photos below the cut stay visible, dimmed, so any of them can be starred.
- **Stars:** the shortlist is the dial's cut, plus starred photos, minus unstarred ones. Moving the dial keeps manual stars and unstars. The header reads "187 photos · 35 sets · Shortlist 10".
- **Sets view:** one row per set, in shooting order, with its top 3 (from the set round, or by final rank in a small shoot) and the reason chip for the boundary before it (§7.5). Tapping a photo makes it the set's pick (§9.3).
- **Viewer:** tapping any photo opens v1's full-screen viewer (`PhotoViewer.jsx`). It shows the original when it is in memory or copied, else the shrunk copy.
- **Left out**, as in v1: every picked photo that isn't ranked, with why: couldn't prepare (with Details), too large, or in a set that was left out after failing.
- Buttons: **Download zip** (primary), **Share** (secondary), **New shoot**.

### 9.7 Output

- **Zip** of the shortlisted originals in rank order: `01_2026-11-14_17-32-05.jpg`, `02_…`. Each entry is the rank, zero-padded to two digits (three past 99), an underscore, and the photo's capture time as the camera wrote it (`DateTimeOriginal`, no time zone, `YYYY-MM-DD_HH-MM-SS`), with `.jpg`. Not the original's name: Android's picker gives `1000312108.jpg`, which says nothing (*the owner, 2026-11-30*). The rank makes every name unique, even for two photos taken in the same second. A photo with no capture time keeps its upload name after the rank (`07_1000312108.jpg`). The zip is built on the phone from the `originals` store and written uncompressed (STORE), because JPEGs don't compress. It is assembled as a Blob from the stored blobs plus the zip headers, so no photo is held in memory twice; computing the CRC-32s reads each file once. Either a small hand-written writer (about 100 lines, with tests) or `fflate`; no zip64 is needed under 4 GB. It is saved through an `<a download>` link, into the phone's Downloads. The originals keep their own EXIF. The zip never leaves the phone unless the user shares it.
- **Share** (secondary button): `navigator.share({files})` with the shortlisted originals, for Instagram or WhatsApp, after checking `navigator.canShare()`. Chromium has capped the number of files and the total size of one share; 10 Sony originals are about 120 MB. B5 finds out the phone's limits. If they bind, share in batches that fit, or say what didn't fit.

### 9.8 Must handle

**Cloudflare Access expiring mid-run.**
- *How the phone detects it.* Every Full-shoot call goes through one helper, `shootFetch()`, with `redirect: "manual"` and `cache: "no-store"`. An expired session comes back as one of these, all classed as `kind: "auth"`:
  - `response.type === "opaqueredirect"`. Access redirects to its login host; with the default `redirect: "follow"` this would surface as a CORS network error that looks exactly like being offline.
  - a 401 or 403;
  - a `text/html` body where JSON was expected.

  A network error is not called offline until a probe of `GET /shoot/limits` (same options) has also failed. If the probe comes back as a redirect, it is auth. "Offline" is shown only when `navigator.onLine` is false.
- *Before a run* the app probes once, so an expired session is caught before 187 photos are prepared.
- *On auth* it stops sending (requests in flight finish, or come back as auth too), keeps everything in phone storage, and shows: "Your sign-in has expired. Sign in again to carry on. Your photos and progress are saved on this phone." Never "offline".
- *Sign in again* opens `/?signin=1` in a new tab. Access shows its login there and returns to that URL. The app in that tab sees `signin=1`, shows "Signed in. Go back to PhotoRank.", and runs nothing (the Web Lock, §9.5). The original page probes on `visibilitychange` and resumes by itself once the probe returns JSON. The original page keeps its file handles this way, which navigating it to the login page would lose. If the tab can't be opened, the app falls back to `location.assign("/")` and resumes from storage (§9.5). B2 confirms that the installed app and the tab share the Access cookie.
- *To test it on the phone:* mid-run, open `https://photorank.job-joseph.com/cdn-cgi/access/logout` in a browser tab, then go back to the app.
- Quick pick's `rankPhotos` gets the same detection through the shared helper. v1 is otherwise unchanged.

**Photos Android stops letting the app read.**
- Android can take back the app's read access to a picked photo. Every read of its `File` then fails with `NotReadableError`, and the decoders fail too, because they get no bytes. Seen in Quick pick on the owner's phone on 2026-11-29, after a failed prepare; a fresh pick of the same photos worked (LEARNINGS 2026-11-29). Trying again with the same `File` objects never helps.
- Quick pick now tells it apart: when every photo that couldn't be prepared failed with a `NotReadableError`, it says "Android lost access to these photos — pick them again." and the button opens the picker (`lib/unprepared.js:lostAccess`).
- **Full shoot must handle it in two places:**
  - *Preparing.* A photo whose reads fail with `NotReadableError` is not "couldn't prepare". The app reads one byte of each photo still to prepare, drops those it can't read (and that photo), and carries on with the rest; at the end it asks for the dropped ones, matched by `(name, size)`, as resume does after a kill (§9.5). Back on screen after going off it, the same check runs first (§9.2). Seen on the phone on 2026-12-02 after the notification shade, a screenshot and, once, a second pick, which the check's counts confirmed on 2026-12-03 (LEARNINGS 2026-12-02, 2026-12-03). Each pick is therefore prepared before the next (§9.2 step 1).
  - *Copying an original into the shortlist* (§9.5). The copy is made when the photo joins, so a handle can be stale by then: when the dial widens or a photo is starred, maybe days later. A copy that fails with `NotReadableError` gets the same prompt as after a kill: "Re-select your photos to add the originals". An original already copied is a Blob in IndexedDB and can't go stale.
- The Details log lists each photo once, with each failed stage once (`lib/unprepared.js:prepDetailList`).

**Auto-update never reloads during a run.**
- `src/lib/freshness.js` reloads only on the upload screen with nothing picked. Phase B adds a third condition: no run in progress (preparing, a set or final request outstanding, or a set still to send). A finished shoot kept for the week doesn't block updates, or a deploy could wait 7 days. Reloading during a run would drop the in-memory file handles. After a reload, a photo starred later whose original wasn't copied asks for a re-pick (§9.5).
- Shoot-mode code is never loaded with `import()`. A deploy rebuilds `frontend/dist`, which deletes the old build's chunks, and the SPA fallback answers a missing chunk with `index.html`, so a lazy load mid-run would fail. Shoot mode ships in the entry bundle.
- The service worker never reloads the page (there is no `controllerchange` handler). It stays that way.
- A build that finds a stored shoot with another format or grouping version shows "This shoot was saved by an older version · Start new" instead of failing (§9.5). It never guesses.

**A "Details" line for phone-only failures, across the whole run.** One log per
shoot, stored with it (so it survives a kill), cleared with it, and never
sent. Each entry has the stage, the photo's name, the browser's own error, and
the file's type and size; the browser version is recorded once. Stages: read
tags, too large, decode (both decoders), re-encode, store (for example
`QuotaExceededError`), wake lock, persist refused, copy original, zip, and
share. It is shown like v1's collapsible Details (`PrepDetails.jsx`, wording in
`lib/unprepared.js`) on the progress and review screens, grouped by stage with
counts. Server errors are not in it: they carry no browser detail, and each
set's or the final round's status already shows them.

**Privacy: no photo metadata leaves the phone beyond this table.**

| Data | Leaves the phone? | Kept |
|---|---|---|
| The shrunk 1.5 MP JPEG, with no metadata | Yes: to the Pi, which sends it to Gemini | On the Pi up to 7 days (§9.4). The Pi rejects any upload that isn't one (§10.1). |
| Its upload name (`photo_id`, such as `DSC00045.JPG`) | Yes, as in v1 | Not stored: the Pi names files by a hash. Never logged. |
| Which set a pool photo belongs to (`set_id`) | Yes, in the final request | Not stored. Gemini sees only "same set" lines between positions. |
| Capture time, orientation, frame size, fingerprints, any other EXIF | No | In phone storage, up to 7 days |
| Originals | No | Copies of shortlisted ones in phone storage, up to 7 days. The zip is built on the phone. |
| The Details log | No | With the shoot, up to 7 days |

Shoot mode sends neither `capture_times` (grouping happens on the phone) nor
`orientations` (nothing stripped is uploaded), so in Full shoot no EXIF value
leaves the phone at all. CLAUDE.md privacy rule 6 is amended to say so and to
allow the Pi's copies; the wording is proposed with this plan.

### 9.9 Evaluation

- **Labeller** (`scripts/label_shoot.py`, step B0). `--key eval/<shoot>/answer_key.json` starts from an existing key's sets and picks instead of the engine's proposal, so Wat Arun's sets aren't labelled again. A new **Top 10** mode marks up to 10 photos across the whole shoot ("7 of 10"; T in the viewer). The page still shows no scores or rankings. A one-photo set's pick defaults to its only photo, so an all-unique shoot needs only its top 10.
- **Key format.** An optional `"top10": ["DSC00045", …]`: 10 different photos of the shoot (all of them if it has fewer), in any order (§12.1). `eval_shoot.py:resolve_key()` and `core.js:validateKey()` check it the same way, and the existing test that they agree covers it.
- **A new stage, `--stage final`,** in `scripts/eval_shoot.py`, runs the app's path through the same code as the API (`core/final.py`: the pool and the final call): predicted grouping, the set round (from the score cache), the pool, the final round (`--runs 3`, cached by pool), and the dial. It reports each metric as a mean and range over runs:

| Metric | Definition |
|---|---|
| **Top-10 overlap** | how many of your top 10 are in the dial's top 10 |
| **Top-20 recall** | how many of your top 10 are in the dial's top 20 |
| Pool coverage | how many of your top 10 reached the pool: the ceiling for both of the above |
| Set-winners baseline | both numbers for the set round alone: set №1s ordered by set score, no final round |
| Random baseline | 10 × 10 ÷ N for the overlap, 20 × 10 ÷ N for the recall |
| Oracle grouping | the same metrics with the key's sets instead of the predicted ones |
| Final-call latency | by pool size |

- A small shoot skips the set round, as the app does. Its grouping is scored against its key too (all one-photo sets), because the same-set hint depends on it.
- **No pass bar yet.** B6 measures Wat Arun and reports the numbers; the owner sets the bar after.
- **Second reference shoot:** about 20 photos, all unique, supplied by the owner, keyed with `top10` only at `eval/<name>/answer_key.json`. It exercises the small-shoot path. The photos stay in git-ignored `input/`.
- **Label first.** B0 comes before every other step so that the top 10s are marked before any final ranking has been seen, and can't copy it.

### 9.10 V2-REVIEW findings in Phase B

| Finding | In Phase B |
|---|---|
| J1: no deadline | A per-attempt Gemini timeout and a per-request time budget (§10.1). |
| J2: a group over the chunk cap | One set per request, 1.5 MB per file, and no stripped originals in shoot mode (§9.2). |
| J3, J4, J8, J10 | Moot: there is no job system. Sending a set again is the retry (§10.2). |
| J5: swap | The copies are on disk on purpose now (§9.4). Request parsing in `/tmp` is as in v1. |
| J6: `PrivateTmp` | **Closed 2026-11-29:** the live unit has `PrivateTmp=no` (`systemctl show photorank -p PrivateTmp`), and the `/tmp` sweep J6 was about was never built: the jobs design was replaced by one request per set (J9), and B1's sweep touches only `/var/lib/photorank/shoots` (§9.4). `PrivateTmp=true` was added anyway, as hardening (§9.4). |
| J7: `DELETE` during scoring, the second copy | A set is scored in place from the store, with no `ingest()` copy. The phone aborts its own requests before it sends `DELETE`, and a deleted shoot refuses writes for an hour (§10.1). Anything left over is swept within 7 days. |
| J9 | Built: §10. |
| G4: a forced split can't be merged back | Moot: merge is out of scope. |
| S1: the no-face fallback | Unchanged from Phase A. |

### 9.11 Out of scope

- HEIC. Full shoot takes JPEG only; a HEIC is named as not prepared.
- Merge and split controls.
- "New set?" suggestions.
- Profiles in shoot mode. `SHOOT_WEIGHTS` is fixed.
- AI beyond the final round: no captions, edits or extra calls.
- Gallery albums. The zip download is the only thing written to the phone outside the app.
- Other users: accounts, sharing, more than one phone.

### 9.12 Parked leftovers (not part of Phase B)

- ~~`PrivateTmp=true` on `photorank.service`~~: added 2026-11-29 (the owner's call). It hides Quick pick's temporary files from the Pi's other `jcube` services and removes them if the service crashes. An explicit `--workers 1` was not added: one worker is uvicorn's default, and Full shoot's in-memory list of deleted shoots relies on it (§10.1).
- Q15: does the offline app shell work in production? The service worker skips every request to `job-joseph.com`, which is also the app's own host (Appendix A.10.7).
- Check Vane (`trade.job-joseph.com`) for the manifest-behind-Access problem: its manifest link may need `crossorigin="use-credentials"` (LEARNINGS 2026-11-28).

---

## 10. Phase B: API contract

### 10.1 Common rules

- **Routes:** `https://photorank.job-joseph.com/shoot/…`, declared before the static mount, as `/rank` is. v1's `POST /rank` and `GET /health` are unchanged.
- **Auth:** Cloudflare Access at the edge, as for `/rank`, with no app code. A request without a valid session never reaches the app: Access answers it with a redirect to its login host (§9.8 says how the phone tells). The service worker never caches these routes; it skips this host and every non-GET request.
- **IDs:**
  - `shoot_id`: 32 lowercase hex characters, random, made by the phone (`crypto.randomUUID()` without its dashes).
  - `set_id`: `s` and 2–3 digits.
  - `photo_id`: the upload name, as in v1 (SPECS §6.1). The phone makes it unique across the whole shoot (`lib/uploadNames.js`). At most 255 bytes, with no `/` and no NUL.
- **Uploads** (`sets` and `photos`): multipart, field `files`, each part's filename its `photo_id`. Every file must be a shrunk JPEG, or the request is a 422 and nothing from it is kept:
  - it decodes;
  - 1,470,000–1,530,000 pixels (1.5 MP ± 2%);
  - at most 1.5 MB;
  - only the segments a decoder needs: SOI; APP0 only as the plain 16-byte JFIF header with no thumbnail; APP14 only as the 12-byte Adobe header; exactly one SOFn; DHT, DAC, DQT, DRI, DNL; SOS with its data (RSTn inside it); and EOI as the last two bytes. This is `src/lib/stripJpeg.js`'s allowlist plus the plain JFIF header (`api/shrunk_jpeg.py`). It refuses EXIF and XMP (APP1), ICC (APP2), IPTC (APP13), comments, unknown markers and anything after the image. A canvas JPEG passes once stripped (§9.2).
  - The 422 names each refused photo in `photo_ids` and counts the reasons ("metadata segment (APP2) (3)"). A reason never quotes the file.
- **Size:** at most 20 files a request. With 1.5 MB each that is 30 MB, so a `Content-Length` over 32 MB is a 413 before parsing. The body is also counted as it streams, so a request without `Content-Length` can't pass the limit either. Cloudflare's own limit is 100 MB.
- **Fields:** only `files`. Any other field (`capture_times`, `orientations`, anything) is a 422 and nothing is stored.
- **Time:** Cloudflare drops a request after 100 s (524). Each request has a server budget of 85 s. A set's Gemini attempt times out at 45 s (google-genai `HttpOptions.timeout`), and the existing retries run only while the budget still allows a full attempt. google-genai sends the timeout to Google as the request's deadline, and Google refuses one under 10 s (400 `INVALID_ARGUMENT`), so a first attempt may be shortened to fit the budget but never below 10 s. An attempt past its deadline comes back as a 504 `DEADLINE_EXCEEDED` just before the timeout (measured in B1). The final round makes one attempt, of up to 80 s. A request that runs out of budget is a 504 `deadline`.
- **Errors:** JSON `{"detail": {"code": "…", "message": "…"}}`. Where the phone needs a list to act on, `photo_ids` is added; it is never logged.
- **Logging:** status, code, counts and timings only. Never photo IDs, set membership, Gemini replies or notes (privacy rule 2). An exception is logged by its type and line, never its message. uvicorn's access log has each request's path, so a shoot's random ID and its set IDs, as for every route; never a photo ID.
- **Idempotency:** a write is keyed by `(shoot_id, photo_id)` and replaces that file (written to a temporary name, then renamed). The Pi stores no scores, so a set sent again is scored again, and the phone keeps the first result it received. Sending again is always safe.
- **Deleted shoots:** `DELETE` keeps the `shoot_id` on an in-memory list for an hour. A write to it in that hour is a 410 `deleted` and stores nothing, so a stale request can't bring a deleted shoot back.

### 10.2 `POST /shoot/{shoot_id}/sets/{set_id}`: score one set

**Request:** multipart, `files` holding the set's 1–20 shrunk JPEGs in
shooting order. Nothing else: no capture times, no orientations.

**Server:** validate every file (§10.1), store them, then score in place:
`compute_burst_scores()` for each photo and one Gemini call for the set
(`core/shoot.py:score_group`, forced spread off), ranked by `rank_group()` with
`SHOOT_WEIGHTS`.

**Response 200:**

```json
{
  "shoot_id": "9f2c41d07a3e4b8c9d10e2f3a4b5c6d7",
  "set_id": "s07",
  "status": "scored",
  "photo_count": 5,
  "face_detected_count": 5,
  "winner_photo_id": "DSC00045.JPG",
  "top3": ["DSC00045.JPG", "DSC00043.JPG", "DSC00047.JPG"],
  "weights": { "face_sharpness": 0.1, "expression": 0.3, "subject_focus": 0.3, "composition": 0.3,
               "camera_engagement": 0.0, "exposure": 0.0, "sharpness": 0.0, "face_exposure": 0.0 },
  "gemini_latency_s": 6.4,
  "ranked": [ /* §8.1 per-photo objects in final_rank order, each with its score_breakdown */ ]
}
```

This is `core/shoot.py:group_result()`'s object (the old group object, A.9.5) plus
the IDs, `top3`, the weights and the latency.

**Errors:**

| Status | `code` | When | The phone |
|---|---|---|---|
| 422 | `bad_request` | a malformed ID, 0 or more than 20 files, a repeated `photo_id` | fails the set; Details (it's a bug) |
| 422 | `not_shrunk` | a file fails validation (`photo_ids` lists them) | fails the set; Details (it's a bug) |
| 413 | `too_large` | over 32 MB | fails the set; Details (it's a bug) |
| 410 | `deleted` | the shoot was deleted in the last hour | drops the request (it's stale) |
| 500 | `config` | no Gemini key | stops the run: "Scoring is unavailable" |
| 502 | `gemini_failed` | Gemini failed after its retries | retries (§10.7) |
| 503 | `sweep_failed` | storage cleanup is failing (§9.4) | stops the run and says so |
| 504 | `deadline` | the 85 s budget ran out | retries |
| 507 | `store_full` | the store is over its cap, or the disk is full (§9.4) | stops the run and says so |
| 500 | `internal` | anything else (a bug); its type and line are logged | fails the set; Details |

Photos stored before a 502 or 504 stay stored, since they are valid, and the
retry replaces them.

### 10.3 `POST /shoot/{shoot_id}/photos`: store only

For a shoot of 40 photos or fewer, and for sending again any photos the final
round reports missing. The request is as in §10.2, with 1–20 files; they are
validated and stored, never scored.

**Response 200:** `{"shoot_id": "…", "stored": 20}`. **Errors:** as §10.2,
without the Gemini ones (500, 502, 504).

### 10.4 `POST /shoot/{shoot_id}/final`: rank the pool

**Request** (JSON), 2–60 photos in shooting order, each already stored:

```json
{
  "photos": [
    { "photo_id": "DSC00003.JPG", "set_id": "s01" },
    { "photo_id": "DSC00004.JPG", "set_id": "s01" },
    { "photo_id": "DSC00012.JPG", "set_id": "s02" }
  ]
}
```

`set_id` only feeds the same-set hint (§9.3).

**Response 200:**

```json
{
  "shoot_id": "9f2c41d07a3e4b8c9d10e2f3a4b5c6d7",
  "pool_size": 60,
  "prompt_version": "final-1",
  "gemini_latency_s": 52.1,
  "order": [
    { "rank": 1, "photo_id": "DSC00045.JPG", "reason": "Genuine laugh, clean background, the spires frame her" },
    { "rank": 2, "photo_id": "DSC00112.JPG", "reason": "…" }
  ]
}
```

`order` names every pool photo exactly once. `prompt_version` lets the
evaluation tell results from different prompts apart.

**Errors:**

| Status | `code` | When | The phone |
|---|---|---|---|
| 422 | `bad_request` | fewer than 2 or more than 60 photos, a repeat, a malformed ID | fails the round; Details (it's a bug) |
| 404 | `unknown_shoot` | nothing is stored for this shoot (deleted, or swept) | sends the pool again with §10.3, then retries once |
| 409 | `missing_photos` | some photos aren't stored (`photo_ids` lists them) | sends those with §10.3, then retries once |
| 410 | `deleted` | the shoot was deleted in the last hour | drops the request |
| 500 | `config` | no Gemini key | stops: "Scoring is unavailable" |
| 502 | `gemini_failed` | the reply was unusable (bad JSON, or not every photo exactly once) | retries once |
| 504 | `deadline` | the 80 s attempt timed out | retries once |

### 10.5 `DELETE /shoot/{shoot_id}`

Deletes the shoot's directory and returns 204, also when there was nothing to
delete. A delete that fails is a 500 `delete_failed`, and the phone keeps it
in `pending_delete`. The phone sends it on **New shoot**, after aborting its own requests
for that shoot. One that fails is retried at the next launch (§9.5). In production `DELETE` is same-origin;
the dev server runs on another origin, so it needs `DELETE` added to the CORS
`allow_methods`.

### 10.6 `GET /shoot/limits`

The phone's pre-flight check and sign-in probe (§9.8), and the limits it
works to:

```json
{
  "status": "ok",
  "max_set_photos": 20,
  "max_final_photos": 60,
  "small_shoot_max": 40,
  "target_pixels": 1500000,
  "pixel_tolerance": 0.02,
  "max_file_bytes": 1572864,
  "retention_days": 7,
  "sweep_ok": true
}
```

No side effects, and sent with `Cache-Control: no-store`. The phone's own
constants must match these. A mismatch means a stale page (both ship from one
repo), so the app says so instead of working around it, and updates once the
shoot ends (§9.8).

### 10.7 The phone's retry rules

| Outcome | Set or photos request | Final request |
|---|---|---|
| Network error, 502, 504, 524 or another 5xx | retry after 5 s, then after 20 s; then the set is **failed**, with Retry | retry once after 5 s; then "Couldn't rank the shortlist", with Retry |
| Auth (§9.8) | pause the run; after sign-in, send again what was in flight | the same |
| 404, 409 | not used | send the missing photos (§10.3), then retry once |
| 410, 413, 422, 500, 503, 507 | stop that request and show the code's message; 413 and 422 also go to Details (each is a bug) | the same |
| The app went to the background mid-request | send it again on return | the same |

Every request has a 95 s client timeout (`AbortSignal.timeout`), just under
Cloudflare's 100 s.

---

## 11. Phased build plan

Each phase, and each Phase B step, is independently shippable and has an
explicit gate, following the ROADMAP pattern.

### 11.1 Phase A: Grouping and shoot scoring engine (CLI + evaluation). Done.

**Goal:** prove the grouping and per-set picks on Wat Arun, from the terminal, before any UI work.

Prerequisite: the Gemini model swap to `gemini-3.8-flash` (thinking level "low") ships separately, before Phase A starts (Q20).

In scope:
- `core/group.py`: EXIF time (PIL; `SubsecTimeOriginal`), dHash, HSV histogram, the §7.3 decision table, post-pass, and boundary reasons.
- `core/profiles.py`: `SHOOT_WEIGHTS` plus validation for the 8-axis set.
- `core/score_vision.py`: `batch_size` parameter and a shoot-mode prompt addendum (and a spread on/off switch for evaluation).
- `core/rank.py --mode shoot --input <folder>`: group, then face and Gemini scoring per group, then rank. Output JSON in the §A.9.5 shape plus grouping (§7.5).
- `scripts/eval_shoot.py` and the answer-key format (§12).
- `tests/fixtures/grouping_golden.json` and unit tests for the decision table.

Out of scope: API, frontend.

**Gate:** on Wat Arun, the §12 targets are met (or the owner accepts the measured numbers). Thresholds and weights are set from the sweep, and LEARNINGS.md is updated with what the evaluation showed.

**Gate passed (2026-11-26).** Measured on Wat Arun (187 photos, 36 labelled
sets) with the chosen defaults, forced spread off, 3 Gemini runs:

| Metric | Measured | Target | |
|---|---|---|---|
| Corrections needed | **3** (1 merge, 2 splits) | ≤ 3 | met |
| Boundary F1 (precision / recall) | 0.96 (0.97 / 0.94) | ≥ 0.90 | met |
| Exact-set match | 86% | ≥ 80% | met |
| Oracle top-1 | **44%** (42–47% over runs) | ≥ 50% | below target; within Gemini's run-to-run range; **accepted by owner** |
| Oracle top-3 | **79%** (78–81%) | ≥ 80% | 1 point below target; within run-to-run range; **accepted by owner** |
| MRR | 0.63 | reported | random top-1 baseline 23% |
| End to end vs oracle top-1 | 44% vs 47% (run 1) | within 10 points | met; 2 shortlist holes |
| Gemini latency per set call | about **1 s per photo**: about 3 s + 0.8 s per photo (mean 4.4 s for 2 photos, 12.9 s for 13), slowest 16 s over 214 calls | none | for the Phase B estimates (§9.2, §9.3) |

The owner first accepted the gate on the 34-set figures (top-1 46%, top-3
81%), measured before sets 2 and 8 could be scored. With every set scored, set 2
is the main difference: Gemini ranks the owner's pick 4th or 5th of 5.
Gemini latency per set peaked at 16 s (13 photos: 15.9 s).

**Defaults chosen:**
- Grouping: fixed time rule, `T_SOFT` 15 s, `H_LOW` 10, `C_LOW` 0.15, others unchanged (`GROUPING_VERSION` 2, §7.3). The adaptive time rule stays available, off.
- `SHOOT_WEIGHTS`: face_sharpness 0.1, expression 0.3, subject_focus 0.3, composition 0.3, all other axes 0 (§6.3).
- Forced spread off in shoot mode (Q6).

With every set scored, every candidate weight set in the report (expression
alone included) is within run-to-run range of the best, so the weights are not
what limits top-1. The full report is `eval_shoot.py --stage all` (§12.7).

*Shippable as:* a working CLI for culling a shoot on the laptop or Pi.

### 11.2 Phase B: build steps

Each step is one PR, mergeable and deployable on its own under CLAUDE.md's
"Merging and Deploying", with a gate the owner checks on the phone. B1, B2 and
B5 change how photos are stored, so each needs the owner's OK before it is
merged ("Stop and ask"). Every step updates CLAUDE.md, SPECS.md and ROADMAP.md
for what it ships. B0 comes first so the top 10s are labelled before any
final ranking has been seen (§9.9). The other steps follow the order the
owner suggested.

#### B0: Top-10 labeller

- **Builds:** `label_shoot.py --key`, the Top 10 mode, the default pick for a one-photo set; `top10` in the key format, `resolve_key()` and `validateKey()`; tests; `eval/README.md` (§9.9).
- **Gate:** Wat Arun's key gains your `top10`, exported from the labeller and committed. Checked in the labeller page; nothing changes on the phone or the Pi.
- *Built 2026-11-29. A key's sets, picks, `acceptable` near-ties and top 10 survive a re-export unchanged (tested).* **Gate passed 2026-11-29:** the owner's top 10 is in `eval/wat_arun/answer_key.json`, which gained only `top10` (sets and picks unchanged).

#### B1: Pi storage, the set endpoint and the sweep timer

- **Builds:** an `api/shoot.py` router with the §10.1 rules and validation, the store (§9.4), §10.2 sets, §10.5 `DELETE` and §10.6 limits. Scoring in place, with no `ingest()` copy. A per-attempt Gemini timeout and the request budget. `deploy/photorank.service` (adding `StateDirectory`, `StateDirectoryMode` and `UMask`) and `deploy/photorank-sweep.{service,timer}`, with how to install them. SPECS §6 and §7.
- **Gate (phone):**
  1. Quick pick still ranks a burst and a set.
  2. `https://photorank.job-joseph.com/shoot/limits` opens and shows `"sweep_ok": true`. This proves Access and routing.
  3. I run a smoke script against the Pi with Wat Arun's first 3 sets and report: each set's top 3; the files in `/var/lib/photorank/shoots/` (mode 0600, hashed names, valid JPEGs with no metadata); a set sent twice leaving the same files; a `DELETE` leaving nothing; a back-dated `.created` swept by the timer.
- **Found out here:** whether google-genai's timeout behaves as expected; whether Chrome's canvas JPEGs pass the allowlist (tested with headless Chromium's output).
- *Built 2026-11-29; approved by the owner and merged (PR #29), keeping the 6 d 22 h expiry. Gate pending: the unit install, the phone checks and the live smoke test.* Found:
  1. **The timeout works as a hard cap,** enforced by Google: google-genai sends it as the request's deadline, an attempt past it returns 504 `DEADLINE_EXCEEDED` just before it, and Google refuses a deadline under 10 s (§10.1).
  2. **Chrome's canvas JPEG fails the allowlist as it comes:** it embeds a 472-byte sRGB ICC profile (APP2). Stripped with the phone's own `stripJpeg.js` it passes, with identical pixels, so B2 strips every canvas output (§9.2).
  3. Before merging, `scripts/smoke_shoot.py` passed 16 of 16 checks against the branch on port 8017 with a scratch store and real Gemini (Wat Arun's first 3 sets: 4, 5 and 4 photos, Gemini 5.7–8.2 s, requests 8–12 s, three in flight). After deploying it runs against the live store with `--sweep timer` for the gate.
  4. The expiry is 6 days 22 hours, not 7 days, so no copy is on disk at 7 days with an hourly sweep (§9.4).
- **Gate, 2026-11-29**, after the owner installed the units (with `PrivateTmp=true`, PR #31):
  1. Passed: Quick pick ranks fresh photos on the phone.
  2. Passed on the laptop through Access (`"sweep_ok": true`). On the phone the address had a space after the slash (`/%20shoot/limits` in the log), which the server answers with the app shell like any unknown path. **Passed on the phone 2026-11-29** (`"sweep_ok": true`): B1's gate is closed.
  3. Passed: `scripts/smoke_shoot.py --sweep timer` on the live store, 16 of 16 checks. The three sets took 5.5–5.8 s of Gemini each, the files were 0600 in 0700 directories with hashed names, and the timer's first run (16:00:01) deleted the back-dated shoot. No log line names a photo.

#### B2: Phone prepare, group and upload loop

*Split on 2026-11-29 into three PRs, each with its own gate on the phone (approved by the owner). B2a and B2b each wait for the owner's OK before merging: B2a stores photos on the phone, B2b sends them to the Pi. B2c can merge once its tests pass. A collapsible **Debug** section on the Full shoot screens shows what the gates read off the phone; it stays until B6.*

##### B2a: Prepare and group, on the phone only (nothing is sent)

- **Builds:** the Quick pick | Full shoot switch and additive picks (de-duplicated by `(name, size)`; JPEG only, 2–300; each pick prepared before the next, "Add more photos" on the sets screen); prepare (§9.2 step 2: the tags and frame size from the first 128 KB, the 200 MP guard, a fixed 1.5 MP, stripping the canvas output, the Pi's own check on every copy, fingerprints, a thumbnail); `lib/group.js` reproducing the golden fixture; the IndexedDB store (§9.5) with its format version and "This shoot was saved by an older version · Start new"; resume after a kill and a re-pick of the photos Android took back, after checking which it can still read (§9.2, §9.8), both matched by `(name, size)`; the Details log; the 7-day clear; New shoot (on the phone only); the room check, `persist()` and the wake lock. It stops after grouping, at "Found 35 sets", with each set's thumbnails.
- **Gate (phone, with Wat Arun's 187 originals):**
  1. Pick 100: preparing starts at once. Then "Add more photos" and pick the other 87. Preparing finishes without a crash, the screen stays on, and Debug shows the time per photo and "Picks: 100 + 87". *Changed 2026-12-03 from "Pick all 187".*
  2. "Found 35 sets". Debug's boundary fingerprint reads `dcaf21eb`, the CLI's (§12.5). *Was `5ddbdd0f`, a hash of names, which Android's picker changes (2026-11-30).*
  3. Debug shows "187 of 187 copies pass" the Pi's check, with segments `SOI · DQT×2 · SOF0 · DHT×4 · SOS · EOI`: no APP1 (EXIF), no APP2 (colour profile).
  4. Kill the app mid-prepare and reopen it: it says how many are prepared. Pick the photos again: it says how many it matched and how many are ready, and "Continue preparing" prepares only the rest. Debug's "Stops" says where the app was when it closed. Then, mid-prepare, leave the screen (go home, a screenshot, or the screen off): back on screen it checks which photos it can still read and carries on by itself; only if Android took some back does it ask for those, saying why. Debug's "Access checks" says how many of each pick could still be read. *Leaving the screen added 2026-12-02; carrying on by itself 2026-12-03.*
  5. Close and reopen: the shoot opens as it was, and the Quick pick screen offers it. New shoot empties the phone's storage (Debug: stored 0 photos).
  6. Debug's "Simulate a shoot saved by an older version", then "This shoot was saved by an older version · Start new". *Changed from "I deploy a build with the format version bumped": the live build is only ever built from `main`.*
- **Found out here:** the picker's limit at 187 (Q4: 100 a pick, 2026-12-02); prepare time per photo on the phone; IndexedDB room and write speed; `createImageBitmap` resize support; whether `persist()` and the wake lock are granted to the installed app.
- *Built 2026-11-29; merged and deployed 2026-11-30 (PR #33, the owner's OK).* Before merging, the whole flow ran in headless Chromium on the Pi (`tests/test_full_shoot_e2e.py`): nothing but the app's own files was requested, every stored copy passed `api/shrunk_jpeg.py` with no EXIF and no colour profile, a rotated photo and a 52 MP one came out upright, a killed run prepared only the rest. Wat Arun's 187 originals through the real app gave the CLI's 35 sets exactly (§12.5), at about 0.56 s a photo.
- *Gate, first try (2026-11-30, the owner's phone, Chrome 158):* items 1–3 passed on the third run: 187 of 187 prepared, 35 sets, 187 of 187 copies pass with `SOI · DQT×2 · SOF0 · DHT×4 · SOS · EOI`, 0.85 s a photo. The fingerprint differed (`25f3d432`) only because it hashed names; all 34 boundaries match the CLI's by reason and gap. Two runs stopped mid-prepare, at a screenshot and when the screen went off, and resume was unusable: a re-pick matched nothing (LEARNINGS 2026-11-30).
- *Follow-up (merged 2026-11-30, PR #34):* re-picks matched by `(name, size)`; the re-pick screen with its counts and "Continue preparing"; preparing pauses off screen; the wake lock taken again after any drop; every photo decoded straight to 1.5 MP, the frame header found past 128 KB; Debug records stops, pauses and re-picks; the fingerprint from set sizes and capture times. New browser tests: the renderer crashed mid-photo, then re-picks with new dates (one partial, one not in the shoot) and Continue; preparing paused while hidden, and the wake lock taken again.
- *Gate, second try (2026-12-02, the owner's phone):* resume works: re-picking 100 + 87 matched all 187 (every one with a new date) and finished with 35 sets, fingerprint `dcaf21eb`, 187 of 187 copies pass, `Decoders: resize 187`, 0.97 s a photo. Blocking: Android took back access to the picked photos when the app left the screen during preparing (notification shade, screenshot), and once a run failed at 0 prepared right after New shoot; the picker takes 100 a pick; Debug's "Persistent storage" said "unknown" after a reopen (LEARNINGS 2026-12-02).
- *Second follow-up (merged 2026-12-02, PR #35):* going off screen during preparing stops the run, and back on screen the re-pick screen asks for the photos again; a read error keeps the photos that can still be read; Debug's "Access lost" counts what each pick could still read; "Up to 100 at a time; add more after."; the preparing screen's text; Chrome's persistent-storage state read on open.
- *Gate, third try (2026-12-02 and 12-03, the owner's phone):* items 1–6 passed: 35 sets, `dcaf21eb`, 187 of 187 copies pass, `resize 187`; a killed run resumed from a re-pick; after leaving the screen it asked for a re-pick and finished; the shoot reopened intact; New shoot left 0 stored; the older-version screen showed. Found: a second pick can take back the first ("readable: 0 of 100 picked 26 s before, 87 of 87 picked 4 s before"), intermittently; after going home, all 71 photos could still be read, yet it asked for a re-pick; a re-pick's 16 photos not in the shoot were ignored (LEARNINGS 2026-12-03).
- *Third follow-up (merged 2026-12-03, PR #36, the owner's OK):* each pick is prepared at once, and the sets screen offers "Add more photos" for the next; back on screen, or after a read fails, it checks what it can still read and carries on with those, asking only for the rest at the end; no picker while photos still to prepare are held; a re-pick offers to add its photos that aren't in the shoot; Debug's "Access checks", "Picks" and "added". `scripts/phone_parity.py` picks Wat Arun as 100 + 87: the CLI's 35 sets, `dcaf21eb`. New browser tests: pick, prepare, Add more photos; going off screen and carrying on; access lost while away, then a re-pick with a photo not in the shoot, added; some photos unreadable, the rest prepared first.
- *Fourth try (2026-12-03, the owner's phone):* worse. After a pick of 100, every photo still to prepare became unreadable about 14 s after the pick, on screen, twice: "after 16 prepared, on screen; readable: 0 of 84 picked 14 s before", then after a re-pick "after 30 prepared … 0 of 70 picked 14 s before" (LEARNINGS 2026-12-03, second entry). PR #36 handles the picked files exactly as PR #35 did; only the first read comes sooner. The lead is Android's Photo Picker, which Chrome opens because `accept` lists only image types.
- *Pick test (PR #37, diagnostic only, 2026-12-03):* `/picktest.html`, linked from Debug, asks the phone. It picks with the Photo Picker (the app's `accept`), with the Files chooser (one non-image type added), or with no `accept`; then prepares at once with the app's own code, or waits 60 s first, or copies the originals into OPFS, 2 at a time, checks each copy, and deletes them. It reports when reads fail and how many photos can still be read; a re-pick counts matches by name and size and new dates. Nothing is sent (CSP `connect-src 'none'`). The owner's four tests: (1) Photo Picker, prepare at once: does the loss come back? (2) Files, all 187 in one pick, prepare at once: does access last, how many does one pick take, are the names `DSC…`? (3) Photo Picker, wait 60 s: is it the early read? (4) Files, copy: how long on the phone? The results choose the next design: the Files chooser, OPFS copies of each pick's originals (proposed 2026-12-03: about 1.1 GB for 100 Sony JPEGs; about 100 s for 100 on the Pi's SD card, an upper bound; the wording for privacy rule 6 is drafted, and storing originals needs the owner's OK), or both. B2a is done once a full Wat Arun run passes on the phone with that design.

##### B2b: The set round (sends photos to the Pi)

- **Builds:** "Add more photos" goes once the set round starts (adding photos would change sets already scored); `shootFetch()` for every Full shoot request, classing an expired sign-in as auth, never offline (§9.8); the `/shoot/limits` pre-flight; the set loop, three in flight, with §10.7's retries; a progress screen with each set's top 3, Retry for a failed set, and the total time; resume of the set round (a scored set is never sent again); New shoot's `DELETE`, with `pending_delete` retried at the next launch. A shoot of 40 photos or fewer still stops after grouping until B3.
- **Gate (phone):**
  1. A full Wat Arun run: the sets fill in with their top 3, the total time is shown, "Scored 35 of 35 sets".
  2. Kill the app during the set round: it resumes without a re-pick, and no scored set is sent twice (I check the Pi's access log).
  3. Flight mode mid-run: sets retry, then show Retry; Retry works back online.
  4. New shoot empties the phone and the shoot's directory on the Pi; done offline, it completes at the next launch.
  5. I dump the JPEG segments of every copy the Pi stored from your run.
- **Merge:** waits for the owner's OK. Its summary shows exactly what leaves the phone per photo: the multipart part (`name="files"`, `filename=<upload name>`, `Content-Type: image/jpeg`) and the JPEG's segments, with no APP1 and no APP2, from headless Chromium, from B2a's run on the phone, and from the Pi's own check; and that the request has no other field.

##### B2c: Interruptions

- **Builds:** Access expiry mid-run (the "Sign in again" tab, the probe on return to the front, resuming by itself); the Web Lock, so only one tab runs a shoot; no auto-reload while a run is in progress (§9.8).
- **Gate (phone):**
  1. Open the Access logout URL mid-run: the app says "Sign in again", never offline, and carries on after sign-in, with nothing sent twice.
  2. I deploy mid-run: the run carries on, and the app updates after New shoot.
  3. A second tab opened during a run sends nothing.
- **Found out here:** whether the installed app and a browser tab share the Access cookie.

#### B3: The final round and the small-shoot path

- **Builds:** `core/final.py` (the pool rule, the final prompt, parsing `order` with strict IDs), §10.3 photos and §10.4 final; on the phone, the pool, the final request, a plain ordered list with reasons, and the small-shoot path.
- **Gate (phone):**
  1. Wat Arun ends in a 60-photo ordered list, each photo with its reason. The final round's time is shown.
  2. A shoot of 40 photos or fewer skips the set round: the second reference shoot once you supply it, until then 30 photos from Wat Arun.
  3. Kill the app during the final round. It resumes without uploading anything again.
- **Found out here:** final-call latency and reliability at 60 images, which decides whether to split (§9.3); whether Gemini names all 60 photos exactly once.

#### B4: Review screen and dial

- **Builds:** §9.6: the ranked list, the dial, stars, the sets view with each set's top 3 and pick changes, the viewer, and Left out.
- **Gate (phone):** the dial at 5, 10 and 20 cuts the list; stars add and remove; changing a set's pick puts the new pick in place, marked; the viewer opens originals; the shortlist survives killing the app; closing the app and reopening it the next day opens the shoot as you left it, with nothing uploaded again. Note how often you change a set's pick: it decides the Re-rank button (§9.3).
- **Found out here:** whether many thumbnails at once need lazy loading.

#### B5: Output

- **Builds:** originals copied as they join the shortlist, the re-select prompt (also when a copy fails with `NotReadableError`, §9.8), the zip writer, and Share (§9.5, §9.7). The handles are checked before copying and a re-pick is expected to be the usual path (§9.5, impact of 2026-12-02).
- **Gate (phone):**
  1. Download the top-10 zip and open it in Files: 10 originals named `01_…` to `10_…`, at full resolution, with their EXIF.
  2. Star a photo, kill the app, reopen it: the zip still has every shortlisted original.
  3. Leave the app while the final round runs, come back: it asks for the photos again (up to 100 at a time), then the zip has every shortlisted original. *Added 2026-12-02.*
  4. Share opens the share sheet and posts to WhatsApp.
- **Found out here:** storage for 20 originals; Chrome's limits on one share (§9.7).

#### B6: Evaluation

- **Builds:** `eval_shoot.py --stage final` and its report (§9.9); runs on Wat Arun (3 runs) and on the second shoot once supplied; a LEARNINGS entry.
- **Gate:** the numbers are in the PR and LEARNINGS, and you set the pass bar.
- **Found out here:** whether pool coverage caps recall, which happens when photos in your top 10 aren't in their set's top 2.

### 11.3 After Phase B

Candidates only, none planned: a Re-rank button after pick changes (§9.3);
uploading sets while later photos are still being prepared; a warning before
the Access session expires (Q14); and Phase A's leftovers, which are
eye-region sharpness, the adaptive time rule and a face-based blur gate.

---

## 12. Evaluation against a hand-labelled answer key

### 12.1 Answer key format

`eval/<shoot>/answer_key.json`. It contains filenames only, no image data.
Photos stay in git-ignored `input/`. The key itself is committed under
`eval/` (Q16, decided).

```json
{
  "shoot": "wat_arun_2026",
  "camera": "Sony A7 III, 85mm f/1.4",
  "photo_count": 180,
  "sets": [
    { "set": 1, "first": "DSC01001", "last": "DSC01012", "pick": "DSC01007" },
    { "set": 2, "first": "DSC01013", "last": "DSC01020", "pick": "DSC01016" }
  ]
}
```

Rules for whoever labels it:
- Sets must cover every photo, contiguously, with no overlaps. The harness validates this.
- Exactly **one** pick per set: the frame you would post.
- Optional `"acceptable": ["DSC01008"]` for near-ties, reported as a separate lenient metric only.
- Optional `"top10": ["DSC01007", …]` (Phase B, §9.9): the 10 photos you would post from the whole shoot, all different, all in the shoot (every photo if it has fewer than 10), in any order. Feeds the shortlist metrics only.
- **What makes a new set** (Q17, decided): a new set is any photo the owner might post alongside the others as its own photo. The same spot with a framing change (e.g. full-length to headshot) counts as a **new** set.

### 12.2 Boundary metrics

Adjacent pairs are treated as N−1 binary decisions (boundary or not):

| Metric | Definition | Initial target |
|---|---|---|
| Boundary precision / recall / F1 | Over the N−1 pairs | F1 ≥ 0.90 |
| **Corrections needed** | False positive boundaries (each needs a merge) + missed boundaries (each needs a split) | **≤ 3 on Wat Arun** |
| Exact-set match | Fraction of true sets reproduced exactly | ≥ 80% |
| ±1 tolerant F1 | A boundary off by one frame counts as a hit | Reported only |

"Corrections needed" is the headline because it measures user effort
directly. Each merge or split is one tap.

**Threshold calibration:**
1. Plot `dt`, `dh`, and `dc` distributions for true-boundary pairs vs non-boundary pairs.
2. Grid-sweep the §7.3 thresholds and plot F1 and corrections.
3. Choose values from the **centre of a stable plateau**, not the single best point, to avoid overfitting one shoot.
4. Run the same sweep with the adaptive time term (§7.3) and keep it only if it wins clearly.

### 12.3 Pick metrics (two levels, to separate scoring from grouping)

**(a) Oracle grouping:** score each **true** set from the answer key.

| Metric | Definition | Initial target |
|---|---|---|
| Top-1 accuracy | Model #1 == key pick | ≥ 50% |
| Top-3 accuracy | Key pick in model top 3 | ≥ 80% |
| MRR | Mean of 1 / (rank of key pick) | Reported |
| Random baseline | Expected top-1 = mean(1/set size) | Reported for context (about 10–15% for sets of 5–15) |

**Ablations** on the same scored data (every score is saved by the harness
locally, so weights can be re-run without new Gemini calls):

| Variant | Purpose |
|---|---|
| face_sharpness only | Is face sharpness alone a strong picker at f/1.4? |
| Gemini axes only (set-mode weights renormalised) | What Gemini adds on its own |
| SHOOT_WEIGHTS (combined) | The design default |
| Combined, prompt spread on vs off (Q6) | Does forced spread help or invent differences? |

Expected result: combined beats either alone. If one alone matches the
combined result, simplify and record the finding in LEARNINGS.md.

**Weight tuning:** a coarse grid over SHOOT_WEIGHTS (0.05 steps, sum = 1)
using oracle top-1, then top-3 as tiebreak. With a single shoot, prefer round
weights near the plateau over the exact optimum. Use leave-one-shoot-out once a
second shoot is labelled.

**Gemini nondeterminism:** run oracle scoring 3 times. Report mean ± range
for top-1 and top-3. A change in weights or prompt only counts if it beats
that range.

**(b) End to end:** predicted groups, then predicted winners.
- For each true set, find the predicted group containing the key pick. It is a **hit** if that group's winner is the key pick.
- Also report the number of true sets that have **no** winner of their own (merged into another set's group). These are the shortlist holes a user would need a split to recover.
- Target: within 10 percentage points of oracle top-1.

### 12.4 Diagnostics to record (feed LEARNINGS.md)

- Face detection rate on Wat Arun (`face_detected` false share) and top-1 restricted to face-detected sets.
- **Resolution ablation:** `face_blur_raw` ranking at 1.5 MP vs 3 MP vs full resolution face crops. Does 1.5 MP downscaling hide the f/1.4 focus misses we rely on? This decides Q18.
- Gemini latency per call vs group size (5, 10, 15, 20 images), **re-measured on `gemini-3.8-flash` (thinking level "low")**. The old job-timing estimates (A.9.9) came from 2.0 Flash and must not be reused. *Measured 2026-11-26 for sets of 2–13: §11.1.*
- Full-image `blur_raw` distribution on good frames, to confirm turning the v1 blur gate off was right.

### 12.5 Phone-path parity

Run the PWA in a debug build on the same 180 files. Export
`{photo_id, captured_at_ms, time_source, dhash, hist}` and run the Python
decision table on those features and on PIL-extracted features. Pass if the
boundary sets are identical. If not, the evaluation reports which pairs
differ and by how much.

**Done in B2a, 2026-11-29: identical.** `scripts/phone_parity.py` runs every
original through the real app in headless Chromium on the Pi (the phone's
decode, canvas, fingerprint and grouping code) and compares its stored
features with the CLI's (`core/group.py` on `ingest()`'s copies). On Wat
Arun's 187 photos:

| | |
|---|---|
| Sets | 35 and 35, identical; no pair decided differently |
| Boundary fingerprint | `dcaf21eb` both, and in the app's Debug (set sizes and capture times; B2a's first fingerprint hashed names: `5ddbdd0f`) |
| Capture times | 187 of 187 equal (all `exif`: the A7 III writes no sub-seconds) |
| Same photo, phone vs CLI | dHash: 2 bits at most, 0.11 on average (19 photos differ at all); histogram distance: 0.065 at most, 0.023 on average |
| Same pair, phone vs CLI | dh: 2 at most, 0.18 on average; dc: 0.037 at most, 0.005 on average |
| Prepare time | 0.56 s a photo median (headless Chromium on the Pi) |
| Decoding | Since 2026-11-30 straight to 1.5 MP (`resize 187`), pixels identical to B2a's full decode: the same numbers as above |
| The owner's phone (2026-11-30) | 35 sets; all 34 boundaries the CLI's, in order, by reason and gap; dh within 2 bits and dc within 0.021 of the CLI's; 0.85 s a photo |

The histograms differ most: Chrome's decoder and canvas resampling are not
OpenCV's, and the HSV bins are narrow. Both photos of a pair shift together,
so pair distances move far less. The gate checks the real phone the same way:
its Debug shows the boundary fingerprint.

### 12.6 Device metrics (Phase B, step B2's gate, §11.2)

- Peak memory and crash-free completion for 187 × 12 MB on the target Android phone.
- Time per stage (prepare, upload, scoring) and total wall clock.
- Resume tests: kill during compression, upload, and scoring.

### 12.7 Harness

```bash
PYTHONPATH=. ./venv/bin/python scripts/eval_shoot.py \
  --input input/wat_arun --key eval/wat_arun/answer_key.json \
  --stage grouping|oracle|e2e|all \
  --cache output/eval_wat_arun_scores.json    # saved scores so weight sweeps don't re-call Gemini
  --runs 3
```

It writes a Markdown report to `output/` (git-ignored). Scores are cached
locally because this runs on the developer's own machine with their own
photos. The service privacy rules (no caching on the Pi) don't apply to an
offline eval cache, but the cache contains only numbers and filenames.

### 12.8 Shortlist metrics (Phase B)

The `top10` key field, the `--stage final` metrics and the second reference
shoot are specified in §9.9.

---

## 13. What stays the same (v1 guard rails)

- `POST /rank`, auto burst/set detection, profiles, profile switcher, `sessionStorage` persistence, and the v1 screens are unchanged. The only shared-code change is the Access-expiry detection in `api.js` (§9.8), which only makes error messages more accurate.
- Quick pick's privacy rules are unchanged: every photo is deleted before `/rank` responds. Only Full shoot keeps shrunk copies on the Pi (§9.4).
- Gemini is still never asked about sharpness or exposure.
- Every score still carries the full breakdown. Nothing is shown as a bare number.
- No default scores on failure.
- Weights are validated to sum to 1.0 on load.

---

## 14. Open questions

These are deliberately not decided here. Each one names the default this doc
assumed so work isn't blocked. Owner review on 2026-10-03 marked each item
**DECIDED**, **DEFAULT ACCEPTED** (the assumed answer stands), or left it open.

1. **Privacy rule change on the Pi.** The async job model needs per-job state across requests: scores in memory until fetched or expired (30 min idle), and photos on disk from chunk receipt until their group is scored. Is this acceptable as an amendment to SPECS §7.3 ("no caching, nothing persists between requests")? *Assumed: yes, with per-group deletion, TTL reaper, and startup sweep.* **DECIDED (2026-10-03):** Yes. Per-job state is approved as an amendment to SPECS §7.3, with per-group deletion, TTL reaper, and startup sweep as described. **No longer needed (2026-11-26):** with one set per synchronous request (J9, §10; the old note is in A.9) there is no per-job state, so v1's guarantee holds unchanged. **Changed again (2026-11-29):** the Pi now keeps Full shoot's shrunk copies for up to 7 days (§9.4). SPECS §7 and CLAUDE.md privacy rules 1, 3 and 6 are amended for it; Quick pick's guarantee is unchanged.
2. **DEFAULT ACCEPTED.** **Max photos per shoot.** *Assumed 300.* Is there a real upper bound (e.g. a 600-photo wedding)? **Phase B (2026-11-29):** about 20–300 photos, up to about 40 sets (§9.1).
3. **DEFAULT ACCEPTED.** **Time budget.** What end-to-end wall-clock time is acceptable for 180 photos? *Assumed ≤ 8 min*, since v1's < 90s target doesn't scale. **Phase B (2026-11-29):** "minutes"; estimated at 4–6 min for Wat Arun (§9.2), measured in B2–B3.
4. **Picker limits on the target phone.** Does the Android photo picker allow 180 selected at once through `<input type=file multiple>`? Some devices cap a single selection (often around 100). *Assumed: additive selection covers it.* Needs a device test. **Phase B (2026-11-29):** still open; a second pick adds more, and step B2 finds out (§11.2). **ANSWERED (2026-12-02):** the owner's phone takes at most 100 a pick; 187 is picked as 100 + 87, and the screens say "Up to 100 at a time; add more after."
5. **DEFAULT ACCEPTED.** **Profiles in full shoot mode.** Should the user's profile (family/portrait/…) apply, for example blended as `face_sharpness w + (1−w) × profile`? Or is one fixed `SHOOT_WEIGHTS` set enough? *Assumed: fixed SHOOT_WEIGHTS for A–B.* **DECIDED (2026-11-29):** no profiles in shoot mode (§9.11).
6. **DEFAULT ACCEPTED.** **Forced score spread in the Gemini prompt.** Keep or drop it for within-set scoring? *Decided by the §12.3 ablation.* **DECIDED (2026-11-26):** off in shoot mode. See §6.2.
7. **DEFAULT ACCEPTED.** **IndexedDB retention.** Is 24h auto-purge the right TTL? Should a session be cleared automatically after the user exports the shortlist? **DECIDED (2026-11-29):** one shoot at a time, kept 7 days (the same as the Pi) or until "New shoot", not cleared on export (§9.5).
8. **DEFAULT ACCEPTED.** **Stars and export.** Should winners be starred by default, or nothing starred until the user acts? Is the shortlist output a filename list (to find originals), shared compressed copies, or shared originals? *Assumed: nothing starred by default, plus a "Star all winners" button. Copy filenames always, share where possible.* **DECIDED (2026-11-29):** the shortlist is the dial's cut plus stars (§9.6). The output is a zip of the shortlisted originals in rank order, with Share as a second button (§9.7). Copy filenames is dropped.
9. **DEFAULT ACCEPTED.** **EXIF parser.** Use `exifr` lite (a new dependency, about 10 KB) or a hand-written JPEG APP1 reader (no dependency, JPEG-only)? *Leaning towards `exifr`.* **DECIDED (v1, 2026-11-27):** the hand-written reader (§5.1).
10. **DEFAULT ACCEPTED.** **uvicorn workers.** Does the Pi's systemd unit run a single worker? In-memory job state needs one. Must verify before Phase B. **No longer needed (2026-11-26):** there is no in-memory job state with one set per request (J9, §10).
11. **tmpfs for job files on the Pi.** Mount the job root on `tmpfs` so a power cut leaves nothing on disk? It depends on Pi RAM. 70 MB peak is small. **DECIDED (2026-10-03):** Check whether `/tmp` is already tmpfs on the Pi (`findmnt /tmp`) before adding a mount. **Moot (2026-11-29):** Phase B keeps the shrunk copies on the SD card on purpose (§9.4); only request parsing uses `/tmp`, which is tmpfs.
12. **DEFAULT ACCEPTED.** **Partial-job semantics.** Is "failed groups shown with retry, other groups delivered" acceptable under the v1 rule "partial results are not acceptable"? *Assumed: yes. Atomicity is per group (one Gemini batch).* **Phase B (2026-11-29):** a failed set holds up the final round until it is retried or explicitly left out (§9.3).
13. **DEFAULT ACCEPTED.** **Override and star after edits.** When a set with an override or star is split or merged, should they follow the photo (assumed) or reset? **Moot (2026-11-29):** merge and split are out of scope (§9.11).
14. **DEFAULT ACCEPTED.** **Session-expiry warning.** Is it worth adding `GET /session` (reading the `Cf-Access-Jwt-Assertion` `exp` claim for display only) so the app can warn before a long upload? *Assumed: Phase C, only if expiries happen mid-shoot.* **Phase B (2026-11-29):** expiry is detected and the run resumes after sign-in (§9.8); a warning stays a candidate for later (§11.3).
15. **DEFAULT ACCEPTED.** **Service worker host check.** Confirm whether the offline shell actually works in production (A.10.7). If not, fix it separately from v2. **Parked (2026-11-29):** §9.12.
16. **Committing the answer key.** It contains only filenames and set ranges. Commit it under `eval/`, or keep it git-ignored next to the photos? **DECIDED (2026-10-03):** Commit the answer key under `eval/`. Filenames only.
17. **What counts as a set?** For example, does a change from full-length to headshot at the same spot start a new set? This decides both labelling and how sensitive the threshold for "strong change" (`H_HIGH`/`C_HIGH`) should be. Needs the owner's definition before labelling. **DECIDED (2026-10-03):** A new set is any photo the owner might post alongside the others as its own photo. The same spot with a framing change (e.g. full-length to headshot) counts as a NEW set. Added to the §12.1 labelling rules.
18. **DEFAULT ACCEPTED.** **Upload resolution for full shoot.** If the §12.4 ablation shows 1.5 MP hides focus misses, options are about 3 MP uploads (roughly 2× bytes) or a phone-side face crop (no reliable browser face detector, so this is hard). *Assumed: 1.5 MP until data says otherwise.* **Phase B (2026-11-29):** a fixed 1.5 MP for every photo (§9.2).
19. **Sony sub-second timestamps.** Does the A7 III write `SubSecTimeOriginal`? Does the transfer path (Imaging Edge / card reader / cloud) keep `DateTimeOriginal` intact? Imaging Edge can also be set to transfer 2 MP copies. *Assumed: full-size originals with DateTimeOriginal kept. Check on the reference files.* **DECIDED (2026-10-03):** Partially answered. Reference files on the phone are full-size originals (4000×6000, about 10.4 MB) with capture time intact. `SubSecTimeOriginal` is still unverified. **DECIDED (2026-11-26):** the A7 III writes no `SubSecTimeOriginal` (none of the 187 Wat Arun files has it, nor `SubSecTime` or `SubSecTimeDigitized`). Capture times have 1 s resolution, so frames shot in the same second keep filename order (the `(time, filename)` sort). Every photo is `time_source: "exif"`.
20. **Gemini model.** Full shoot mode makes about 35 set calls per shoot with up to 20 images each, plus one final call with up to 60 (§9.3). The model is `gemini-3.8-flash` with thinking level "low". The model swap ships separately, before Phase A. Confirm its limits (images per request, RPM) for this usage, and re-measure latency per group on 3.8 Flash in the §12.4 diagnostics.

---

## Appendix A. Superseded designs

Kept for the record. **Do not build from this appendix.** Each part starts
with a line or two on why it was replaced; below that, the text is as it stood
on `main` at `333ddf7`. Headings are numbered A plus the old number, so old
§9.5 is A.9.5, and section references inside the moved text use the same
scheme. V2-REVIEW.md cites these sections the same way.

Some references elsewhere in the repo still use the old numbers:

| Reference | In | Now |
|---|---|---|
| "§9.5 group object" | `core/shoot.py` | The set response (§10.2) is that object plus a few fields. The old text is A.9.5. |
| "§10.4" (re-ranking a split on the device) | `scripts/eval_shoot.py`, `eval/README.md` | A.10.4. Splitting is out of scope in Phase B (§9.11); the harness still re-ranks a split from its cache. |
| "§10.3" (each set's top 3) | LEARNINGS.md, 2026-11-26 | §9.6 |
| "V2-PLAN §11" (the Phase A gate) | CLAUDE.md, ROADMAP.md | §11.1 |

### A.4 Old §4: End-to-end flow (jobs API)

*Superseded 2026-11-26 by V2-REVIEW J9 (no job system). The Phase B flow is §4 and §9.2.*

```
PHONE                                                     PI (FastAPI :8007)
─────                                                     ──────────────────
1. User picks "Full shoot", selects 180 files
2. For each file, SEQUENTIALLY:
     a. read EXIF (DateTimeOriginal + SubSec) from first 128 KB
     b. decode → canvas ~1.5 MP → JPEG blob (EXIF gone)
     c. from the same canvas: dHash64 + HSV histogram
     d. write {blob, time, hash, hist} to IndexedDB, free memory
3. Sort by capture time (filename tiebreak)
4. Boundary detection → groups (instant, on-device)
5. POST /jobs  ───────────────────────────────────────────►  create job, return job_id
6. Pack whole groups into chunks (≤20 photos / ≤10 MB)
   POST /jobs/{id}/chunks  (repeat) ─────────────────────►  save chunk to tmp dir, 202
                                                            enqueue each group:
                                                              ingest → face scores →
                                                              Gemini (1 call/group) →
                                                              merge → rank →
                                                              DELETE group's files
7. POST /jobs/{id}/finalize ─────────────────────────────►  no more chunks expected
8. GET /jobs/{id} every 3s  ◄────────────────────────────  {groups_scored: 7/19, …}
9. GET /jobs/{id}/results?since=… ◄───────────────────────  newly scored groups
10. Results screen fills in group by group
11. DELETE /jobs/{id} on "New shoot" (else TTL reaper)
```

Boundary detection runs on the phone, not the Pi. Reasons:
- The phone already has everything it needs: the original EXIF (which the Pi never sees, because canvas compression strips it) and the decoded bitmap (so the fingerprints cost almost nothing).
- Groups exist **before** upload, so each chunk can hold whole groups. The Pi can then score and delete each group right away, without holding a 180-photo shoot on disk while it waits for the last chunk. This keeps on-Pi dwell time close to v1.
- Merge and split are local edits on data the phone already holds.
- The Pi only needs filenames and group membership. Capture times and fingerprints never leave the phone.

A Python reference version of the same algorithm (`core/group.py`) exists for
the CLI and the evaluation harness (§12). The two implementations are kept in
sync with a shared golden-fixture test (§7.6), the same way
`PROFILE_WEIGHTS` is mirrored today.

### A.8.2 Old §8.2: Phone-side session (IndexedDB, database `photorank`, version 1)

*Superseded 2026-11-29: there are no jobs, chunks, merges or splits to track. Phase B's phone storage is §9.5.*

Store `sessions` (key `session_id`). At most **one** session is kept:

```json
{
  "session_id": "s_6f1c…",
  "created_at": 1759480000000,
  "status": "preparing | uploading | scoring | done | failed",
  "job_id": "j_9b2e…",
  "photo_count": 180,
  "grouping": { "...": "§7.5 shape" },
  "upload": { "chunks_sent": [0, 1, 2], "groups_uploaded": ["g01", "g02"] },
  "results": { "g01": { "...": "server group result, §A.9.5" } },
  "overrides": { "g04": "DSC01061.JPG" },
  "stars": ["g01", "g04", "g09"],
  "edits": [ { "op": "split", "group_id": "g07", "before_photo_id": "DSC01110.JPG", "at": 1759480123000 } ]
}
```

Store `photos` (key `[session_id, photo_id]`):

```json
{
  "session_id": "s_6f1c…",
  "photo_id": "DSC01007.JPG",
  "seq": 6,
  "captured_at_ms": 1759479731340,
  "time_source": "exif_subsec",
  "dhash": "c3e1f0f8783c1e0f",
  "hist": "<Uint8Array(128)>",
  "orig": { "size": 10485123, "lastModified": 1759479900000 },
  "blob": "<Blob image/jpeg ~400 KB, EXIF-free>",
  "compressed": true
}
```

**Privacy bounds for IndexedDB (relaxing the v1 "no durable persistence" client rule, as the requirements allow):**
- Only **compressed, EXIF-free** blobs plus the minimal metadata above. No GPS, no other EXIF.
- One session at a time. Starting a new shoot deletes the old one first.
- Cleared on "New shoot" and on successful "Done" (Q7).
- **Auto-purge on app load** if `created_at` is older than `SESSION_TTL` (proposed 24h, matching the Access session). Q7.
- Never sent anywhere except the job upload. Never read by the service worker.
- SPECS §A.9.7 and CLAUDE.md "Privacy on the client" get updated to describe this exception when Phase B ships.

v1's `sessionStorage` result persistence is unchanged.

### A.8.3 Old §8.3: Pi-side job state (in memory only)

*Superseded 2026-11-26 by J9: no job system, so no job state. The Pi now keeps only the shrunk copies (§9.4).*

```python
Job:
  job_id: str            # uuid4 hex, unguessable
  created_at, last_activity: float
  status: "receiving" | "scoring" | "done" | "failed" | "expired"
  expected_groups: int | None    # from create, confirmed at finalize
  finalized: bool
  chunks_seen: set[int]          # idempotency
  groups: dict[group_id, GroupState]

GroupState:
  status: "queued" | "scoring" | "scored" | "failed"
  photo_count: int
  tmp_dir: Path | None           # None once deleted
  result: dict | None            # §A.9.5 group object (scores only, no pixels)
  error: {code, message} | None
  scored_seq: int                # monotonically increasing; drives ?since=
```

### A.9 Old §9: API changes (async jobs API)

*Superseded 2026-11-26 by J9: one set per synchronous request, no job system (§10). Its privacy model, photos on the Pi only until their set is scored, is superseded too: since 2026-11-29 the Pi keeps shrunk copies for 7 days (§9.4).*

> **DECIDED (2026-11-26), V2-REVIEW J9: one set per synchronous request.**
> Phase B builds a stateless endpoint (one set in, the §A.9.5 group object out)
> instead of the jobs API described below. One Gemini call per set took
> **13.3 s for 13 photos**, the largest Wat Arun set, on `gemini-3.8-flash`
> (thinking `low`). Across all 199 calls in the evaluation the slowest was 16 s
> and the 95th percentile 12 s, far inside Cloudflare's 100 s limit. This
> section stays as written until Phase B rewrites it.
>
> This removes:
> - §A.9.1 create, §A.9.2 chunks (packing, `chunk_index`, 413 and 503), §A.9.3 finalize, §A.9.4 polling, §A.9.5 incremental results (`seq` / `since`) and §A.9.6 `DELETE`.
> - §A.9.7's one-group re-score job. A merged set is simply sent again.
> - §A.9.8's per-job state, TTL reaper and job-directory startup sweep, and the Pi-side job state in §A.8.3. Photos are on the Pi only for the length of one request, as in v1.
> - §A.9.9's job timing. Re-estimate it as prepare + upload + about (sets ÷ 4) × 10 s.
> - Open questions **Q1** (the SPECS §7.3 amendment for per-job state is no longer needed; v1's guarantee holds) and **Q10** (no in-memory job state, so nothing requires a single uvicorn worker).
> - Review findings J2, J3, J4, J6, J8 and J10, and the `DELETE` half of J7.
>
> Still needed: a timeout on each Gemini call (J1, now per request), J5's swap
> exposure (now the same as v1's), and J7's "score the phone's upload in place,
> without a second ingest copy". The phone runs up to four set requests at a
> time and must stay in the foreground while sets are scoring; a request in
> flight when the tab is backgrounded fails and is sent again. IndexedDB resume
> (§A.8.2) and Access-expiry detection (§A.10.6) are unchanged.

v1 endpoints (`POST /rank`, `GET /health`) are **unchanged**. New endpoints
live under `/jobs`. They are all on `photorank.job-joseph.com`, so Cloudflare
Access covers them with no code, and the existing service worker already
bypasses this host and all non-GET requests.

#### A.9.1 `POST /jobs`: create

```json
// request (application/json)
{ "mode": "shoot", "expected_photos": 180, "expected_groups": 19, "client_version": "2.0.0" }

// 201
{
  "job_id": "j_9b2e…",
  "limits": { "max_photos_per_chunk": 20, "max_chunk_bytes": 10485760, "max_group_photos": 20 },
  "poll_interval_s": 3,
  "expires_after_idle_s": 1800
}
```

Errors: 422 (bad mode/counts), 429 (too many active jobs, proposed cap 2,
with `Retry-After`).

#### A.9.2 `POST /jobs/{job_id}/chunks`: upload whole groups

`multipart/form-data`:

| Field | Notes |
|---|---|
| `files` | Compressed JPEGs. Filename = `photo_id`. |
| `manifest` | JSON string: `{"chunk_index": 3, "groups": [{"group_id": "g07", "photo_ids": ["DSC01101.JPG", "…"]}]}` |

Rules:
- Every file must be listed in exactly one group in the manifest, and the reverse. Otherwise the whole chunk gets a 422 and nothing is kept.
- A group must arrive whole in one chunk. One group is ≤ `MAX_GROUP` (20), so it always fits.
- **Idempotent:** a repeated `chunk_index`, or a `group_id` that is already queued or scored, returns `200 {"duplicate": true}`. The files are discarded immediately. This makes retry-after-timeout safe.
- Response `202 {"accepted_groups": ["g07", "g08"], "queued_groups": 5}`. It returns as soon as files are on disk, typically in a few seconds.

Errors: 404 (unknown/expired job), 409 (job finalized), 413 (chunk too big),
422 (manifest mismatch, >20 photos in a group, bad format), 503 (queue full,
with `Retry-After`; optional backpressure to bound on-disk dwell).

#### A.9.3 `POST /jobs/{job_id}/finalize`

`{"total_groups": 19}` → `202`. After this the job reaches `done` once every
group is `scored` or `failed`. A mismatch with groups received gives a 422.

#### A.9.4 `GET /jobs/{job_id}`: poll (small, cheap)

```json
{
  "job_id": "j_9b2e…",
  "status": "scoring",
  "groups_total": 19,
  "groups_received": 19,
  "groups_scored": 7,
  "groups_failed": 0,
  "latest_seq": 7,
  "updated_at": 1759480321
}
```

#### A.9.5 `GET /jobs/{job_id}/results?since=<seq>`: incremental fetch

```json
{
  "job_id": "j_9b2e…",
  "status": "scoring",
  "mode": "shoot",
  "weights": { "face_sharpness": 0.30, "expression": 0.30, "...": "..." },
  "latest_seq": 9,
  "groups": [
    {
      "group_id": "g08",
      "seq": 8,
      "status": "scored",
      "photo_count": 11,
      "face_detected_count": 10,
      "winner_photo_id": "DSC01118.JPG",
      "ranked": [ /* §8.1 per-photo objects, sorted by final_rank */ ]
    },
    {
      "group_id": "g09",
      "seq": 9,
      "status": "failed",
      "error": { "code": "gemini_failed", "message": "Scoring engine didn't respond for this set." }
    }
  ]
}
```

Results are held only until the job is deleted or expires.

#### A.9.6 `DELETE /jobs/{job_id}`

Removes tmp files (if any remain) and results immediately. Returns `204`.
Called on "New shoot" and "Cancel".

#### A.9.7 Re-scoring after a merge

There is no special endpoint. The client creates a **new one-group job** from
IndexedDB blobs and goes through the same create/chunk/finalize/poll path.
This keeps the server surface small.

#### A.9.8 Server lifecycle and privacy guarantees

- Each chunk is written to `/tmp/photorank_job_{job_id}/{group_id}/`. Each group's directory is deleted in a `try/finally` straight after that group is scored or fails. **Photos live on the Pi only from chunk receipt to group completion** (typically under a minute), not for the whole job.
- **TTL reaper:** every 60s, jobs idle for more than 30 min are deleted (files and results).
- **Startup sweep:** on process start, delete every `/tmp/photorank_job_*` and `/tmp/photorank_*`. `try/finally` doesn't run on power loss or a SIGKILL. The sweep closes that gap. Optional: mount the job root on `tmpfs` (Q11).
- **Rule change to flag:** SPECS §7.3 says nothing persists between requests. Full shoot mode needs job state, which is **scores in memory** across requests for the job's lifetime, plus photos across the gap between chunk upload and group scoring. This is the minimum an async job model requires. It needs explicit sign-off (Q1).
- Logging: job_id, counts, group sizes, timings, status codes. **Never** filenames or manifests.
- **Single uvicorn worker required.** Job state is in-process memory. Multiple workers would route polls to a process that doesn't know the job. Verify the systemd unit (Q10). A Pi restart loses all jobs. The client sees a 404 and re-uploads the groups it has no result for from IndexedDB, with no user action needed.

#### A.9.9 Expected timing (180 photos, about 19 groups)

| Step | Estimate | Notes |
|---|---|---|
| Phone EXIF + compression + fingerprints | 1.5–3 min | Sequential. Needs measuring on the target phone (§12.6). |
| Upload about 70 MB | 1–2 min on good 4G/Wi-Fi | Starts after grouping. Pi scoring overlaps with it, because each chunk is scored as soon as it lands. |
| Face scoring on Pi | ~0.2–0.4 s/photo | Overlaps with Gemini. |
| Gemini, 19 calls, concurrency 4 | ~5 rounds × 35–45 s ≈ 3–4 min | One call per group. Call latency for groups of up to 20 images is unmeasured. |
| **Total wall clock** | **~5–8 min** | Target to confirm in Q3. |

No single HTTP request comes near 100s.

### A.10 Old §10: Frontend

*Superseded 2026-11-29 by Phase B's flow and review screen (§9.2, §9.6). Merge, split and the copy-filenames export are out of scope (§9.11); Access-expiry detection carries over (§9.8).*

#### A.10.1 Upload screen

- Segmented control at the top: **Quick pick** (v1, 2–20) | **Full shoot** (2–300). Quick pick is the default and v1's UI is untouched under it.
- Full shoot hides the profile selector (Q5) and shows "For an ordered shoot from one session. We'll split it into sets and pick the best of each."
- If a resumable session exists in IndexedDB, show: "Resume your shoot from earlier (180 photos, 12/19 sets scored)" with **Resume** / **Discard**.

#### A.10.2 Progress screen

Three real stages, unlike v1's cosmetic progress:
1. **Preparing**: `n / N` compressed (local, exact).
2. **Grouping**: instant. Shows "Found 19 sets".
3. **Uploading and scoring**: two bars from real data. Uploaded groups out of total (client), and scored groups out of total (from `GET /jobs/{id}`).

As soon as the first group is scored, the user can open the results list while
the rest continues.

#### A.10.3 Results: set list

> **DECIDED (2026-11-26): show each set's top 3 for the user to choose from,
> not one winner.** On Wat Arun (oracle grouping, spread off, combined weights)
> the owner's pick is the model's #1 in 46% of sets but in its top 3 in 81%.
> The user's choice becomes the set's pick, as an override does today
> (§A.10.4). The rows below still describe a single winner until Phase B
> rewrites them.

- Header: "180 photos · 19 sets · 4 starred". **Shortlist** button. A warning chip if capture times were missing.
- One row per set, in shooting order:
  - Winner thumbnail (from the IndexedDB blob), set number, time range ("17:02–17:04"), photo count.
  - Winner's `final_score` and **AI note in quotes** (transparency: reasoning visible without tapping).
  - Small reason chip for the boundary before it ("new set: 2 min gap" / "scene changed"), so a wrong split can be spotted and understood.
  - ★ star toggle.
  - An "Your pick" badge if overridden. A "Re-scoring…" or "Couldn't score: Retry" state where relevant.
- Bulk action: "Star all winners" (Q8).

#### A.10.4 Results: set detail (tap a set)

- All photos in the set, in rank order. Each expands to the full breakdown using the existing `RankCard` / `AxisBar` / `buildBreakdown()`. The face axes are already supported.
- **"Make this the pick"** on any photo stores `overrides[group_id] = photo_id` (client only). The AI's #1 stays visible as "AI pick" for comparison. Overrides are never sent to the server.
- **Merge with previous set** (button at the top of the set):
  - The two sets were scored in different Gemini calls, so their scores aren't directly comparable (LEARNINGS: relative scoring within a batch).
  - Show a provisional combined ranking right away, labelled "Approximate: re-scoring together…", and send a one-group re-score job (§A.9.7). Replace the provisional ranking when the job finishes.
  - Offline: keep the provisional ranking, labelled, with "Re-score when online".
- **Split here** (on a photo: "start a new set from this photo", in shooting order):
  - Both halves are subsets of one Gemini call, so the scores stay comparable. Re-rank each half **on the device** (renumber `final_rank`, keep `final_score`; tiebreak by original `relative_rank`) with **no network call**.
  - Overrides or stars on a split or merged group carry to whichever new group contains the overridden photo (Q13).
- Edits are appended to `session.edits` and persisted, so they survive a tab kill.

#### A.10.5 Shortlist

- A grid of starred sets' picks (the override if present, else the AI winner) with filenames.
- Export options (Q8):
  - **Copy filenames** (`DSC01007, DSC01061, …`) to find the full-resolution originals in the camera roll or Lightroom. Always available.
  - **Share** the picks through the Web Share API. Originals are used while the `File` handles are still in memory. After a resume, only the compressed 1.5 MP copies are available, and the UI says so.

#### A.10.6 Cloudflare Access expiry

- **Detection:** every `/jobs` call uses `fetch(..., { redirect: "manual" })`. An expired session shows up as one of:
  - `response.type === "opaqueredirect"`, because Access 302s to the login host. With the default `redirect: "follow"`, this surfaces as a CORS **network error** that is indistinguishable from being offline.
  - a 401 or 403
  - a 200 with a `text/html` content type on an endpoint that should return JSON

  All three map to a new `RankError` kind: `"auth"`.
- **UX:** a non-destructive banner or screen: "Your sign-in has expired. Sign in again to keep going. Your photos and progress are saved on this phone." The **Sign in again** button does `window.location.assign("/")`. This is a top-level navigation, so Access shows its OTP page and returns to the app. On load, the app finds the IndexedDB session and resumes polling. If the job expired meanwhile, it re-uploads the groups that have no result yet.
- **Pre-flight:** before starting a full-shoot upload, call `GET /health` with the same detection, so an already-expired session is caught before the user waits through compression and upload.
- v1 `POST /rank` gets the same detection (it's a shared helper). This is a small, contained improvement to v1 error handling. The v1 flow is otherwise unchanged.
- Phase C candidate: warn when the session is close to expiry (Q14).

#### A.10.7 Service worker

- Already bypasses every non-GET request and the `job-joseph.com` host, so `/jobs/*` is never cached. Add an explicit `/jobs` guard and a comment anyway, as belt and braces.
- The SW never touches IndexedDB.
- **Found in passing:** because the PWA itself is served from `photorank.job-joseph.com`, the host check `url.hostname.endsWith("job-joseph.com")` matches **every** same-origin request. That includes navigations, which would mean the offline-shell branches never run in production. Worth verifying, since resume-after-kill benefits from the shell opening offline (Q15). Not changed by this doc.

### A.11 Old §11: Phase B and Phase C

*Superseded 2026-11-29: Phase B and Phase C are merged into one Phase B, built in steps B0–B6 (§11.2). Phase A's record stays in §11.1.*

#### Old Phase B: Async jobs API and the full shoot PWA flow (read-only sets)

**Goal:** the full flow on a real phone for 180 photos, with no boundary editing yet.

In scope:
- `api/jobs.py` (router mounted in `api/main.py`): §A.9.1–9.6, in-memory job store, worker pool, per-group deletion, TTL reaper, startup sweep.
- Frontend: mode toggle, EXIF reader, sequential compression plus fingerprints, `lib/group.js` (passing the golden fixture), IndexedDB session store, chunked upload with retry and idempotency, polling, incremental results.
- Results: set list, set detail with breakdowns, **override pick**, **stars**, shortlist with copy-filenames export.
- Access expiry detection and the sign-in-again flow (§A.10.6). Resume after a tab kill.
- SPECS, CLAUDE.md, and ROADMAP updated (new mode, API, IndexedDB privacy exception).

Out of scope: merge, split, re-score.

**Gate:**
- 180-photo Wat Arun run end to end on the target phone with no browser crash.
- Total wall-clock time within the Q3 target.
- Filesystem check on the Pi: group directories gone after scoring, nothing left after `DELETE` or TTL.
- Killing the tab during upload and during scoring both resume correctly.
- An expired Access session shows the sign-in message (not "offline"), and the flow resumes after sign-in.
- The service worker is confirmed not to cache `/jobs`.

*Shippable as:* full shoot mode with auto-grouping. Wrong boundaries can't be fixed yet, but override and star already give a usable shortlist.

#### Old Phase C: Boundary correction and refinement

In scope:
- Merge-with-previous (provisional ranking plus re-score job), split-here (on-device re-rank), edit persistence, and carrying overrides and stars over.
- Retry for failed groups from IndexedDB.
- Based on Phase A/B evaluation: eye-region sharpness, adaptive time term, face-based blur gate, session-expiry warning.
- Share-originals export.

**Gate:** a non-technical user fixes a deliberately wrong boundary (one merge, one split) without help. Re-scored merges replace provisional rankings. No regressions in Phase B gate items.
