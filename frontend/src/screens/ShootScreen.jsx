// Full shoot, step B2a (docs/V2-PLAN.md §9.2 steps 1–3, §11.2): pick a whole
// shoot, prepare every photo on the phone, and group it into sets. Nothing is
// sent anywhere yet: scoring comes in B2b.
//
//   pick       choose 2–300 JPEGs, in as many picks as needed (de-duplicated;
//              Android's picker takes 100 at a time)
//   space      not enough room on the phone for this shoot
//   preparing  one photo at a time, each stored before the next (resumable);
//              if the app goes off screen it stops after the photo it is on,
//              since Android may take back access to the picked photos
//   repick     the app went off screen or was closed mid-prepare, Android
//              took back access, or some photos weren't picked again: says
//              how many are prepared; after a new pick, how many it matched,
//              then "Continue preparing" prepares only the ones still to do
//   grouped    "Found 35 sets": the sets, what was left out, Details, Debug
//   version    a shoot saved by another version: never read, only deleted
//
// The originals' File handles live in memory only (`handles`). Everything
// else is in IndexedDB (lib/shootStore.js) for up to 7 days, so a killed app
// resumes, and New shoot deletes it all at once.

import { useCallback, useEffect, useRef, useState } from "react";
import { SHOOT } from "../config.js";
import { groupPhotos } from "../lib/group.js";
import {
  accessRecord, addPicks, counts, features, fileKey, isExpired, matchRepick, newShoot, plainError, reasonLabel,
  resumeState, setsFromGrouping, storageNeed, timingStats, versionMessage, versionProblem,
} from "../lib/shoot.js";
import { lastSeen, noteSeen, stopRecord } from "../lib/lastSeen.js";
import { clearShoot, loadPhotos, loadShoot, savePrepared, saveShoot } from "../lib/shootStore.js";
import { preparePhoto, readableFiles, SHOOT_STAGES } from "../lib/shootPrepare.js";
import { holdWakeLock } from "../lib/wakeLock.js";
import { formatBytes, isPersisted, requestPersistence, storageEstimate } from "../lib/storageInfo.js";
import { browserSummary, LOST_ACCESS_MESSAGE } from "../lib/unprepared.js";
import ShootDetails from "../components/ShootDetails.jsx";
import ShootDebug from "../components/ShootDebug.jsx";

const JPEG_ACCEPT = "image/jpeg,.jpg,.jpeg";

// Android's photo picker takes at most 100 photos in one pick (the owner,
// 2026-12-02): a bigger shoot is picked in parts.
const pickLimit = `Up to ${SHOOT.PICK_MAX} at a time; add more after.`;

const LEFT_OUT = {
  too_large: "Too large to prepare on this phone",
  unprepared: "Couldn't prepare it (see Details)",
  not_jpeg: "Not a JPEG: Full shoot takes JPEG only",
};

// The capture time as the camera showed it: times are stored as if UTC.
const clockTime = (ms) => (ms === null || ms === undefined ? null : new Date(ms).toISOString().slice(11, 19));
const shootDate = (ms) => new Date(ms).toLocaleDateString(undefined, { day: "numeric", month: "short" });

/** Resolves when the page is on screen (at once if it is). */
function untilVisible() {
  return new Promise((resolve) => {
    const check = () => {
      if (document.visibilityState !== "visible") return;
      document.removeEventListener("visibilitychange", check);
      resolve();
    };
    document.addEventListener("visibilitychange", check);
    check();
  });
}

const plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/** "About 1 min 40 s left", from the median time per photo so far (after 3). */
function timeLeft(shoot, progress) {
  const t = shoot && timingStats(shoot.stats.prepare_ms);
  if (!t || t.count < 3 || !progress) return null;
  const s = Math.round((t.median * (progress.total - progress.done)) / 1000);
  if (s < 5) return "Almost done";
  return `About ${s >= 60 ? `${Math.floor(s / 60)} min ${s % 60} s` : `${s} s`} left`;
}

export default function ShootScreen({ modeSwitch, onBusyChange }) {
  const [phase, setPhase] = useState("loading");
  const [shoot, setShoot] = useState(null);
  const [picks, setPicks] = useState([]); // file entries, before the run starts
  const [notice, setNotice] = useState(null);
  const [problem, setProblem] = useState(null);
  const [progress, setProgress] = useState(null); // {done, total}
  // Why the last run stopped for a re-pick: "left" (it went off screen) or
  // "read" (a photo couldn't be read on screen), else null.
  const [lostAccess, setLostAccess] = useState(null);
  const [wakeLock, setWakeLock] = useState(null);
  const [persisted, setPersisted] = useState(undefined); // undefined: not read yet; null: unsupported
  const [records, setRecords] = useState(null); // Map upload_name -> {url, ms, ...}
  const [repicked, setRepicked] = useState(null); // the last re-pick's matchRepick() counts
  const handles = useRef(new Map()); // upload_name -> File, in memory only
  const pickOf = useRef(new Map()); // upload_name -> {pick, at}: which pick gave its File (Debug only)
  const pickCount = useRef(0);
  const run = useRef({ cancelled: false, running: false });
  const pickRef = useRef(null);
  const addRef = useRef(null);
  const repickRef = useRef(null);

  // Never reload over picked photos or a run (App.jsx, lib/freshness.js),
  // nor over photos picked again, or still readable, and not yet prepared.
  useEffect(() => {
    const busy = phase === "preparing" || (phase === "pick" && picks.length > 0)
      || (phase === "repick" && (repicked || lostAccess === "read"));
    onBusyChange?.(busy ? 1 : 0);
  }, [phase, picks.length, repicked, lostAccess, onBusyChange]);

  useEffect(() => () => onBusyChange?.(0), [onBusyChange]);

  // Chrome keeps a persistent-storage grant: read it, so Debug says what it
  // is after a reopen too (it said "unknown": LEARNINGS 2026-12-02).
  useEffect(() => {
    let alive = true;
    isPersisted().then((v) => alive && setPersisted((cur) => (cur === undefined ? v : cur)));
    return () => {
      alive = false;
    };
  }, []);

  // Open whatever is stored.
  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        let s = await loadShoot();
        if (s && isExpired(s, Date.now(), SHOOT.RETENTION_MS)) {
          await clearShoot();
          s = null;
        }
        if (!alive) return;
        if (s && !versionProblem(s) && s.status === "preparing") {
          // A run the app didn't finish: the File handles are gone. If the run
          // didn't end on its own, the app was closed: note where (lib/lastSeen.js).
          const stop = stopRecord(lastSeen(), counts(s).prepared, document.wasDiscarded);
          if (stop) {
            s = { ...s, stats: { ...s.stats, stops: [...(s.stats.stops ?? []), stop] } };
            noteSeen("ended");
            saveShoot(s).catch(() => {});
          }
        }
        setShoot(s);
        if (!s) setPhase("pick");
        else if (versionProblem(s)) setPhase("version");
        else if (s.status === "grouped") setPhase("grouped");
        else setPhase("repick");
      } catch (error) {
        if (!alive) return;
        setProblem(`Couldn't open this phone's shoot storage: ${error?.name ?? "error"}.`);
        setPhase("pick");
      }
    })();
    return () => {
      alive = false;
      run.current.cancelled = true;
    };
  }, []);

  // Thumbnails and capture times for the sets view.
  useEffect(() => {
    if (phase !== "grouped" || !shoot) return undefined;
    let alive = true;
    const urls = [];
    loadPhotos().then((recs) => {
      if (!alive) return;
      const map = new Map();
      for (const r of recs) {
        const url = r.thumb ? URL.createObjectURL(r.thumb) : null;
        if (url) urls.push(url);
        map.set(r.photo_id, { url, ms: r.captured_at_ms, time_source: r.time_source });
      }
      setRecords(map);
    });
    return () => {
      alive = false;
      urls.forEach((u) => URL.revokeObjectURL(u));
    };
  }, [phase, shoot?.shoot_id, shoot?.status]);

  // ── Picking ──────────────────────────────────────────────────────────────
  const onPicked = (list, append) => {
    const picked = Array.from(list ?? []);
    if (!picked.length) return;
    if (!append) handles.current.clear();
    const { files, duplicates, notJpeg } = addPicks(append ? picks : [], picked);
    const byKey = new Map(picked.map((f) => [fileKey(f), f]));
    const pick = { pick: ++pickCount.current, at: Date.now() };
    for (const entry of files) {
      // A photo picked again takes its newest File: the older one may be
      // one Android no longer lets the app read (LEARNINGS 2026-12-02).
      const file = byKey.get(fileKey(entry));
      if (file) {
        handles.current.set(entry.upload_name, file);
        pickOf.current.set(entry.upload_name, pick);
      }
    }
    setPicks(files);
    const parts = [];
    if (duplicates) parts.push(`${duplicates} already picked, skipped`);
    if (notJpeg) parts.push(`${notJpeg} not JPEG, will be left out`);
    setNotice(parts.length ? `${parts.join(" · ")}.` : null);
    setProblem(null);
  };

  const jpegs = picks.filter((f) => f.status === "pending").length;
  const pickError =
    picks.length === 0 ? null
      : jpegs < SHOOT.MIN_PHOTOS ? `Pick at least ${SHOOT.MIN_PHOTOS} JPEGs.`
        : jpegs > SHOOT.MAX_PHOTOS ? `That's ${jpegs} photos; a shoot takes at most ${SHOOT.MAX_PHOTOS}.`
          : null;

  // ── The run ──────────────────────────────────────────────────────────────
  const prepareAll = useCallback(async (initial) => {
    if (run.current.running) return;
    run.current = { cancelled: false, running: true };
    let s = initial;
    let noted = false;
    let offScreen = false; // went off screen during this run
    let focusLost = false; // the window lost focus during this run (Debug only)
    noteSeen("visible");
    const onVisibility = () => {
      const visible = document.visibilityState === "visible";
      noteSeen(visible ? "visible" : "hidden");
      if (!visible) offScreen = true;
    };
    const onBlur = () => {
      focusLost = true;
    };
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("blur", onBlur);
    const lock = holdWakeLock((state, error) => {
      setWakeLock(state);
      if (state === "refused" && !noted) {
        noted = true;
        s = { ...s, notes: [...s.notes, { stage: SHOOT_STAGES.wakeLock, error: plainError(error) }] };
      }
    });
    // Stop for a re-pick (V2-PLAN §9.2, §9.8). Once the app is on screen
    // again, note how many of the photos still to prepare can still be read,
    // by pick (Debug), then show the re-pick screen. After going off screen
    // every one of them is picked again (the owner, 2026-12-02); after a
    // read error on screen, those still readable are kept.
    const stopForRepick = async (cause) => {
      setShoot(s);
      await untilVisible();
      if (run.current.cancelled) return;
      setProgress((p) => (p ? { ...p, checking: true } : p));
      const toCheck = s.files.filter((f) => f.status === "pending" && handles.current.has(f.upload_name));
      const ok = await readableFiles(toCheck.map((f) => handles.current.get(f.upload_name)));
      if (run.current.cancelled) return;
      const record = accessRecord({
        prepared: counts(s).prepared, cause, focusLost, now: Date.now(),
        probes: toCheck.map((f, i) => ({ ...(pickOf.current.get(f.upload_name) ?? { pick: 0, at: 0 }), readable: ok[i] }))
          .map(({ pick, at, readable }) => ({ pick, pickedAt: at, readable })),
      });
      s = { ...s, stats: { ...s.stats, access_lost: [...(s.stats.access_lost ?? []), record] } };
      saveShoot(s).catch(() => {});
      if (cause === "left") handles.current.clear();
      else toCheck.forEach((f, i) => !ok[i] && handles.current.delete(f.upload_name));
      setShoot(s);
      setRepicked(null);
      setLostAccess(cause);
      setPhase("repick");
    };
    try {
      const total = s.files.filter((f) => f.status !== "not_jpeg").length;
      let done = s.files.filter((f) => f.status !== "pending" && f.status !== "not_jpeg").length;
      setProgress({ done, total });
      for (const entry of s.files.filter((f) => f.status === "pending")) {
        if (run.current.cancelled) return;
        if (offScreen || document.visibilityState !== "visible") {
          // Off screen (screen off, another app, a screenshot's editor):
          // Android may take back access to every picked photo then
          // (LEARNINGS 2026-12-02), so stop after the photo already done.
          await stopForRepick("left");
          return;
        }
        const file = handles.current.get(entry.upload_name);
        if (!file) continue; // not picked again: asked for below
        const result = await preparePhoto(file, entry.upload_name);
        if (run.current.cancelled) return;
        if (result.status === "lost") {
          await stopForRepick(offScreen ? "left" : "read");
          return;
        }
        s = applyResult(s, entry, file, result);
        try {
          if (result.record) await savePrepared(s, result.record);
          else await saveShoot(s);
        } catch (error) {
          const stored = { ...s, notes: [...s.notes, { stage: SHOOT_STAGES.store, error: plainError(error) }] };
          setShoot(stored);
          setProblem(error?.name === "QuotaExceededError"
            ? "The phone ran out of room for this shoot. Free some space, then pick the photos again."
            : `Couldn't store a photo on the phone (${error?.name ?? "error"}).`);
          saveShoot(stored).catch(() => {});
          setPhase("repick");
          return;
        }
        if (run.current.cancelled) return;
        done += 1;
        setShoot(s);
        setProgress({ done, total });
      }
      if (s.files.some((f) => f.status === "pending")) {
        setShoot(s);
        setLostAccess(null);
        setPhase("repick");
        return;
      }
      const grouping = groupPhotos(features(await loadPhotos()));
      delete grouping.pairs;
      s = { ...s, status: "grouped", grouping };
      await saveShoot(s);
      if (run.current.cancelled) return;
      setShoot(s);
      setPhase("grouped");
    } catch (error) {
      setProblem(`Preparing stopped: ${error?.name ?? "error"}: ${error?.message ?? ""}`);
      setShoot(s);
      setPhase("repick");
    } finally {
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("blur", onBlur);
      noteSeen("ended");
      lock.stop();
      run.current.running = false;
    }
  }, []);

  const start = async () => {
    setProblem(null);
    const need = storageNeed(picks, SHOOT.BYTES_PER_PHOTO, SHOOT.ORIGINALS_RESERVED);
    const estimate = await storageEstimate();
    if (estimate && estimate.quota - estimate.usage < need) {
      setNotice(`This shoot needs about ${formatBytes(need)} on the phone, and ${formatBytes(estimate.quota - estimate.usage)} is free.`);
      setPhase("space");
      return;
    }
    const s = newShoot(picks, Date.now());
    s.browser = browserSummary(navigator);
    s.stats.largest_original = Math.max(0, ...picks.map((f) => f.size));
    const granted = await requestPersistence();
    setPersisted(granted);
    if (granted === false) {
      s.notes.push({ stage: SHOOT_STAGES.persist, error: "refused: Chrome may delete the shoot if the phone runs low on space" });
    }
    try {
      await saveShoot(s);
    } catch (error) {
      setProblem(`Couldn't store the shoot on the phone (${error?.name ?? "error"}).`);
      return;
    }
    setShoot(s);
    setPicks([]);
    setNotice(null);
    setPhase("preparing");
    prepareAll(s);
  };

  // A re-pick never starts preparing by itself: the screen first says what
  // it matched, then "Continue preparing" does (the owner, 2026-11-30).
  const onRepicked = (list) => {
    const picked = Array.from(list ?? []);
    if (!picked.length || !shoot) return;
    const m = matchRepick(shoot, picked);
    const pick = { pick: ++pickCount.current, at: Date.now() };
    m.handles.forEach((file, name) => {
      handles.current.set(name, file);
      pickOf.current.set(name, pick);
    });
    const repick = { picked: m.picked, matched: m.matched, new_dates: m.newDates, other: m.other };
    const s = { ...shoot, stats: { ...shoot.stats, repicks: [...(shoot.stats.repicks ?? []), repick] } };
    setShoot(s);
    saveShoot(s).catch(() => {});
    setRepicked(m);
    setNotice(null);
    setProblem(null);
  };

  const continuePreparing = () => {
    setRepicked(null);
    setLostAccess(null);
    setNotice(null);
    setPhase("preparing");
    requestPersistence().then(setPersisted);
    prepareAll(shoot);
  };

  const newShootNow = async () => {
    if (!window.confirm("Delete this shoot from the phone?")) return;
    run.current.cancelled = true;
    await clearShoot().catch(() => {});
    handles.current.clear();
    pickOf.current.clear();
    setShoot(null);
    setRecords(null);
    setRepicked(null);
    setPicks([]);
    setProgress(null);
    setNotice(null);
    setProblem(null);
    setLostAccess(null);
    setPhase("pick");
  };

  const startNewAfterVersion = async () => {
    await clearShoot().catch(() => {});
    setShoot(null);
    setPhase("pick");
  };

  const simulateOld = async () => {
    if (!shoot) return;
    await saveShoot({ ...shoot, format_version: 0 });
    window.location.reload();
  };

  // ── Screens ──────────────────────────────────────────────────────────────
  const debug = (
    <ShootDebug shoot={shoot} records={records} wakeLock={wakeLock} persisted={persisted}
                onSimulateOld={phase === "grouped" ? simulateOld : null} />
  );
  const details = shoot && <ShootDetails details={shoot.details} notes={shoot.notes} browser={shoot.browser} />;
  const filePicker = (ref, onChange) => (
    <input ref={ref} type="file" accept={JPEG_ACCEPT} multiple hidden
           onChange={(e) => {
             const list = Array.from(e.target.files ?? []);
             e.target.value = "";
             onChange(list);
           }} />
  );

  let body;
  if (phase === "loading") {
    body = <div className="shoot-status">Opening…</div>;
  } else if (phase === "version") {
    body = (
      <div className="shoot-panel">
        <div className="display shoot-title">{versionMessage(versionProblem(shoot))}.</div>
        <div className="hero-sub">This version can't read it, so it can only be deleted.</div>
        <button type="button" className="upload-cta" onClick={startNewAfterVersion}>Start new</button>
      </div>
    );
  } else if (phase === "space") {
    body = (
      <div className="shoot-panel">
        <div className="display shoot-title">Not enough room on this phone.</div>
        <div className="hero-sub">{notice}</div>
        <button type="button" className="upload-cta" onClick={() => { setNotice(null); setPhase("pick"); }}>Back</button>
      </div>
    );
  } else if (phase === "preparing") {
    const pct = progress?.total ? progress.done / progress.total : 0;
    body = (
      <div className="shoot-panel">
        <div className="eyebrow">Preparing on this phone</div>
        <div className="display shoot-title">
          {progress ? `${progress.done} of ${progress.total}` : "Starting…"}
        </div>
        <div className="shoot-bar" aria-hidden="true"><div style={{ width: `${Math.round(pct * 100)}%` }} /></div>
        {progress?.checking
          ? <div className="shoot-status">Checking which photos can still be read…</div>
          : timeLeft(shoot, progress) && <div className="shoot-status">{timeLeft(shoot, progress)}</div>}
        <div className="hero-sub">
          Stay on this screen; if you leave, you'll need to pick the photos again to continue. Nothing is
          uploaded yet.
        </div>
        {(wakeLock === "refused" || wakeLock === "unsupported") && (
          <div className="shoot-notice">This phone won't keep the screen on for PhotoRank: tap the screen now and then.</div>
        )}
        {notice && <div className="shoot-notice">{notice}</div>}
        {details}
        {debug}
      </div>
    );
  } else if (phase === "repick" && shoot) {
    const r = resumeState(shoot, (name) => handles.current.has(name));
    const toDo = r.ready + r.missing;
    const kept = r.prepared ? ` The ${plural(r.prepared, "prepared photo")} ${r.prepared === 1 ? "is" : "are"} kept.` : "";
    const rest = r.prepared ? `the other ${toDo}` : `all ${toDo}`;
    // Every case ends in a way on: pick again, or continue (no dead ends).
    const why = lostAccess === "left"
      ? `PhotoRank went off screen while preparing, so the photos need picking again.${kept} Pick the shoot's photos again to prepare ${rest}.`
      : lostAccess === "read" && r.ready > 0
        ? `Android took back access to ${r.missing} of the photos still to prepare. Continue with the ${r.ready} it can still read, then pick the others again.${kept}`
        : lostAccess === "read" ? `${LOST_ACCESS_MESSAGE}${kept}`
          : r.ready > 0 ? `Preparing stopped.${kept}` // an error, which `problem` names
            : handles.current.size && r.missing > 0
              ? `Pick the shoot's photos again to prepare the other ${r.missing}. Those already prepared are skipped.`
              : `PhotoRank stopped before it finished.${kept} Pick the shoot's photos again to prepare ${rest}.`;
    const pickAgain = () => repickRef.current?.click();
    body = (
      <div className="shoot-panel">
        {modeSwitch}
        <div className="eyebrow">Preparing paused</div>
        <div className="display shoot-title">
          {lostAccess === "read" && !repicked && r.ready === 0 ? "Couldn't read these photos." : `${r.prepared} of ${r.jpegs} prepared.`}
        </div>
        {!repicked && <div className="hero-sub">{why}</div>}
        {repicked && (
          <div className="shoot-repick" role="status">
            <div>
              You picked {plural(repicked.picked, "photo")}: {repicked.matched === repicked.picked ? (repicked.picked === 1 ? "it is" : "all are") : `${repicked.matched} ${repicked.matched === 1 ? "is" : "are"}`} in
              this shoot{repicked.other ? `, ${repicked.other} ${repicked.other === 1 ? "isn't and is" : "aren't and are"} ignored` : ""}.
            </div>
            {repicked.matched > 0 && (
              <div>{r.prepared} of {r.jpegs} {r.prepared === 1 ? "is" : "are"} already prepared; {r.ready} {r.ready === 1 ? "is" : "are"} ready to prepare.</div>
            )}
            {repicked.matched > 0 && r.missing > 0 && (
              <div>{plural(r.missing, "photo")} still to prepare {r.missing === 1 ? "wasn't" : "weren't"} picked: pick {r.missing === 1 ? "it" : "them"} too, or continue and pick {r.missing === 1 ? "it" : "them"} after.</div>
            )}
            {repicked.matched === 0 && (
              <div>None of them are in this shoot. Pick the photos you chose for it, or start a new shoot.</div>
            )}
          </div>
        )}
        {problem && <div className="inline-error" role="alert"><span className="x" aria-hidden="true">⚠</span><span>{problem}</span></div>}
        {notice && <div className="shoot-notice">{notice}</div>}
        {r.ready > 0 ? (
          <>
            <button type="button" className="upload-cta" onClick={continuePreparing}>
              Continue preparing {plural(r.ready, "photo")}
            </button>
            <button type="button" className="shoot-link" onClick={pickAgain}>Pick more photos</button>
          </>
        ) : (
          <button type="button" className="upload-cta" onClick={pickAgain}>Select photos</button>
        )}
        <div className="footnote">{pickLimit}</div>
        {filePicker(repickRef, onRepicked)}
        <button type="button" className="shoot-link" onClick={newShootNow}>New shoot</button>
        {details}
        {debug}
      </div>
    );
  } else if (phase === "grouped" && shoot?.grouping) {
    const sets = setsFromGrouping(shoot.grouping);
    const c = counts(shoot);
    const leftOut = shoot.files.filter((f) => LEFT_OUT[f.status]);
    body = (
      <div className="shoot-panel">
        {modeSwitch}
        <div className="eyebrow">Your shoot from {shootDate(shoot.created_at)}</div>
        <div className="display shoot-title">Found {sets.length} set{sets.length === 1 ? "" : "s"} in {c.prepared} photos.</div>
        <div className="hero-sub">
          {c.prepared <= SHOOT.SMALL_SHOOT_MAX
            ? "Small shoots are ranked in a later update."
            : "Scoring each set comes in the next update."}{" "}
          Kept on this phone for 7 days.
        </div>
        <ol className="shoot-sets">
          {sets.map((set, i) => {
            const first = records?.get(set.photo_ids[0]);
            return (
              <li key={set.set_id} className="shoot-set">
                <div className="shoot-set-head">
                  <span className="shoot-set-name">Set {i + 1}</span>
                  {clockTime(first?.ms) && <span className="shoot-set-time">{clockTime(first.ms)}</span>}
                  <span className="shoot-set-count">{set.photo_ids.length} photo{set.photo_ids.length === 1 ? "" : "s"}</span>
                  <span className="shoot-chip">{reasonLabel(set.boundary_before)}</span>
                </div>
                <div className="shoot-thumbs">
                  {set.photo_ids.map((id) => {
                    const r = records?.get(id);
                    return r?.url
                      ? <img key={id} src={r.url} alt={id} title={id} loading="lazy" />
                      : <span key={id} className="shoot-thumb-empty" title={id} />;
                  })}
                </div>
              </li>
            );
          })}
        </ol>
        {leftOut.length > 0 && (
          <div className="shoot-left-out">
            <div className="section-title">Left out</div>
            <ul>
              {leftOut.map((f) => (
                <li key={f.upload_name}><span className="pd-name">{f.upload_name}</span> · {LEFT_OUT[f.status]}</li>
              ))}
            </ul>
          </div>
        )}
        {details}
        {debug}
        <button type="button" className="upload-cta shoot-new" onClick={newShootNow}>New shoot</button>
      </div>
    );
  } else {
    // pick
    body = (
      <div className="shoot-panel">
        {modeSwitch}
        <div className="hero-copy">
          <div className="display hero-title">Cull a <em>whole</em> shoot.</div>
          <div className="hero-sub">
            Pick up to {SHOOT.MAX_PHOTOS} JPEGs from one shoot. PhotoRank prepares them on this phone and
            sorts them into sets.
          </div>
        </div>
        <button type="button" className={`drop-zone${picks.length ? " has-files" : ""}`}
                onClick={() => (picks.length ? addRef : pickRef).current?.click()}>
          {picks.length === 0 ? (
            <>
              <div className="drop-title">Choose the shoot's photos</div>
              <div className="drop-hint">JPEG · 2–{SHOOT.MAX_PHOTOS} photos</div>
              <div className="drop-hint">{pickLimit}</div>
              <span className="drop-cta">Choose photos</span>
            </>
          ) : (
            <>
              <div className="selected-count">{jpegs} photo{jpegs === 1 ? "" : "s"} picked</div>
              <div className="drop-hint">Tap to add more · up to {SHOOT.PICK_MAX} at a time</div>
            </>
          )}
        </button>
        {filePicker(pickRef, (list) => onPicked(list, false))}
        {filePicker(addRef, (list) => onPicked(list, true))}
        {notice && <div className="shoot-notice">{notice}</div>}
        {(pickError || problem) && (
          <div className="inline-error" role="alert"><span className="x" aria-hidden="true">⚠</span><span>{pickError || problem}</span></div>
        )}
        {picks.length > 0 && (
          <button type="button" className="shoot-link" onClick={() => { setPicks([]); handles.current.clear(); setNotice(null); }}>
            Clear the picked photos
          </button>
        )}
        <button type="button" className="upload-cta" disabled={!picks.length || Boolean(pickError)} onClick={start}>
          {picks.length && !pickError ? `Prepare ${jpegs} photos` : "Choose photos to prepare"}
        </button>
        <div className="footnote">Prepared on this phone · nothing is uploaded yet · kept for 7 days</div>
        {debug}
      </div>
    );
  }

  return (
    <div className="pr-app">
      <div className="pr-scroll">
        <div className="upload-screen shoot-screen">
          <div className="brand-row">
            <div className="brand">
              <div className="brand-mark" aria-hidden="true" />
              <div className="brand-name">PhotoRank</div>
            </div>
            <div className="eyebrow">Full shoot</div>
          </div>
          {body}
        </div>
      </div>
    </div>
  );
}

/** The shoot after one photo's prepare: its status, Details and the Debug figures. */
function applyResult(s, entry, file, result) {
  const status = result.status === "prepared" ? "prepared" : result.status;
  const files = s.files.map((f) => (f.upload_name === entry.upload_name ? { ...f, status } : f));
  const details = result.failures.length
    ? [...s.details, { name: entry.upload_name, type: file.type, size: file.size, failures: result.failures }]
    : s.details;
  const stats = { ...s.stats, decoders: { ...s.stats.decoders }, segments: { ...s.stats.segments } };
  if (result.decoder) stats.decoders[result.decoder] = (stats.decoders[result.decoder] ?? 0) + 1;
  if (result.status === "prepared") {
    stats.prepare_ms = [...s.stats.prepare_ms, result.ms];
    stats.checked += 1;
    stats.passed += 1;
    stats.segments[result.record.segments] = (stats.segments[result.record.segments] ?? 0) + 1;
  } else if (result.failures.some((f) => f.stage === SHOOT_STAGES.check)) {
    stats.checked += 1;
  }
  return { ...s, files, details, stats };
}
