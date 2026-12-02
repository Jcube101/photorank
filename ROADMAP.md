# PhotoRank Roadmap

Each phase has an explicit gate. The next phase does not start until the gate
condition is met and confirmed on real photos.

---

## Phase 1 — CLI Pipeline ✓ COMPLETE

**Goal:** A working, quality-verified scoring pipeline that can be run from the
terminal on a folder of real phone photos.

**Two modes (both ship in Phase 1):**

**`--mode burst`** — for 2–6 near-identical photos from the same moment.
Gemini is skipped entirely — no API cost, no network latency.
Signals: full-image sharpness and exposure + face-region sharpness and exposure
(OpenCV Haar cascade crop). Face-region signals catch per-face focus differences
that full-image sharpness misses. Fast enough for immediate feedback.

**`--mode set`** (default) — for larger or more varied photo sets.
Full two-layer pipeline: deterministic pre-filter (blur gate) then Gemini
semantic scoring (expression, composition, subject_focus, camera_engagement).
Gemini is only called on photos that pass the blur gate.

**In scope:**
- `core/score_tech.py` — deterministic scorer (sharpness, exposure)
- `core/score_burst.py` — face-region scorer for burst mode
- `core/score_vision.py` — Gemini semantic scorer (set mode only)
- `core/rank.py` — mode-aware pipeline, profile weights, CLI output
- Four built-in profiles: family, portrait, event, travel
- Custom profile via `--weights` JSON flag (set mode)
- Adjustable blur gate threshold
- Full score breakdown in output (per-axis scores, weights, sources, notes)

**Out of scope:**
- Any web server, API, or UI
- Batch/bulk photo handling beyond what fits in a folder
- Moment grouping

**Definition of done:**
- [x] Burst mode: run against at least three real burst sets (2–6 photos). Top pick
      agrees with human's top pick in >80% of test sets
- [x] Set mode: run against at least three varied sets (7–20 photos). Top pick
      agrees with human's top pick in >80% of test sets
- [x] Score breakdown explains the ranking in a way that makes sense to a
      non-technical reviewer
- [x] Exposure scoring correctly penalises blown highlights and underexposed shots
- [x] LEARNINGS.md updated with anything surprising from real-photo testing

**Phase 1 gate:** ✓ Passed — both modes validated against real photos. Phase 2 may begin.

---

## Phase 2 — FastAPI + Raspberry Pi Deployment ✓ COMPLETE

**Goal:** The Phase 1 pipeline accessible from a phone via a URL.

**In scope:**
- [x] FastAPI app wrapping Phase 1 logic (`api/main.py`)
- [x] `POST /rank` endpoint — multipart upload, returns scored JSON
- [x] `GET /health` endpoint
- [x] Immediate file deletion (try/finally, before response is dispatched)
- [x] EXIF stripping before images are sent to Gemini (cv2 strips via ingest)
- [x] Auto burst-mode detection from EXIF timestamps
- [x] Cloudflare Tunnel setup → `photorank.job-joseph.com`
- [x] Cloudflare Access gate (email-based auth)
- [x] Systemd service (auto-restarts on reboot)
- [x] `.env` on Pi for `GEMINI_API_KEY`

**Out of scope:**
- Any frontend
- User accounts or persistent sessions
- Batch/bulk ranking

**Definition of done:**
- [x] Upload photos from an iPhone, get ranked JSON back, in <60 seconds for 20 photos
- [x] Verified that files are deleted before response — confirmed with filesystem check
- [x] API accessible over Cloudflare tunnel; returns 401 for unauthenticated requests
- [x] Survives a Pi reboot (systemd service auto-restarts)
- [x] `GET /health` returns 200 and correct `gemini_key_set` value

**Phase 2 gate:** ✓ Passed — all items confirmed on real device. Phase 3 may begin.

---

## Phase 3 — Mobile-First PWA ✓ COMPLETE

**Goal:** A usable, fast UI that runs in a phone browser. No App Store required.

**In scope:**
- [x] React + Vite PWA in `frontend/` (state machine in `src/App.jsx`; screens
      and components under `src/screens/` and `src/components/`)
- [x] Mobile-first layout (390px base, centred up to 480px on larger screens)
- [x] Photo upload: file picker + drag-and-drop, 2–20 validation with inline error
- [x] Profile selector (family / portrait / travel / event)
- [x] Three screens: upload, loading (animated pipeline stages), results
- [x] Hero №1 result + runners-up with expandable per-axis score breakdown
      (bar width = contribution, explicit math, dashed axis-max cap) rendered
      dynamically from the API `score_breakdown` (both burst and set modes)
- [x] Client-side image compression before upload (~1.5 MP, JPEG q0.85;
      HEIC→JPEG so previews render) — moved into the frontend
- [x] PWA manifest (add to home screen) + service worker (offline app shell;
      never caches `/rank`)
- [x] Graceful error/offline states — friendly copy, never raw server detail

Auth note: Cloudflare Access redirect is handled by the tunnel transparently;
the frontend makes no auth-specific code changes.

**Out of scope:**
- User accounts, saved history, or persistent rankings
- Moment grouping or full-day bulk cull
- Native app (App Store / Play Store)

**Definition of done:**
- [x] Golden path works: pick photos, select profile, get ranked results
- [x] Score breakdown is readable and makes sense to a non-technical user
- [x] Notes are displayed prominently — not buried
- [x] Upload + score + display completes in <90 seconds for 20 photos on a phone
      — confirmed 59s on Samsung via PWA, June 2026 (after concurrent Gemini batches)
- [x] Passes Lighthouse PWA audit (installable) — PageSpeed Insights (mobile),
      June 2026: Performance 92, Accessibility 100, Best Practices 100, SEO 100
- [x] Works offline with a sensible error state (not just a blank screen)

**Phone testing — confirmed (June 2026):**
- [x] Images display correctly in both browser and standalone PWA (service worker
      no longer intercepts `blob:` preview URLs)
- [x] Score breakdown visible on all cards — hero №1 now expands like runners-up
- [x] PWA installs to the home screen on Android
- [x] 2-photo minimum works correctly after the blur-gate fix (was a false 422)
- [x] Save winner works in PWA mode (downloads from a fresh Blob handle)

Build verified locally (`npm run build`), breakdown bar math validated against
SPECS §5.3, and the served bundle/manifest/SW/icons confirmed. The <90s target
is met — 59s end-to-end for 20 photos on a Samsung via PWA after the Gemini
batches were made concurrent (see LEARNINGS). Lighthouse (PageSpeed Insights,
mobile, June 2026) confirmed all targets: **Performance 92, Accessibility 100,
Best Practices 100, SEO 100** — after the five-fix accessibility/SEO pass
(robots.txt content-type, text contrast, viewport zoom, `<main>` landmark,
font preload). All Phase 3 definition-of-done items are complete.

Post-build enhancement: on-device profile switcher (re-rank a set-mode result
under any profile via pure client-side re-weight — no API call) and
sessionStorage result persistence so the PWA survives Android background kills.

**Phase 3 gate:** ✓ Passed — end-to-end flow confirmed on a real phone, and a
non-technical person completed the full flow unaided. PhotoRank v1 (Archetype 1,
burst + set) is shippable; the two outstanding audits above are follow-ups, not
gate blockers.

---

## Phase 4 — Authentication (Cloudflare Access) ✓ COMPLETE

**Goal:** Gate `photorank.job-joseph.com` behind authentication without touching
app code.

**In scope:**
- [x] Cloudflare Access policy: email one-time-PIN (OTP), 24-hour session
- [x] Protects the entire domain — frontend **and** API, including `/rank` — at
      the Cloudflare edge; no backend code changes
- [x] Configured via `~/projects/dev-meta/cf_access_setup.py`

**Out of scope:**
- Application-level auth (accounts, passwords, tokens in app code)
- Per-user roles / authorization — a single allowed-email policy is enough for v1

**Definition of done:**
- [x] Unauthenticated requests are 302-redirected to the Access login page
      (verified on `/`, `/rank`, `/health` — 2026-06-24)
- [x] Email OTP grants a 24-hour session across the whole domain incl. `/rank`
- [x] No code changes required — protection is entirely at the Cloudflare edge

**Phase 4 gate:** ✓ Passed — 2026-06-24. Access enforced at the edge. Same-domain
serving (frontend + API on one hostname) means no CORS preflight issue with
`/rank` (see LEARNINGS).

---

## v2 — Full shoot mode (Archetype 2)

One long, ordered shoot (100–300 photos) → contiguous sets → a pick per set.
Design and gates: `docs/V2-PLAN.md` (§11); review: `docs/V2-REVIEW.md`.

### Phase A — Grouping and shoot scoring engine (CLI + evaluation) ✓ COMPLETE

- [x] `core/group.py`: capture time, dHash, HSV histogram, the §7.3 decision table, post-pass, boundary reasons; golden fixture for the Phase B JS port
- [x] `core/shoot.py` + `--mode shoot`: face signals and one Gemini call per set, `SHOOT_WEIGHTS`
- [x] `scripts/eval_shoot.py` evaluation harness with a score cache; `scripts/label_shoot.py` labelling page
- [x] Wat Arun answer key (`eval/wat_arun/answer_key.json`, 187 photos, 36 sets)

**Phase A gate:** ✓ Passed — 2026-11-26. Measured on Wat Arun with the chosen
defaults, forced spread off, 3 Gemini runs:
- Grouping: **3 corrections** (target ≤ 3), boundary F1 0.96, exact-set match 86%.
- Oracle top-1 **44%** (42–47% over runs): below the 50% target, within
  Gemini's run-to-run range, **accepted by the owner**.
- Oracle top-3 **79%** (78–81%): 1 point below the 80% target, within
  run-to-run range, **accepted by the owner**.
- The owner first accepted on the 34-set figures (top-1 46%, top-3 81%),
  measured before two sets could be scored; with all 36 scored, the numbers
  above are the record.

**Defaults chosen (2026-11-26):**
- Grouping: fixed time rule with `T_SOFT` 15 s, `H_LOW` 10, `C_LOW` 0.15, other
  thresholds unchanged (`GROUPING_VERSION` 2). The adaptive time rule is available, off.
- `SHOOT_WEIGHTS`: face_sharpness 0.1, expression 0.3, subject_focus 0.3,
  composition 0.3, all other axes 0.
- Forced spread off in shoot mode (`--force-spread` adds it back).

Also decided 2026-11-26: one set per synchronous request instead of a jobs API
(V2-REVIEW J9), and results show each set's top 3 for the user to choose from.

### Phase B — Full shoot: a ranked shortlist on the phone — IN PROGRESS

Specified 2026-11-29: `docs/V2-PLAN.md` §9 (design), §10 (API), §11.2 (steps
and gates). The old Phase B and C are merged into this one; merge and split
are out of scope. Each step is one PR with a gate checked on the phone.

- [x] **B0** Top-10 labeller: `label_shoot.py --key`, Top 10 mode, `top10` in the answer key. *Built 2026-11-29; gate passed 2026-11-29: the owner's Wat Arun top 10 is in the key.*
- [x] **B1** Pi storage of shrunk copies (under 7 days), the set endpoint, the sweep timer. *Merged 2026-11-29 (PR #29, with `PrivateTmp=true` in #31). Gate passed 2026-11-29: live smoke 16/16, the timer swept a back-dated shoot, `/shoot/limits` on the phone.*
- [ ] **B2** Phone: prepare, group, upload loop, in three PRs (V2-PLAN §11.2):
  - [ ] **B2a** Prepare and group on the phone, nothing sent. *Merged 2026-11-30 (PR #33). Gate, first try: items 1–3 passed on the phone (35 sets, every copy clean); resume was unusable (a re-pick matched nothing) and two runs stopped off screen; fixed in PR #34. Second try (2026-12-02): resume works and the sets match (`dcaf21eb`), but Android takes back access to the picked photos when the app leaves the screen mid-prepare, and its picker takes 100 a pick. A second follow-up (PR #35, 2026-12-02) stopped the run off screen and asked for a re-pick. Third try (2026-12-03): items 1–6 passed, but a second pick can take back the first, and after going home the photos could often still be read. The third follow-up (PR #36, 2026-12-03) prepares each pick before the next ("Add more photos"), carries on when the photos can still be read, and offers to add a re-pick's new photos. Fourth try (2026-12-03): after a pick of 100, every photo became unreadable about 14 s after the pick, on screen, twice. A pick test page (PR #37, `/picktest.html`, from Debug) compares Android's Photo Picker with its Files chooser and times copying the originals into OPFS on the phone; its results choose the next design.*
  - [ ] **B2b** The set round: sends photos to the Pi (needs the owner's OK)
  - [ ] **B2c** Interruptions: Access expiry, one tab, no reload mid-run
- [ ] **B3** Final round and the small-shoot path
- [ ] **B4** Review screen and dial
- [ ] **B5** Output: shortlisted originals, zip, share
- [ ] **B6** Evaluation: shortlist metrics on Wat Arun (no pass bar until measured)

---

## Future — Not Scoped

These are being tracked but have no timeline or design yet. They do not
influence the current architecture.

**v2 — Full-day bulk cull (Archetype 2)**
Now scoped as "Full shoot mode" above (Phase A complete). Unordered or
multi-day libraries remain unscoped.

**Native apps**
React Native wrapper for iOS and Android. Likely post-v2.

**Desktop app**
Electron or Tauri for photographers who shoot on a camera and import to a
laptop. Different import flow, potentially higher-res images, different
compression needs.

**Custom preference model**
A lightweight model trained on consented user selection history — learns
individual aesthetic preferences over time. Requires explicit opt-in consent
(`training_consent boolean`). Must never train on data from users who have
not opted in.

**Instagram-aware scoring**
A profile tuned for carousel selection: composition and subject focus weighted
for square/portrait crop, expression still primary. Needs research into what
actually performs on Instagram.

**Natural language queries via Claude API**
"Find the best shot from the beach" or "Show me the ones where she's laughing."
Requires moment metadata and a retrieval layer — significant scope expansion.
