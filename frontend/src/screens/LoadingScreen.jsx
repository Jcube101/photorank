// Screen 2 — Loading. Compresses the chosen photos, posts them to /rank, and
// animates the pipeline stages while the single request is in flight.
//
// The stages mirror the real backend (ingest → score_tech → score_vision →
// rank). Since /rank is one blocking call, the progress bar eases toward ~92%
// while waiting and completes when the response lands. The "Scoring axes"
// (Gemini) stage is dropped when we expect burst mode (≤6 photos) — purely a
// display cue; the server makes the real burst/set decision from the capture
// times we read here, before compression strips EXIF (lib/captureTime.js).

import { useEffect, useRef, useState } from "react";
import { MIN_FILES, profileName } from "../config.js";
import { compressImage, STAGES } from "../compress.js";
import { rankPhotos } from "../api.js";
import { uploadNames } from "../lib/uploadNames.js";
import { readPhotoTags } from "../lib/captureTime.js";
import { lostAccess, tooFewMessage } from "../lib/unprepared.js";

export default function LoadingScreen({ files, profile, onDone, onError, onBack }) {
  const count = files.length;
  const isBurstGuess = count <= 6;
  const stages = isBurstGuess
    ? ["Decoding photos", "Detecting subjects", "Ranking"]
    : ["Decoding photos", "Detecting subjects", "Scoring axes", "Ranking"];

  const [pct, setPct] = useState(0.02);
  const [compressedCount, setCompressedCount] = useState(0);
  const [previews, setPreviews] = useState([]); // {name, url|null} as compressed
  const [finished, setFinished] = useState(false);

  const finishedRef = useRef(false);
  const abortRef = useRef(null);

  // ── Pipeline: compress → rank ──────────────────────────────────────────
  useEffect(() => {
    let cancelled = false;
    let handedOff = false;
    const createdUrls = [];
    const controller = new AbortController();
    abortRef.current = controller;

    (async () => {
      try {
        const compressed = [];
        // photo_id → preview URL. Each file is uploaded under a distinct name
        // that the server echoes back as its photo_id (lib/uploadNames.js).
        const previewMap = new Map();
        const names = uploadNames(files.map((f) => f.name));
        // upload name → "YYYY:MM:DD HH:MM:SS", for burst detection, and
        // upload name → EXIF orientation (2–8) for photos uploaded stripped,
        // so the server can turn them upright. Both are read from the original,
        // before compression or stripping drops EXIF. Nothing else from EXIF
        // is sent. A compressed photo is already upright (the browser applies
        // the orientation when decoding), so its orientation is never sent.
        const captureTimes = {};
        const orientations = {};
        // Upload names of photos that couldn't be prepared, so aren't sent,
        // and for each, what failed: shown on screen under "Details", never sent.
        const unprepared = [];
        const prepDetails = [];
        for (const [i, f] of files.entries()) {
          const { time, orientation, readError } = await readPhotoTags(f);
          const r = await compressImage(f, names[i]);
          if (cancelled) {
            if (r.previewUrl) URL.revokeObjectURL(r.previewUrl);
            return;
          }
          if (r.file) {
            compressed.push(r.file);
            if (time) captureTimes[r.name] = time;
            if (r.status === "stripped" && orientation > 1) orientations[r.name] = orientation;
            previewMap.set(r.name, r.previewUrl);
            createdUrls.push(r.previewUrl);
          } else {
            unprepared.push(r.name);
            const read = readError ? [{ stage: STAGES.tags, error: readError }] : [];
            prepDetails.push({
              name: r.name, type: f.type, size: f.size, failures: [...read, ...r.failures],
            });
          }
          setCompressedCount((c) => c + 1);
          setPreviews((p) => [...p, { name: r.name, url: r.previewUrl }]);
        }
        if (compressed.length < MIN_FILES) {
          const err = new Error(tooFewMessage(unprepared, compressed.length, MIN_FILES));
          err.kind = "unprepared";
          err.details = prepDetails;
          // Android took back access to them: only a new pick can help.
          err.lostAccess = lostAccess(prepDetails);
          throw err;
        }

        const result = await rankPhotos(compressed, profile, {
          signal: controller.signal,
          captureTimes,
          orientations,
        });
        if (cancelled) return;

        finishedRef.current = true;
        setFinished(true);
        handedOff = true;
        // Let the bar visibly reach 100% before swapping screens.
        setTimeout(() => {
          // The original files, by upload name, for the full-screen viewer
          // (full resolution). They stay in memory and never leave the phone.
          const originals = new Map(names.map((name, i) => [name, files[i]]));
          if (!cancelled) {
            onDone(result, previewMap, {
              unprepared, uploaded: compressed.map((f) => f.name), originals, prepDetails,
            });
          }
        }, 360);
      } catch (err) {
        if (cancelled || err?.name === "AbortError") return;
        onError(err);
      }
    })();

    return () => {
      cancelled = true;
      controller.abort();
      // Only revoke previews we still own — once handed off, the results
      // screen is responsible for them.
      if (!handedOff) createdUrls.forEach((u) => URL.revokeObjectURL(u));
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // ── Progress animation ─────────────────────────────────────────────────
  useEffect(() => {
    let raf;
    const tick = () => {
      setPct((p) => {
        const target = finishedRef.current ? 1 : 0.92;
        const next = p + (target - p) * 0.035;
        return next > 0.999 ? 1 : next;
      });
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, []);

  const stageIdx = Math.min(stages.length - 1, Math.floor(pct * stages.length));
  const processed = finished ? count : compressedCount;
  const profLabel = profileName(profile);

  return (
    <div className="pr-app">
      <div className="pr-scroll">
        <div className="loading-screen">
          <div className="loading-top">
            <button className="loading-back" onClick={onBack}>
              <span style={{ fontSize: 14 }}>‹</span> Cancel
            </button>
            <div className="eyebrow">{profLabel} profile</div>
          </div>

          <div className="loading-center">
            <div className="loading-status">
              <div className="loading-eyebrow">
                <span className="loading-dot" />
                <span className="eyebrow" style={{ color: "var(--accent)" }}>
                  Analysing
                </span>
              </div>
              <div className="display loading-title">
                Reading <em>{count}</em> photos
                <br />
                for the moment that lands.
              </div>
              <div className="loading-sub">
                Scoring via PhotoRank AI — sharpness, expression, composition,
                exposure, focus.
              </div>
            </div>

            <div className="loading-thumbs" aria-hidden="true">
              {Array.from({ length: count }).map((_, i) => {
                const item = previews[i];
                const done = i < processed;
                return (
                  <div
                    key={i}
                    className={
                      "loading-thumb" +
                      (item?.url ? "" : " placeholder") +
                      (done ? " done" : "")
                    }
                  >
                    {item?.url && <img src={item.url} alt="" />}
                    {done && <span className="check">✓</span>}
                  </div>
                );
              })}
            </div>
          </div>

          <div className="loading-stats">
            <div>
              <div className="loading-progress-row">
                <div className="loading-count">
                  <span className="mono">{String(processed).padStart(2, "0")}</span>
                  <span style={{ color: "var(--muted)" }}>
                    {" "}
                    / {String(count).padStart(2, "0")} processed
                  </span>
                </div>
                <div className="loading-pct mono">{Math.round(pct * 100)}%</div>
              </div>
              <div className="loading-bar">
                <div
                  className="loading-bar-fill"
                  style={{ width: `${pct * 100}%` }}
                />
              </div>
            </div>
            <div className="loading-stages">
              {stages.map((s, i) => {
                const done = finished || i < stageIdx;
                const active = !finished && i === stageIdx;
                return (
                  <div
                    key={s}
                    className={"stage " + (done ? "done" : active ? "active" : "")}
                  >
                    <div className="stage-marker">{done ? "✓" : ""}</div>
                    <div>{s}</div>
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
