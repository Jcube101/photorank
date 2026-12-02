# PhotoRank — AI Agent Context

This file is for AI coding agents (Claude Code, Claude, etc.) picking up this
project. It captures everything needed to resume work without re-explanation.
Update it whenever a decision changes or a discovery is made.

For humans: see README.md. For precise technical contracts: see SPECS.md.

---

## Problem and Users

People take 100–200 phone photos in a day and never cull them because it takes
too long. PhotoRank does the culling automatically and explains each pick.

**Two archetypes — design for both:**

- **Archetype 1 (burst, v1):** Has 5–20 near-identical burst shots of one
  moment. Wants the best one picked and explained in under 30 seconds. This
  is the current target. The core challenge: the shots are nearly identical,
  so Gemini alone cannot differentiate them reliably (see Learnings).

- **Archetype 2 (full day, v2):** Has 200 photos from a full day across
  multiple moments. Wants a post-ready shortlist grouped by moment, best shot
  per group surfaced automatically. Not in scope yet — do not design for it.

**Core design principle:** Verify, don't trust. Always show score breakdown
and reasoning. Transparency is the core feature, not just accuracy. A user
must be able to look at the breakdown and understand why a photo ranked where
it did. Never show only a final number.

---

## Current State

- **Phase 1 (CLI pipeline): Complete. Validated on real photos.**
- **Phase 2 (FastAPI + Pi deployment): Complete. Validated on real device.**
- **Phase 3 (React PWA): Complete. Gate passed on real device; v1 shippable.**
- **Phase 4 (Cloudflare Access auth): Complete (2026-06-24). Edge-only, no code changes.**
- Two-mode pipeline: `--mode burst` (deterministic only) and `--mode set` (default, Gemini)
- Phase 1 gate passed: both modes validated, top pick agreement >80% on real test sets
- Phase 2 gate passed: end-to-end validated on iPhone via `photorank.job-joseph.com`
- Phase 3 gate passed: end-to-end flow confirmed on a real phone; a non-technical
  user completed the full flow unaided
- `api/main.py`: `POST /rank`, `GET /health`, port **8007**, live at `photorank.job-joseph.com`
- `frontend/` is a React + Vite PWA: upload → loading → results, with client-side
  compression, dynamic per-axis breakdowns, an on-device profile switcher,
  sessionStorage result persistence, manifest + service worker (offline shell)
- Outstanding (non-blocking follow-ups, not gate items): timed 20-photo on-device
  run (<90s) and a formal Lighthouse PWA audit
- **v2 "Full shoot" Phase A (CLI + evaluation): Complete. Gate passed 2026-11-26.**
  `--mode shoot` groups an ordered shoot into sets and picks a winner per set.
  The Wat Arun answer key is committed (`eval/wat_arun/answer_key.json`):
  `input/wat_arun/` holds 187 JPGs (DSC00001–DSC00190 with 00062/66/68
  missing), labelled as 36 sets. The key was built with
  `scripts/label_shoot.py`, a labelling page that corrects the proposal (see
  eval/README.md). Gate numbers: 3 grouping corrections; oracle top-1 44% and
  top-3 79%, both just under target but within Gemini's run-to-run range and
  accepted by the owner (ROADMAP, V2-PLAN §11). Defaults set from the
  evaluation: `T_SOFT` 15 s, `H_LOW` 10, `C_LOW` 0.15 (`GROUPING_VERSION` 2);
  `SHOOT_WEIGHTS` face_sharpness 0.1, expression / subject_focus /
  composition 0.3 each; forced spread off in shoot mode. Also decided
  2026-11-26: one set per synchronous request instead of the jobs API (J9),
  and the results UI shows each set's top 3. Design: `docs/V2-PLAN.md`; review and open decisions:
  `docs/V2-REVIEW.md`. Archetype 2 is now in scope for the CLI only.
- **v2 Phase B "Full shoot" (phone + Pi): specified 2026-11-29, being built.**
  Design `docs/V2-PLAN.md` §9, API §10, steps B0–B6 with gates §11.2. A shoot
  becomes one ranked shortlist (set round, then a final round over each set's
  top 2), downloaded as a zip of originals. The Pi keeps shrunk copies for 7
  days (privacy rule 6). **B0 built** (2026-11-29): the labeller starts from an
  existing key (`--key`) and marks a top 10 across the shoot (`top10` in the
  key). Gate passed 2026-11-29: the key has the owner's Wat Arun top 10.
  **B1 done** (2026-11-29, PR #29; gate passed: live smoke 16/16, the timer swept a back-dated shoot, `/shoot/limits` on the phone): `api/shoot.py` serves
  `POST /shoot/{id}/sets/{set}`, `DELETE /shoot/{id}` and `GET /shoot/limits`;
  `api/shoot_store.py` keeps the copies in `/var/lib/photorank/shoots/` and
  sweeps them; `api/shrunk_jpeg.py` refuses any upload that isn't a 1.5 MP
  JPEG with no metadata; `deploy/` has the unit files (the API has a private `/tmp`) and the sweep timer
  (`deploy/README.md`). Found in B1: Chrome's canvas JPEG embeds an sRGB ICC
  profile, so the phone must strip its output (B2); Gemini enforces the
  per-attempt timeout as the request deadline, minimum 10 s. **B2 is split
  in three** (V2-PLAN §11.2): **B2a merged** (2026-11-30, PR #33; follow-up
  PR #34 made resume work, LEARNINGS 2026-11-30; the gate's second try found
  that Android takes back access to the picked photos when the app leaves the
  screen mid-prepare, and that its picker takes 100 a pick; the second
  follow-up, PR #35, stopped the run off screen for a re-pick; the third try
  found that a second pick can take back the first, and that access often
  survives going home, so the third follow-up, PR #36, prepares each pick
  before the next and carries on when the photos can still be read; on the
  phone it then lost access to every photo of a 100 pick about 14 s after
  the pick, twice, so a pick test page (`/picktest.html`, PR #37) compares
  Android's Photo Picker with its Files chooser before the next design;
  LEARNINGS 2026-12-02, 2026-12-03): Full shoot on the phone prepares and
  groups a shoot with nothing sent (`screens/ShootScreen.jsx`; `lib/group.js`
  and `lib/fingerprint.js` port `core/group.py`; `lib/shrunkCheck.js` runs the
  Pi's allowlist on every copy; IndexedDB via `lib/shootStore.js`). On Wat
  Arun it finds the CLI's 35 sets exactly (`scripts/phone_parity.py`, §12.5).
  Next: B2b (the set round; sends photos, needs OK), B2c (interruptions).

---

## Architecture

| Layer | Technology | Why this choice |
|---|---|---|
| Frontend | React PWA | No App Store friction. Mobile-first. |
| Backend | FastAPI on Raspberry Pi, port 8007 | Cheap, private, already owned hardware |
| Tunnel | Cloudflare Tunnel → `photorank.job-joseph.com` | Exposes Pi to internet without opening firewall ports |
| Auth | Cloudflare Access (live) | Email OTP, 24h session. Protects the whole domain incl. `/rank` at the edge — zero backend code. Configured via `dev-meta/cf_access_setup.py` |
| Technical scoring | OpenCV (Haar cascade) | Local, free, deterministic, fast on Pi — MediaPipe removed (no ARM64 wheels) |
| Semantic scoring | Gemini 3.8 Flash (thinking `low`) | Near-free, reliable JSON output, strong at semantic tasks |
| Ranking | Python weighted scoring | Simple, auditable, swappable profiles |
| Storage | None for Quick pick; Full shoot keeps shrunk copies under 7 days (`/var/lib/photorank/shoots/`) | Privacy requirement — Quick pick's photos are deleted immediately post-scoring; Full shoot's final round needs the copies (rule 6) |
| Secrets | `.env` + python-dotenv | Standard, never committed |

---

## Scoring Architecture — Two Modes

**The core problem:** Gemini cannot reliably differentiate near-identical burst
shots. Scores cluster identically regardless of prompt engineering. Vision LLMs
are not suitable as the primary differentiator for true bursts.

**The solution:** Two modes, each doing what it can actually do.

### Burst Mode (`--mode burst`)

For 2–6 near-identical photos from the same moment. Gemini is skipped entirely.

**Deterministic signals only:**
- `sharpness`: Full-image Laplacian + Tenengrad, log-normalized 1–10.
- `exposure`: Full-image histogram analysis 1–10.
- `face_sharpness`: Laplacian variance on the face bounding box crop (OpenCV
  Haar cascade). Catches per-face focus differences that full-image sharpness
  misses — one burst frame can have a sharp face and another a slightly soft one
  while full-image sharpness is identical.
- `face_exposure`: Exposure score on the face crop. Face lighting can differ
  within a burst when the subject turns slightly.
- `blur_raw` / `face_blur_raw`: Raw Laplacian values for diagnostics.

**BURST_WEIGHTS**: face_sharpness 0.50, sharpness 0.20, face_exposure 0.20, exposure 0.10

**No blur gate in burst mode: every readable photo is ranked.** A fixed
`blur_raw < 100` cut dropped selfie frames at 59, 69 and 99 that the owner
judged fine. Instead a frame is flagged `softer_than_top` ("Noticeably softer
than №1") when its `blur_raw` is below **0.2 × №1's**
(`core/rank.py:BURST_SOFTER_RATIO`, `flag_softer()`, API and CLI). The ratio
comes from data; the reasoning is next to the constant and in LEARNINGS
2026-11-27. "Left out" means only unreadable or unscorable, in both modes.

### Set Mode (`--mode set`, default)

For 7+ photos, or any varied photo set where semantic differences exist.

**Layer 1 — deterministic (score_tech.py):** sharpness, exposure, blur_raw.
**No blur gate: every readable photo goes to Gemini and is ranked** (API and
CLI, since 2026-11-27). Sharpness is already a weighted axis. A fixed
`blur_raw < 100` cut dropped good photos, because absolute Laplacian variance
doesn't transfer across lighting, scene and image size (LEARNINGS 2026-11-27).
Set mode has no "softer" flag: its photos may be different scenes. A batch is
only rejected when no image can be scored at all.

**Layer 2 — semantic (score_vision.py, Gemini 3.8 Flash):** Only what Gemini
can reliably judge across varied photos:
- `expression`: Per-subject emotional quality, weighted toward weaker subject.
- `camera_engagement`: Direct eye contact strictness (≤6 if anyone looks away).
- `composition`: Framing, rule of thirds, visual balance, background.
- `subject_focus`: Prominence and separation of the main subject.
- `notes`: One specific, actionable sentence — the most important thing.
- `relative_rank`: Gemini's holistic ordering, used as a tiebreaker.

**Gemini must never be asked about sharpness or exposure** — it produces
meaningless noise on near-identical shots for technical axes.

### Shoot Mode (`--mode shoot`, v2 Phase A, CLI only)

For one long, ordered shoot (100–300 photos). Two steps:

1. **Group** (`core/group.py`): one boundary decision per adjacent pair from
   capture-time gap (`dt`), dHash distance (`dh`) and HSV-histogram distance
   (`dc`), using the V2-PLAN §7.3 decision table, then a post-pass (merge
   groups below `MIN_GROUP`, split above `MAX_GROUP`). Every boundary records
   its reason. Thresholds live in `core/group.py:THRESHOLDS`, versioned by
   `GROUPING_VERSION`. `tests/fixtures/grouping_golden.json` is the contract
   the Phase B JS port must also reproduce; regenerate it with
   `tests/fixtures/make_grouping_golden.py` and bump the version on any change.
   An optional adaptive time term (`TIME_RULE: "adaptive"`, knobs in
   `ADAPTIVE_DEFAULTS`) is off by default and kept out of `THRESHOLDS`, so the
   fixture and version are untouched unless it is adopted.
2. **Score each group** (`core/shoot.py`): burst-mode face signals **and** one
   Gemini call for the whole group (`batch_size=len(group)`, shoot prompt
   addendum), ranked with `SHOOT_WEIGHTS` (8 axes). **No blur gate.** A group
   is atomic: scored or `failed`, never default scores; one failed group does
   not stop the others. Gemini sees the photos as `photo_1`…`photo_N` (their
   position), never filenames, and a reply naming the wrong photos is retried
   (`strict_ids`); see LEARNINGS 2026-11-26.

The set-mode Gemini prompt is unchanged and pinned by a hash test. Forced
spread is **off** in shoot mode by default (Q6, decided 2026-11-26); set mode
always uses it. `--force-spread` adds it back in shoot mode.

---

## Folder Structure

```
photorank/
├── CLAUDE.md               ← this file
├── README.md               ← public-facing project overview
├── SPECS.md                ← precise technical contracts (implement from here)
├── ROADMAP.md              ← phased plan with explicit gates
├── LEARNINGS.md            ← living log of discoveries that changed the approach
├── CONTRIBUTING.md         ← contributor guide (Phase 3+)
├── .gitignore
├── .env                    ← secrets (never committed)
├── .env.example            ← template showing required keys
├── requirements.txt        ← Phase 1 deps
├── core/                   ← scoring engine (everything wraps this)
│   ├── ingest.py           ← collect images, validate formats, compress to ~1.5 MP
│   ├── score_tech.py       ← deterministic scorer (sharpness, exposure)
│   ├── score_burst.py      ← burst mode: face-region sharpness + exposure
│   ├── score_vision.py     ← Gemini semantic scorer (set mode only)
│   ├── rank.py             ← mode-aware pipeline, profile weights, CLI entry point
│   ├── group.py            ← shoot mode: boundary detection (time + dHash + histogram)
│   ├── shoot.py            ← shoot mode: per-group scoring and ranking
│   └── profiles.py         ← single source of truth for all profiles and weights
├── scripts/
│   ├── eval_shoot.py       ← shoot-mode evaluation against an answer key
│   ├── label_shoot.py      ← builds a page for correcting proposed sets into an answer key
│   ├── smoke_shoot.py      ← Full shoot B1 smoke test against the Pi (real Gemini; stores, re-sends, deletes, sweeps)
│   ├── phone_parity.py     ← runs a shoot through the real app in headless Chromium; are its sets the CLI's? (§12.5)
│   └── labeller/           ← that page's template, CSS, UI (app.js) and logic (core.js, tested under Node)
├── eval/                   ← committed answer keys (filenames only); see eval/README.md
├── tests/                  ← pytest suite + fixtures/grouping_golden.json + e2e/ (headless-Chromium driver)
├── docs/                   ← V2-PLAN.md (design), V2-REVIEW.md (review)
├── input/                  ← drop test photos here; contents git-ignored
├── output/                 ← ranked results written here; contents git-ignored
├── api/
│   ├── main.py             ← Phase 2 — FastAPI wrapper (complete)
│   ├── shoot.py            ← Full shoot routes, /shoot/... (V2-PLAN §10)
│   ├── shoot_store.py      ← Full shoot's photo store and sweep (standard library only; the timer runs it)
│   └── shrunk_jpeg.py      ← is an upload a 1.5 MP JPEG with no metadata? (the Pi's allowlist)
├── deploy/                 ← systemd units: photorank.service, photorank-sweep.{service,timer}; README.md
└── frontend/               ← Phase 3 — React + Vite mobile PWA (built)
    ├── index.html          ← entry: viewport, fonts, manifest, theme-color
    ├── picktest.html       ← second entry: the pick test page (from Full shoot's Debug; remove once the pick design is settled)
    ├── vite.config.js      ← builds both pages
    ├── package.json
    ├── public/
    │   ├── manifest.webmanifest  ← name, icons, theme_color #f6f4ef
    │   ├── sw.js                 ← offline app shell; never caches /rank
    │   └── icons/                ← icon-192.png, icon-512.png (any+maskable)
    ├── scripts/
    │   └── gen-icons.mjs         ← regenerates the PWA icons (no deps)
    ├── src/
    │   ├── main.jsx              ← mount + service-worker registration
    │   ├── App.jsx               ← state machine: upload → loading → results
    │   ├── styles.css            ← all design tokens + component CSS
    │   ├── config.js             ← API_BASE, PROFILES, axis labels, limits
    │   ├── api.js                ← rankPhotos() — multipart POST + error mapping
    │   ├── compress.js           ← client-side downscale ~1.5 MP, HEIC→JPEG
    │   ├── usePwaInstall.js       ← Add-to-Home-Screen prompt (after 1st success)
    │   ├── lib/breakdown.js      ← normalizes API score_breakdown → bar rows (hides 0-weight axes)
    │   ├── lib/notes.js          ← the note on a photo without a Gemini note (compares it with №1)
    │   ├── lib/stripJpeg.js      ← cuts every metadata segment out of a JPEG (when compression fails)
    │   ├── lib/unprepared.js     ← wording for photos that couldn't be prepared for upload
    │   ├── lib/leftOut.js        ← every picked photo not ranked, with why (notice + Left out list)
    │   ├── lib/freshness.js      ← is a newer build deployed? (reload an open PWA safely)
    │   ├── lib/rerank.js         ← client-side profile re-rank (mirrors rank_photos)
    │   ├── lib/uploadNames.js    ← unique upload names (the server echoes them as photo_id)
    │   ├── lib/captureTime.js    ← EXIF DateTimeOriginal + Orientation (+ Full shoot: sub-seconds, frame size)
    │   ├── lib/group.js          ← Full shoot: core/group.py ported (golden fixture, tests/test_group_js.py)
    │   ├── lib/fingerprint.js    ← Full shoot: dHash + HSV histogram, OpenCV INTER_AREA in float32 (exact on the same pixels)
    │   ├── lib/shrunkCheck.js    ← Full shoot: the Pi's JPEG allowlist (api/shrunk_jpeg.py) on the phone
    │   ├── lib/shootPrepare.js   ← Full shoot: one photo: tags, 200 MP guard, fixed 1.5 MP, strip, check, fingerprint, thumbnail
    │   ├── lib/shootStore.js     ← Full shoot: IndexedDB "photorank-shoot" (shoot, photos, originals, meta)
    │   ├── lib/lastSeen.js       ← Full shoot: one word in localStorage, was a run on screen when it stopped? (Debug "Stops")
    │   ├── lib/shoot.js          ← Full shoot: the shoot record as plain data (picks, resume, versions, sets)
    │   ├── picktest/             ← the pick test: main.js (Photo Picker vs Files; prepare, wait or copy to OPFS), report.js (its text)
    │   ├── screens/              ← UploadScreen, LoadingScreen, ResultsScreen, ShootScreen (Full shoot)
    │   └── components/           ← HeroCard, RankCard, LeftOutCard, Photo, PhotoViewer, AxisBar, MessageScreen, ModeSwitch, ShootDetails, ShootDebug
    └── _design/                  ← archived Claude Design reference (NOT production)
```

---

## Phase 1 CLI — How to Run

> **Invocation:** run from the repo root with the project venv and `PYTHONPATH=.`
> set — bare `python core/rank.py` fails because `core/rank.py` does
> `from core.profiles import ...`, which needs the repo root on `sys.path`.
> Correct form:
>
> ```bash
> PYTHONPATH=. ./venv/bin/python core/rank.py --profile <profile>
> ```

```bash
# Burst mode — deterministic only, no Gemini (2–6 near-identical shots)
PYTHONPATH=. ./venv/bin/python core/rank.py --mode burst

# Burst mode with explicit input path
PYTHONPATH=. ./venv/bin/python core/rank.py --mode burst --input /path/to/burst_set

# Set mode — full pipeline with Gemini (default)
PYTHONPATH=. ./venv/bin/python core/rank.py --profile family

# Explicit input path
PYTHONPATH=. ./venv/bin/python core/rank.py --input /path/to/photos --profile family

# Custom weights (all six axes required)
PYTHONPATH=. ./venv/bin/python core/rank.py --profile custom \
  --weights '{"sharpness":0.2,"exposure":0.1,"expression":0.25,"composition":0.2,"subject_focus":0.2,"camera_engagement":0.05}'

# Save output to output/
PYTHONPATH=. ./venv/bin/python core/rank.py --profile family --output output/results.json

# Deterministic scorer standalone (no Gemini call)
PYTHONPATH=. ./venv/bin/python core/score_tech.py input/ --threshold 100

# Shoot mode — group an ordered shoot into sets, one winner per set
PYTHONPATH=. ./venv/bin/python core/rank.py --mode shoot --input /path/to/shoot \
  --output output/shoot.json

# Build the answer key by correcting the proposed sets in a browser (no Gemini).
# Writes output/labeller/ (git-ignored); serve it on localhost only.
PYTHONPATH=. ./venv/bin/python scripts/label_shoot.py --input input/wat_arun --out output/labeller/
python3 -m http.server 8765 --bind 127.0.0.1 --directory output/labeller

# Start from an existing key instead (its sets, picks and top 10), e.g. to mark
# the top 10 you would post from the whole shoot (Top 10 mode on the page).
PYTHONPATH=. ./venv/bin/python scripts/label_shoot.py --input input/wat_arun \
  --key eval/wat_arun/answer_key.json --out output/labeller/

# Evaluate shoot mode against an answer key (format: eval/README.md).
# --stage grouping makes no Gemini calls; scores are cached in output/.
PYTHONPATH=. ./venv/bin/python scripts/eval_shoot.py \
  --input input/wat_arun --key eval/wat_arun/answer_key.json --stage all

# Compare weights on cached scores only (never calls Gemini)
PYTHONPATH=. ./venv/bin/python scripts/eval_shoot.py \
  --input input/wat_arun --key eval/wat_arun/answer_key.json \
  --stage oracle --spread off --cached-only

# Tests and lint (dev tools: pip install -r requirements-dev.txt). The browser
# test (tests/test_results_photos_e2e.py) also needs `cd frontend && npm install`
# and Chromium (`npx playwright install chromium`); it skips without them.
PYTHONPATH=. ./venv/bin/pytest -q
./venv/bin/ruff check core/group.py core/shoot.py api/shoot.py api/shoot_store.py api/shrunk_jpeg.py scripts tests

# Full shoot's store on the Pi: counts only (shoots, photos, bytes, ages, last sweep)
PYTHONPATH=. ./venv/bin/python -m api.shoot_store status

# Full shoot on the phone vs the CLI (V2-PLAN §12.5): runs a shoot through the
# real app in headless Chromium; same sets? Prints the boundary fingerprint.
PYTHONPATH=. ./venv/bin/python scripts/phone_parity.py --input input/wat_arun

# Full shoot smoke test (B1 gate): Wat Arun's first 3 sets against the live API
# and store, then waits for the hourly sweep timer. Makes 5 Gemini calls.
PYTHONPATH=. ./venv/bin/python scripts/smoke_shoot.py \
  --input input/wat_arun --key eval/wat_arun/answer_key.json --sweep timer
```

---

## Scoring Profiles

Six axes. All weights must sum to 1.0. Raise `ValueError` on load if violated.
(`eye_openness` removed — MediaPipe unavailable on ARM64; `camera_engagement`
added as a Gemini-scored axis, weighted 0.00 in profiles that don't use it.)

| Profile | sharpness | exposure | expression | camera_engagement | composition | subject_focus |
|---|---|---|---|---|---|---|
| family  | 0.19 | 0.06 | 0.25 | 0.20 | 0.10 | 0.20 |
| portrait| 0.27 | 0.16 | 0.27 | 0.00 | 0.10 | 0.20 |
| event   | 0.17 | 0.16 | 0.17 | 0.00 | 0.28 | 0.22 |
| travel  | 0.20 | 0.15 | 0.05 | 0.00 | 0.35 | 0.25 |
| custom  | user-supplied — all six axes required | | | | | |

`camera_engagement` is scored by Gemini on every run. It carries weight only
in `family` (0.20); other profiles include it at 0.00 so it appears in output
but does not affect the score. Strict rule: any subject not looking at the
camera caps the score at 6; all subjects at camera starts at 8.

`travel` is for landscape and travel portrait shots where the background is
intentionally part of the composition. Composition is weighted highest (0.35).
Expression is minimal (0.05) — subject looking away or at scenery is acceptable.
The Gemini prompt includes a travel-specific hint instructing it not to penalise
prominent backgrounds and to reward subject-background harmony.

---

## Output Schema (per photo, set mode, family profile)

```json
{
  "photo_id":             "IMG_4821.jpg",
  "sharpness":            7.43,
  "exposure":             6.18,
  "subject_1_expression": 8,
  "subject_2_expression": 6,
  "expression":           6.7,
  "camera_engagement":    9,
  "composition":          6,
  "subject_focus":        9,
  "relative_rank":        1,
  "notes":                "warm light on subject 1 but subject 2's eyes are slightly closed",
  "final_score":          7.841,
  "final_rank":           1,
  "score_breakdown": {
    "sharpness":          {"raw": 7.43, "weight": 0.19, "effective_weight": 0.19, "contribution": 1.412, "source": "deterministic"},
    "exposure":           {"raw": 6.18, "weight": 0.06, "effective_weight": 0.06, "contribution": 0.371, "source": "deterministic"},
    "expression":         {"raw": 6.7,  "weight": 0.25, "effective_weight": 0.25, "contribution": 1.675, "source": "gemini"},
    "camera_engagement":  {"raw": 9,    "weight": 0.20, "effective_weight": 0.20, "contribution": 1.800, "source": "gemini"},
    "composition":        {"raw": 6,    "weight": 0.10, "effective_weight": 0.10, "contribution": 0.600, "source": "gemini"},
    "subject_focus":      {"raw": 9,    "weight": 0.20, "effective_weight": 0.20, "contribution": 1.800, "source": "gemini"}
  }
}
```

`expression` is computed from per-subject scores: `lower * 0.65 + upper * 0.35`.
See SPECS.md Section 5 for the complete contract and top-level output wrapper format.

---

## Gemini Integration

- **Model:** `gemini-3.8-flash` (override via `GEMINI_MODEL` in `.env`)
- **SDK:** `google-genai` (`from google import genai`). The old
  `google-generativeai` SDK was dropped: it has no thinking config.
- **Thinking:** pinned via `GEMINI_THINKING_LEVEL` (default `low`; one of
  `minimal`/`low`/`medium`/`high`). Gemini 3 thinks by default, which adds
  latency. An invalid value raises on import. Set it empty to omit the
  thinking config, which a 2.x model needs if you roll `GEMINI_MODEL` back.
- **Auth:** `GEMINI_API_KEY` in `.env`
- **Batch size:** Up to 8 images per request
- **What to ask for:** `subject_1_expression`, `subject_2_expression`, `camera_engagement`, `composition`, `subject_focus`, `relative_rank`, `notes` (Python computes `expression` from per-subject values)
- **What NOT to ask:** sharpness, exposure, any technical quality assessment
- **On JSON parse failure:** strip markdown fences, retry once after 1s
- **Photo labels:** Gemini sees each photo as `photo_1` … `photo_k`, its position
  in the batch, never its filename (in every mode). A reply that doesn't name
  each photo exactly once is retried like a parse failure, then raises.
  `score_photos()` returns one row per photo in input order, or raises: it never
  drops a photo. See LEARNINGS 2026-11-26.
- **On any failure after retries:** raise — do not assign default scores
- **Concurrency:** Gemini batches run **concurrently** via a `ThreadPoolExecutor`
  in `score_vision.py` (batches are independent and network-bound, so total
  Gemini time is the slowest single batch, not the sum). Results are reassembled
  in batch order so output is **deterministic**; a single batch skips the pool.
  Concurrency is capped by `MAX_CONCURRENCY` (default 4; see SPECS §4). This cut
  a 20-photo run from ~125s to ~40s of Gemini time.

The `notes` field must be one specific, actionable sentence. The Gemini prompt
enforces this with examples of good vs bad notes.

---

## Phase 3 Frontend — React PWA

Mobile-first PWA (390px base) in `frontend/`. Built from the approved Claude
Design prototype, now archived in `frontend/_design/` (`PhotoRank.HTML`,
`App.jsx`, `ios-frame.jsx`, `image-slot.js`) — reference only, never imported.

**Stack:** React 18 + Vite, plain CSS (no UI framework). Fonts: Instrument
Serif (editorial headlines), Geist (body), Geist Mono (labels). All design
tokens live in `src/styles.css` `:root` (warm off-white `--bg #f6f4ef`,
near-black `--ink`, olive `--accent`).

**Three screens** (state machine in `src/App.jsx`):
1. **Upload** — tagline, dashed drop zone (tap or drag), 2–20 file validation
   (inline error), profile selector (family/portrait/travel/event).
2. **Loading** — "Reading N photos for the moment that lands", animated stage
   progress (Decoding → Detecting subjects → Scoring axes → Ranking; the
   Gemini "Scoring axes" step is hidden when ≤6 files, a cosmetic burst guess),
   per-photo thumbnails that check off as they compress. Subtitle is
   "Scoring via PhotoRank AI" — **not** "on-device".
3. **Results** — hero №1 card (real photo, final score, profile, AI note in
   quotes; expands to its own breakdown) + runners-up cards that expand to the
   full score breakdown. Set-mode results show a **profile switcher** that
   re-ranks the same photos under any profile on-device.

**Key contracts:**
- **Breakdown is rendered dynamically from the API's `score_breakdown`** — never
  hardcoded. Works for both modes (set-mode axes; 4 burst-mode face/full axes).
  **Axes with `effective_weight === 0` are hidden** (e.g. `camera_engagement`
  outside `family`) — a 0% row confuses; the filter is dynamic so axes appear/
  disappear as the profile switcher changes weights. See `src/lib/breakdown.js`.
- **Bar width = contribution** (weight × raw), with the explicit math on each
  row and a dashed cap at the axis max. Gemini axes use the accent colour.
- **On-device profile switcher** (`src/lib/rerank.js`, results screen, set mode
  only): re-ranks the existing result under any profile by pure client-side
  re-weight — no re-upload, no Gemini call. Mirrors `core/rank.py:rank_photos`
  exactly (weighted sum, round-to-3, `(final_score desc, relative_rank)` tie-
  break). `family`/`portrait`/`event` are identical to a real run; `travel`
  is directional only (its Gemini hint isn't reflected in pre-scored raws).
  No note is shown for any profile (removed 2026-11-27: it shifted the layout
  on every switch); only the "Reset to <run profile>" link appears, and it does
  not change the row height. `PROFILE_WEIGHTS` in `src/config.js` mirrors
  `core/profiles.py` — keep them in sync. Hidden for burst-mode results.
- **Mode is omitted from the request** so the server auto-detects. Compression
  strips EXIF, so before compressing, `src/lib/captureTime.js` reads each
  original's `DateTimeOriginal` (first 128 KB, JPEG only, that one tag, never
  GPS) and the times go up as the `capture_times` field, keyed by upload name.
  Without it, burst mode could never trigger from the app (LEARNINGS 2026-11-27).
- **Client-side compression** (`src/compress.js`) downscales to ~1.5 MP and
  re-encodes JPEG; this both shrinks the upload and yields a browser-renderable
  preview (HEIC otherwise won't display). Each file is uploaded under its exact
  original name (made unique by `src/lib/uploadNames.js`) and the server returns
  that name unchanged as `photo_id` (`api/main.py:_photo_ids`, SPECS §6.1), which
  maps each result back to its preview. Never rewrite the name on either side:
  the server once lower-cased extensions and added `.jpg`, and every Android
  result showed the placeholder (LEARNINGS 2026-11-27). If `createImageBitmap`
  rejects a photo (it has on Android Chrome, for camera JPEGs), it decodes
  through an `<img>` instead. If re-encoding still fails, a JPEG is uploaded
  with its metadata stripped (`src/lib/stripJpeg.js`, no decoding). That drops
  the orientation tag, so for these photos only the app sends the orientation
  (`orientations`) and ingest turns them upright before scoring
  (`core/ingest.py:apply_orientation`); the preview is the original, which the
  phone shows upright. Never send it for a compressed photo: the browser
  already decoded that one upright. Anything else is not uploaded: the results
  screen names it ("Couldn't prepare … for upload"), or the error screen does
  if fewer than 2 photos are left. The cards (`components/Photo.jsx`) show the
  gradient placeholder when an image won't load.
- **"Couldn't prepare" always says why, on the phone.** `compressImage` records
  every stage that fails (`failures`: decode via `createImageBitmap`, via
  `<img>`, canvas re-encode, reading the bytes, the stripper's reason). A
  collapsible **Details** line (`components/PrepDetails.jsx`) under the notice
  and on the error screen shows each, in the browser's own words, with the
  file's type and size and the browser version. It is in memory only and never
  sent, logged or stored. Ask the owner for it whenever a photo fails to
  prepare: USB debugging may be impossible (LEARNINGS 2026-11-28). When every
  photo that failed did so with a `NotReadableError` (Android took back the
  app's access; LEARNINGS 2026-11-29), the error screen says "Android lost
  access to these photos — pick them again." and its button opens the photo
  picker instead of trying again (`lib/unprepared.js:lostAccess`). Details
  lists each photo once (`prepDetailList`).
- **Every picked photo is on screen.** The API returns each upload exactly
  once, in `ranked` or in `left_out` with a reason (`unreadable` or
  `unscorable`; `api/main.py:_left_out`, SPECS §6.1). The results
  screen names every photo not ranked (that, photos the phone couldn't prepare,
  and any uploaded name in neither list) in a notice and under **Left out**
  (`src/lib/leftOut.js`), and the header counts ranked + left out. Never drop a
  photo silently: a burst once showed 2 of 5 cards because the blur gate had
  dropped 3 frames and only a count came back (LEARNINGS 2026-11-27). Burst
  results say "Burst", never a profile, and show one line where the profile
  switcher would be: "Burst: near-identical shots ranked on sharpness and
  exposure only."
- **Full-screen viewer** (`components/PhotoViewer.jsx`): tap №1's photo or any
  thumbnail. Pinch to zoom, swipe through every photo (rank order, left-out
  last), swipe down or × to close; Escape and the arrow keys on a laptop. It
  shows the **original** file the app still holds (full resolution, for judging
  focus) via an object URL made per slide and revoked after, falling back to
  the compressed preview. The originals live only in memory (`App.jsx`
  `originals`), never in sessionStorage, and never leave the phone. A restored
  result has neither, so nothing opens.
- **Notes without Gemini** (every burst-mode photo): `src/lib/notes.js`
  compares each photo with the rest of the result, at the breakdown's one
  decimal. Only №1 is called the best at anything "in this set"; every other
  photo is described against №1 ("Softer face than №1."). Never build a note
  from one photo's own scores: the old one named each photo's largest
  contribution, so every card said "Strongest on face sharpness" (LEARNINGS
  2026-11-27).
- **Errors are mapped to friendly copy** in `src/api.js` (422/500/502 →
  user-facing messages); raw server detail is never shown.
- **Privacy on the client:** previews are object URLs, revoked on reset. No
  history, no accounts, no durable persistence.
- **Session continuity:** the last result JSON is saved to **`sessionStorage`**
  (`photorank_last_result`) on success, restored on load, cleared on "New batch".
  `sessionStorage` (not `localStorage`) clears when the tab closes, so it bridges
  an Android process kill within a live session without becoming durable history.
  Only scores/notes/photo_ids are stored, never pixels. `score_breakdown` (incl.
  raw axis scores) is preserved so the profile switcher still works after a
  restore; `blob:` previews can't survive the kill, so a restored screen falls
  back to gradient placeholders and disables "Save winner".
- **PWA:** `public/manifest.webmanifest` + `public/sw.js` (offline app shell;
  **never caches `/rank`**, and never handles an API path, `/rank`, `/health`
  or `/shoot/…`, even opened as a page; only a real HTML page is saved as the
  offline shell, `tests/test_service_worker_e2e.py`). The manifest link must keep
  `crossorigin="use-credentials"`: Cloudflare Access guards every path, and a
  manifest fetched without cookies gets the Access login page, so Chrome says
  "This app cannot be installed" (`tests/test_pwa_install.py`; LEARNINGS
  2026-11-28). Never fix it by exempting paths from Access. Add-to-Home-Screen prompt fires after the first
  successful ranking (`src/usePwaInstall.js`). The API sends the shell
  (everything outside `assets/`) with `Cache-Control: no-cache`, so a deploy
  reaches an installed PWA on its next launch (`api/main.py:_SpaStaticFiles`).
  A "launch" is not enough on Android, which keeps the PWA alive in memory, so
  reopening it doesn't reload it: the app also checks for a newer build when it
  comes to the front and when it returns to the upload screen, and reloads where
  nothing is lost (`src/lib/freshness.js`, SPECS §9.6).
- **Full shoot on the phone (B2a; V2-PLAN §9, §11.2).** The upload screen
  switches Quick pick | Full shoot (remembered in `localStorage`). Full shoot
  picks 2–300 JPEGs, **each pick prepared before the picker opens again**
  (preparing starts on the pick; the sets screen offers "Add more photos";
  photos still to prepare are never held across a pick, since a second pick
  can make Android take back the first; de-duplicated by name and size, never
  the date: Android's picker changes it; Android's picker takes 100 a pick,
  and the screens say so), prepares each on the phone (`lib/shootPrepare.js`: a fixed 1.5 MP canvas
  copy, stripped, checked with the Pi's own allowlist, fingerprinted), stores
  it in IndexedDB with the shoot record in one transaction, then groups the
  shoot (`lib/group.js`). **Nothing is sent in B2a.** Every photo decodes
  straight to 1.5 MP, and the wake lock is taken again after any drop.
  **Off screen mid-prepare, it waits, then checks** (the owner, 2026-12-03):
  back on screen, or after a `NotReadableError`, it reads one byte of each
  photo still to prepare (`readableFiles`), drops those it can't read and
  carries on with the rest by itself; only at the end does the re-pick screen
  ask for the dropped ones. A `NotReadableError` is never "couldn't prepare".
  A killed run says how many are prepared, matches a re-pick by name and
  size, says what it matched, offers to add any photos not in the shoot, and
  waits for "Continue preparing" (no picker while photos are ready), which
  prepares only the rest. Debug records each pick, each stop (on screen or
  in the background, `lib/lastSeen.js`), each access check (how many of each
  pick could still be read) and each re-pick. B5 must expect the originals' handles to be gone
  by the final round and ask for a re-pick (V2-PLAN §9.5). The boundary fingerprint hashes set sizes and capture
  times, never names (Android renames photos). A shoot saved by another format or grouping
  version is never read, only deleted ("saved by an older version · Start
  new"). The phone keeps a shoot 7 days (cleared at launch and on the upload
  screen) and New shoot deletes it. Never reload while preparing, with
  photos picked, or with photos picked again (`onBusyChange`). A collapsible **Debug** section stays until
  B6: the gates read the boundary fingerprint, the allowlist result and the
  timings there. Debug also links to the **pick test** (`picktest.html`,
  `src/picktest/`; V2-PLAN §11.2, B2a's fourth try): it picks with Android's
  Photo Picker (the app's own `accept`) or the Files chooser (one non-image
  type added), then prepares with the app's own code, or waits 60 s first,
  or copies the originals into OPFS and deletes them; it reports when reads
  fail, a re-pick's new dates, and names only as a pattern and the first
  three. Nothing is sent (its CSP has `connect-src 'none'`), and copies a
  cut-off test left are deleted when it opens. Remove it once the pick
  design is settled.
- **Deploy (the Pi):** this checkout is the live service and `frontend/dist` is
  served straight from disk, so rebuilding `dist` deploys the frontend at once.
  Build into another `--outDir` to test a branch; rebuild `dist` only from `main`.
  Work on a branch in a separate `git worktree` so this checkout stays on `main`.
  See "Merging and Deploying" below.

**Run:** `cd frontend && npm install && npm run dev` (or `npm run build`).
Override the API with `VITE_API_BASE` (default `https://photorank.job-joseph.com`).

---

## Data Privacy — Non-Negotiable Rules

These cannot be relaxed for any reason:

1. **Photos never persist**, except Full shoot's shrunk copies on the Pi
   (rule 6). Delete from disk immediately after scoring, before the response
   is returned. Use try/finally to guarantee this.
2. **No logging of image content.** No filenames, sizes, EXIF, or pixel data
   in any log.
3. **No caching.** Nothing persists between requests, except Full shoot's
   shrunk copies (rule 6).
4. **Strip EXIF before external calls.** Phone photos contain GPS coordinates.
   (Phase 2 responsibility — not yet implemented.)
5. **Training consent is explicit.** If v2 ever collects data for training, it
   must be behind an explicit opt-in. Never assumed from usage.
6. **Quick pick: only two EXIF values ever leave the phone, each in its own field.**
   - `capture_times`: each photo's `DateTimeOriginal`, for burst detection.
   - `orientations`: the EXIF Orientation (a number 2–8), **only** for a photo
     uploaded with its metadata stripped, so the server can turn it upright
     before scoring. It says which way up the camera was held: not personal
     data, and needed for correct face detection (Haar finds upright faces
     only). Approved by the owner 2026-11-27.
   Both are read from the original first (`src/lib/captureTime.js` reads those
   two tags and no other, never GPS). **No upload carries any metadata, and an
   original is never uploaded as-is.** Each photo goes up as a canvas
   re-encode (which has none) or, if that fails, as the original JPEG with
   every metadata segment cut out of its bytes (EXIF, XMP, ICC, IPTC,
   comments, and anything after the image; `src/lib/stripJpeg.js`, an
   allowlist). A photo that can be neither (e.g. a HEIC the browser can't
   decode) is not uploaded; the app names it. The server never logs, returns
   or stores capture times or orientations. Adding any other EXIF value needs
   the owner's approval.

   **Full shoot** (`docs/V2-PLAN.md` §9.4, §9.5 and §9.8; approved by the
   owner 2026-11-29):
   - **No EXIF value leaves the phone.** Each photo goes up as a canvas
     re-encode at a fixed 1.5 MP, never an original and never a stripped
     original, with only its upload name and, for the final round, which set
     it is in. The Pi rejects any upload that isn't one (pixel and byte
     limits, and an allowlist of JPEG segments that leaves no room for
     metadata).
   - **The Pi keeps those shrunk copies, and nothing else, for under 7
     days** from the shoot's first upload: an hourly systemd timer deletes
     them at 6 days 22 hours (`deploy/README.md`).
     "New shoot" deletes them at once (`DELETE /shoot/{id}`). They live in
     `/var/lib/photorank/shoots/` (directory 0700, files 0600), named by a
     hash, never by filename. No scores, notes, filenames or metadata are
     stored with them, and no endpoint returns them. Originals never leave
     the phone.
   - **On the phone,** the shoot (shrunk copies, shortlisted originals,
     results) is kept in IndexedDB for at most 7 days, so it can be reopened
     within the week without uploading again, and is deleted at once on
     "New shoot".
   - Keeping anything longer, or anything else, needs the owner's approval.

---

## Development Rules

1. **No phase skipping.** Phase 1 is complete. Phase 2 is the current focus.
   Phase 3 (PWA) does not start until Phase 2 is confirmed on real device.
2. **Transparency always.** Every score must include the full breakdown. Never
   surface only a final number.
3. **No silent failures.** If Gemini fails, surface it loudly. No default scores.
4. **Weights must sum to 1.0.** Validate on load. Raise clearly if violated.
5. **Test with real photos.** Synthetic data does not validate scoring quality.
6. **Update LEARNINGS.md** when real-photo testing reveals something unexpected.
7. **Update this file** when architectural decisions change.

---

## Merging and Deploying

Claude Code may merge its own PRs to `main` and deploy them to the Pi when all
tests and lint pass. There is no CI, so run them on the branch first:
`PYTHONPATH=. ./venv/bin/pytest -q` and the `ruff check` line in "How to Run".

**Stop and ask the owner before merging anything that:**
- changes how photos or personal data are stored, logged or deleted;
- touches `.env` or any secret;
- can't be undone.

**Deploy.** The checkout at `~/projects/photorank` is the live service
(`photorank.service`, port 8007), so it must stay on `main`.
1. Tag the `main` that is live now, so a rollback is one command:
   `git tag pre-pr-<number> && git push origin pre-pr-<number>`
2. Merge the PR, then `git pull --ff-only`.
3. `cd frontend && npm ci && npm run build` (this rebuilds `frontend/dist`, which is live at once).
4. If `deploy/` changed, install the units first (`deploy/README.md`).
5. `sudo systemctl restart photorank.service`
6. Check `curl -s http://127.0.0.1:8007/health` reports `"status":"ok"`, then
   smoke-test what changed against `127.0.0.1:8007`.

Claude has no passwordless sudo for PhotoRank on this Pi (checked
2026-11-29), so the owner runs the `sudo` steps.

**Rollback (one command):**
```bash
cd ~/projects/photorank && git checkout pre-pr-<number> && (cd frontend && npm ci && npm run build) && sudo systemctl restart photorank.service
```
`git checkout main` with the same build and restart rolls forward again.
Rolling back past B1 also needs the sweep timer disabled and the store emptied
(`deploy/README.md`, "Roll back past B1").

**Always end by telling the owner exactly what to check on their phone.**

---

## Key Files to Know

- `core/ingest.py:ingest()` — collect + validate + compress, returns (photos, temp_dir)
- `core/ingest.py:cleanup()` — always call this after scoring; deletes temp files
- `core/score_tech.py:compute_technical_scores()` — single-image deterministic scoring; accepts `photo_id` override
- `core/score_tech.py:compute_technical_scores_batch()` — batch version
- `core/score_burst.py:compute_burst_scores()` — face-region burst scoring; accepts `photo_id` override
- `core/score_burst.py:compute_burst_scores_batch()` — batch version
- `core/score_vision.py:score_photos()` — Gemini semantic scoring (set and shoot modes); labels photos by position, returns one row per `photo_ids` entry in order, or raises
- `core/rank.py:rank_photos()` — merge + weight + rank (set mode)
- `core/rank.py:_rank_burst()` — apply BURST_WEIGHTS, sort by final_score (burst mode)
- `core/rank.py:flag_softer()` — burst: mark frames with blur_raw below `BURST_SOFTER_RATIO` (0.2) x №1's; nothing is dropped
- `core/profiles.py:PROFILES` — single source of truth for all profile weight dicts
- `core/profiles.py:BURST_WEIGHTS` — burst mode axis weights (face_sharpness, sharpness, face_exposure, exposure)
- `core/profiles.py:validate_weights()` — called on load, raises if weights don't sum to 1.0
- `core/profiles.py:SHOOT_WEIGHTS` / `validate_shoot_weights()` — shoot mode's 8-axis weights; validated at import
- `core/group.py:group_photos()` — features → groups with boundary reasons (shoot mode)
- `core/group.py:decide_pair()` — the §7.3 decision table for one adjacent pair
- `core/group.py:group_measured()` — table + post-pass on precomputed distances (used by the threshold sweep)
- `core/shoot.py:score_group()` — raw scores for one group: face signals + one Gemini call, no weights
- `core/shoot.py:rank_group()` — apply shoot weights to raw scores (re-rankable without Gemini)
- `core/shoot.py:run_shoot()` — group and score a whole shoot; per-group failure isolation
- `core/score_vision.py:build_system_instruction()` — assembles the prompt; `prompt_mode="shoot"` and `force_spread`
- `scripts/eval_shoot.py` — answer-key evaluation harness with a score cache
- `scripts/label_shoot.py` — labelling page builder (`--key` starts from an existing key, `key_start()`); page logic in `scripts/labeller/core.js`, whose `validateKey()` mirrors `eval_shoot.py:resolve_key()`, `top10` included (tests check both agree)
- `scripts/eval_shoot.py:resolve_top10()` — a key's top 10 as full photo ids, or None; `TOP10_SIZE` is 10
- `api/main.py:rank_endpoint()` — FastAPI POST /rank handler; saves uploads, auto-detects mode, calls ingest → score → rank, cleans up
- `api/shoot.py:score_set()` — POST /shoot/{id}/sets/{set}: sweep if due, parse (capped while streaming), validate, store, score in place, rank
- `api/shoot.py:_score()` — maps scoring failures to codes (504 deadline, 502 gemini_failed, 410 deleted, 500); never logs a message, only type and line
- `api/shoot_store.py:store_photos()` / `delete_shoot()` / `sweep()` — the store; every change under one `flock`; `EXPIRE_AFTER_S` (6 d 22 h), `STORE_VERSION`
- `api/shrunk_jpeg.py:problem()` — why an upload isn't a shrunk copy (size, segment allowlist, decode, 1.5 MP ± 2%), or None
- `core/score_vision.py:GeminiTimeout` / `MIN_ATTEMPT_S` — per-attempt timeout and request budget (`attempt_timeout_s`, `deadline`); unset for /rank and the CLI
- `api/main.py:_photo_ids()` — photo_id per upload: the filename exactly as sent; only a missing or repeated name changes
- `api/main.py:_auto_detect_mode()` — 'burst' if ≤6 photos all have capture times within 10 s, else 'set'; each time comes from the `capture_times` field, else the file's EXIF (Exif IFD, via `core/group.py:read_capture_time`)
- `api/main.py:_sent_capture_times()` — parses the PWA's `capture_times` field; anything malformed is ignored (→ set mode)
- `frontend/src/lib/captureTime.js:readShootTags()` / `captureMs()` — Full shoot: time, sub-seconds, orientation and the SOF frame size from the first 128 KB (an SOF further in: `frameAfter()` hops segment headers only); the time as `core/group.py` reads it (tested equal)
- `frontend/src/lib/shoot.js:fileKey()` / `matchRepick()` / `resumeState()` — a picked photo's identity is `(name, size)`, never the date; what a re-pick matched (and `others`, those not in the shoot, offered to add); where a paused run stands
- `frontend/src/lib/shoot.js:accessRecord()` / `accessSummary()` — what Debug keeps from each access check: by pick, how many could still be read (no names)
- `frontend/src/lib/shootPrepare.js:readableFiles()` — can the browser still read these picked files? one byte each, 8 at a time
- `frontend/src/lib/group.js:groupPhotos()` — the phone's grouping; must reproduce `tests/fixtures/grouping_golden.json` (change with `core/group.py`)
- `frontend/src/lib/fingerprint.js:fingerprintRgba()` — dHash + histogram from canvas pixels; equal to `core/group.py` on the same pixels
- `frontend/src/lib/shootPrepare.js:preparePhoto()` — one Full shoot photo, or why not (`lost` = `NotReadableError`: re-pick)
- `frontend/src/screens/ShootScreen.jsx` — the Full shoot flow: pick (each prepared at once), prepare with access checks, resume/re-pick, sets with "Add more photos", version screen, New shoot
- `frontend/src/lib/captureTime.js:readPhotoTags()` — DateTimeOriginal and Orientation from the first 128 KB of an original JPEG; reads no other tag
- `core/ingest.py:apply_orientation()` — turns stored pixels upright for an EXIF orientation (1–8); `ingest(paths, orientations=)` applies it
- `api/main.py:_sent_orientations()` — parses the PWA's `orientations` field (values 1–8 only; anything else ignored)
- `api/main.py:_left_out()` — every upload not in `ranked`, with its reason; each photo comes back exactly once
- `frontend/src/lib/leftOut.js:leftOutPhotos()` — what the results screen names as left out (phone, server, safety net)
- `frontend/src/lib/freshness.js:newerBuildDeployed()` — does the deployed shell load a different bundle than this page?
- `frontend/src/components/PhotoViewer.jsx` — full-screen viewer: originals at full resolution, pinch/swipe, keyboard
- `frontend/src/lib/notes.js:fallbackNotes()` — one note per photo without a Gemini note, each true for its photo; `noteClaims()` is the same as data (tested)
- `frontend/src/compress.js:compressImage()` — ~1.5 MP JPEG re-encode (`createImageBitmap`, else an `<img>`); on failure the JPEG with its metadata stripped; else `unprepared` (not uploaded); `failures` lists every stage that failed
- `frontend/src/lib/stripJpeg.js:stripJpegMetadata()` — keeps only the segments a decoder needs (allowlist) and nothing after EOI; null if it can't (`stripJpeg()` also says why)
- `frontend/src/components/PrepDetails.jsx` — the "Details" line for photos that couldn't be prepared: each failed stage in the browser's words (wording in `lib/unprepared.js`)
- `api/main.py:_run_burst()` — burst scoring sub-routine (called after EXIF stripping by ingest)
- `api/main.py:_run_set()` — set mode scoring sub-routine (deterministic → Gemini → merge → rank)

---

## Secrets

```
GEMINI_API_KEY=your_key_here
```

Never hardcode. Never commit `.env`. `.env.example` shows the required keys.
