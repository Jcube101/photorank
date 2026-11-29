// PhotoRank PWA — root state machine: upload → loading → results, with a
// graceful error/offline state. Owns the uploaded files for the in-flight
// batch and the preview object URLs handed back by the loading screen (revoked
// on reset so nothing lingers — photos stay on device, nothing is stored).

import { useCallback, useEffect, useRef, useState } from "react";
import UploadScreen from "./screens/UploadScreen.jsx";
import LoadingScreen from "./screens/LoadingScreen.jsx";
import ResultsScreen from "./screens/ResultsScreen.jsx";
import MessageScreen from "./components/MessageScreen.jsx";
import ShootScreen from "./screens/ShootScreen.jsx";
import ModeSwitch from "./components/ModeSwitch.jsx";
import { SHOOT } from "./config.js";
import { clearIfExpired, loadShoot } from "./lib/shootStore.js";
import { counts } from "./lib/shoot.js";
import { usePwaInstall } from "./usePwaInstall.js";
import { newerBuildDeployed } from "./lib/freshness.js";
import { LOST_ACCESS_MESSAGE } from "./lib/unprepared.js";

// Session continuity: Android can kill the PWA process during a tab switch,
// which would otherwise drop the user back to the upload screen. We stash the
// last results JSON in sessionStorage (cleared when the tab closes) so the
// results screen survives a process restart. Only scores/notes/photo_ids are
// stored — never pixel data. Image previews are blob: URLs that cannot survive
// the kill, so a restored screen falls back to gradient placeholders.
const RESULT_KEY = "photorank_last_result";

// Quick pick or Full shoot, remembered on this phone (a convenience only).
const MODE_KEY = "photorank_mode";

function loadMode() {
  try {
    return localStorage.getItem(MODE_KEY) === "shoot" ? "shoot" : "quick";
  } catch {
    return "quick";
  }
}

function loadStoredResult() {
  try {
    const raw = sessionStorage.getItem(RESULT_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (parsed && Array.isArray(parsed.ranked) && parsed.ranked.length > 0) {
      return parsed;
    }
  } catch {
    // Corrupt/unavailable storage — fall through to a normal upload start.
  }
  return null;
}

function useOnline() {
  const [online, setOnline] = useState(navigator.onLine);
  useEffect(() => {
    const up = () => setOnline(true);
    const down = () => setOnline(false);
    window.addEventListener("online", up);
    window.addEventListener("offline", down);
    return () => {
      window.removeEventListener("online", up);
      window.removeEventListener("offline", down);
    };
  }, []);
  return online;
}

export default function App() {
  // Restore a prior session's results if the process was killed and relaunched.
  const [restored] = useState(loadStoredResult);
  const [screen, setScreen] = useState(restored ? "results" : "upload"); // upload | loading | results | error
  const [profile, setProfile] = useState("family");
  const [files, setFiles] = useState([]);
  const [result, setResult] = useState(restored);
  const [previews, setPreviews] = useState(null); // Map<photo_id, objectURL>
  // Map<photo_id, File>: the picked originals, for the full-screen viewer. In
  // memory only (never stored, never uploaded); gone on reset or restore.
  const [originals, setOriginals] = useState(null);
  // What failed for each photo the phone couldn't prepare, for the "Details"
  // line (components/PrepDetails.jsx). In memory only, like the originals.
  const [prepDetails, setPrepDetails] = useState(null);
  const [error, setError] = useState(null);
  // Photos picked again from the error screen ("Pick photos again"): the
  // upload screen opens with them selected. Cleared by every reset.
  const [repicked, setRepicked] = useState(null);

  const online = useOnline();
  const install = usePwaInstall();

  const [mode, setModeState] = useState(loadMode);
  const setMode = useCallback((next) => {
    setModeState(next);
    try {
      localStorage.setItem(MODE_KEY, next);
    } catch {
      // ignore: storage may be unavailable
    }
  }, []);
  // A Full shoot stored on this phone, offered on the Quick pick screen.
  const [storedShoot, setStoredShoot] = useState(null);

  // Pick up a new deploy. Android keeps an installed PWA alive in memory, so
  // reopening it doesn't reload it (lib/freshness.js). When the app comes back
  // to the front, or returns to the upload screen, check whether a newer build
  // is deployed, and reload only where nothing is lost: the upload screen with
  // no photos picked. Elsewhere it waits: "New batch" lands on that screen.
  const screenRef = useRef(screen);
  screenRef.current = screen;
  const pickedRef = useRef(0); // photos picked on the upload screen
  const staleRef = useRef(false);
  const reloadIfStale = useCallback(async () => {
    if (!staleRef.current) staleRef.current = await newerBuildDeployed();
    if (staleRef.current && screenRef.current === "upload" && pickedRef.current === 0) {
      window.location.reload();
    }
  }, []);
  useEffect(() => {
    const onShow = () => document.visibilityState === "visible" && reloadIfStale();
    document.addEventListener("visibilitychange", onShow);
    return () => document.removeEventListener("visibilitychange", onShow);
  }, [reloadIfStale]);
  useEffect(() => {
    if (screen === "upload") reloadIfStale();
  }, [screen, reloadIfStale]);

  // A Full shoot is kept for 7 days (V2-PLAN §9.5): cleared at launch and
  // whenever the app returns to the upload screen, never mid-screen.
  useEffect(() => {
    if (screen !== "upload") return undefined;
    let alive = true;
    clearIfExpired(Date.now(), SHOOT.RETENTION_MS)
      .then(() => loadShoot())
      .then((s) => alive && setStoredShoot(s))
      .catch(() => alive && setStoredShoot(null));
    return () => {
      alive = false;
    };
  }, [screen, mode]);

  const onBusyChange = useCallback((n) => {
    pickedRef.current = n;
  }, []);

  // Release any previews we still hold before replacing/clearing them.
  const revokePreviews = useCallback((map) => {
    map?.forEach?.((url) => url && URL.revokeObjectURL(url));
  }, []);

  const reset = useCallback(() => {
    revokePreviews(previews);
    setPreviews(null);
    setOriginals(null);
    setPrepDetails(null);
    setResult(null);
    setFiles([]);
    setError(null);
    setRepicked(null);
    setScreen("upload");
    try {
      sessionStorage.removeItem(RESULT_KEY);
    } catch {
      // ignore — storage may be unavailable
    }
  }, [previews, revokePreviews]);

  const handleStart = useCallback((chosen) => {
    setFiles(chosen);
    setError(null);
    setScreen("loading");
  }, []);

  const handleDone = useCallback(
    (res, previewMap, { unprepared = [], uploaded = [], originals = null, prepDetails = null } = {}) => {
      // The names the phone couldn't prepare, and the names it uploaded, so the
      // results screen can name every photo left out, including after a
      // restore (lib/leftOut.js).
      const shown = { ...res, unprepared, uploaded };
      setResult(shown);
      setPreviews(previewMap);
      setOriginals(originals);
      setPrepDetails(prepDetails);
      setScreen("results");
      install.armAfterSuccess();
      try {
        sessionStorage.setItem(RESULT_KEY, JSON.stringify(shown));
      } catch {
        // Storage full/unavailable — non-fatal, just lose session continuity.
      }
    },
    [install],
  );

  const handleError = useCallback((err) => {
    const offline = err?.kind === "offline";
    const unprepared = err?.kind === "unprepared";
    // Android took back access to the picked photos. "Try again" with the
    // same File objects fails the same way, so the button picks them again.
    const lost = unprepared && err.lostAccess === true;
    setError({
      eyebrow: offline ? "Offline" : unprepared ? "Couldn't prepare" : "Couldn't rank",
      title: offline
        ? "You're offline."
        : lost
          ? "Couldn't read these photos."
          : unprepared
            ? "Not enough photos to rank."
            : "Something went wrong.",
      body: lost
        ? LOST_ACCESS_MESSAGE
        : err?.message || "Something went wrong while ranking. Please try again.",
      details: unprepared ? err.details ?? null : null,
      pickAgain: lost,
    });
    setScreen("error");
  }, []);

  // "Pick photos again": back to the upload screen with the new pick selected.
  const handleRepicked = useCallback((picked) => {
    reset();
    setRepicked(picked);
  }, [reset]);

  const installSlot =
    install.canPrompt && screen === "upload" ? (
      <InstallPrompt install={install} />
    ) : null;

  let body;
  if (screen === "loading") {
    body = (
      <LoadingScreen
        files={files}
        profile={profile}
        onDone={handleDone}
        onError={handleError}
        onBack={reset}
      />
    );
  } else if (screen === "results" && result) {
    body = (
      <ResultsScreen
        result={result}
        previews={previews}
        originals={originals}
        prepDetails={prepDetails}
        onRestart={reset}
      />
    );
  } else if (screen === "error" && error) {
    body = (
      <MessageScreen
        eyebrow={error.eyebrow}
        title={error.title}
        body={error.body}
        details={error.details}
        actionLabel={error.pickAgain ? "Pick photos again" : "Try again"}
        onAction={reset}
        onPick={error.pickAgain ? handleRepicked : undefined}
      />
    );
  } else if (mode === "shoot") {
    body = (
      <ShootScreen
        modeSwitch={<ModeSwitch mode={mode} onChange={setMode} />}
        onBusyChange={onBusyChange}
      />
    );
  } else {
    const c = storedShoot ? counts(storedShoot) : null;
    body = (
      <UploadScreen
        profile={profile}
        setProfile={setProfile}
        onStart={handleStart}
        onPickedChange={(n) => (pickedRef.current = n)}
        initialFiles={repicked}
        installSlot={installSlot}
        offline={!online}
        modeSwitch={<ModeSwitch mode={mode} onChange={setMode} />}
        shootCard={storedShoot && (
          <button type="button" className="shoot-card" onClick={() => setMode("shoot")}>
            <span>
              Your shoot from{" "}
              {new Date(storedShoot.created_at).toLocaleDateString(undefined, { day: "numeric", month: "short" })}
              {" · "}{c.jpegs} photos
            </span>
            <span className="shoot-card-open">Open</span>
          </button>
        )}
      />
    );
  }

  return <main>{body}</main>;
}

function InstallPrompt({ install }) {
  return (
    <div className="install-prompt">
      <div className="ip-text">
        <div className="ip-title">Add PhotoRank to your home screen</div>
        <div className="ip-sub">
          {install.isIos
            ? "Tap the Share icon, then “Add to Home Screen.”"
            : "Launch it like an app — full screen, one tap away."}
        </div>
      </div>
      {install.accept && (
        <button className="ip-accept" onClick={install.accept}>
          Add
        </button>
      )}
      <button className="ip-dismiss" onClick={install.dismiss}>
        Not now
      </button>
    </div>
  );
}
