// Full shoot's collapsible "Debug" section, kept until step B6 (the owner,
// 2026-11-29). What the gates need to read off the phone: prepare times,
// which decoder ran, whether every copy passes the Pi's check and its JPEG
// segments, storage, the wake lock, picks and re-picks, how earlier runs
// stopped, how many photos Android still let it read at each access check,
// and the sets' boundaries with a short fingerprint to compare with the
// CLI's (V2-PLAN §12.5). It names photos but never shows a pixel, and
// nothing here is sent.

import { useEffect, useState } from "react";
import { FORMAT_VERSION, accessSummary, boundaryFingerprint, counts, setsFromGrouping, timingStats } from "../lib/shoot.js";
import { GROUPING_VERSION } from "../lib/group.js";
import { formatBytes, storageEstimate } from "../lib/storageInfo.js";
import { storedSize } from "../lib/shootStore.js";

export default function ShootDebug({ shoot, records, wakeLock, persisted, onSimulateOld }) {
  const [estimate, setEstimate] = useState(null);
  const [stored, setStored] = useState(null);
  const [fingerprint, setFingerprint] = useState(null);
  const [copied, setCopied] = useState(false);
  const [open, setOpen] = useState(false);

  // Only while open: reading every stored record after each prepared photo
  // would slow a 187-photo run on the phone.
  useEffect(() => {
    if (!open) return undefined;
    let alive = true;
    storageEstimate().then((e) => alive && setEstimate(e));
    storedSize().then((s) => alive && setStored(s)).catch(() => {});
    if (shoot?.grouping && records) {
      boundaryFingerprint(shoot.grouping, (id) => records.get(id)?.ms ?? null)
        .then((f) => alive && setFingerprint(f)).catch(() => {});
    }
    return () => {
      alive = false;
    };
  }, [shoot, records, open]);

  const lines = debugLines({ shoot, records, wakeLock, persisted, estimate, stored, fingerprint });
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(lines.map(([k, v]) => `${k}: ${v}`).join("\n"));
      setCopied(true);
    } catch {
      setCopied(false);
    }
  };

  return (
    <details className="prep-details shoot-debug" onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>Debug</summary>
      <div className="pd-body">
        <dl className="sd-lines">
          {lines.map(([k, v]) => (
            <div key={k}>
              <dt>{k}</dt>
              <dd>{v}</dd>
            </div>
          ))}
        </dl>
        <div className="sd-actions">
          <button type="button" className="btn-secondary" onClick={copy}>
            {copied ? "Copied" : "Copy debug text"}
          </button>
          {shoot && onSimulateOld && (
            <button type="button" className="btn-secondary" onClick={onSimulateOld}>
              Simulate a shoot saved by an older version
            </button>
          )}
          {/* How long Android lets the app read picked photos (picktest.html). */}
          <a className="btn-secondary" href="/picktest.html">Pick test</a>
        </div>
      </div>
    </details>
  );
}

/** [label, value] rows. Exported for tests. */
export function debugLines({ shoot, records, wakeLock, persisted, estimate, stored, fingerprint }) {
  const rows = [["Versions", `format ${FORMAT_VERSION}, grouping ${GROUPING_VERSION}`]];
  if (estimate) rows.push(["Storage", `${formatBytes(estimate.usage)} used of ${formatBytes(estimate.quota)}`]);
  // Chrome's own answer, read when the screen opens and after asking: never
  // "unknown" just because the app was reopened (LEARNINGS 2026-12-02).
  rows.push(["Persistent storage", persisted === undefined ? "unknown" : persisted === null ? "unsupported" : persisted ? "granted" : "not granted"]);
  rows.push(["Wake lock", wakeLock ?? "not requested"]);
  if (!shoot) return rows;
  const c = counts(shoot);
  rows.push(["Shoot", `${shoot.shoot_id.slice(0, 8)}…, picked ${new Date(shoot.created_at).toISOString().slice(0, 16)}Z`]);
  rows.push(["Photos", `${c.total} picked, ${c.prepared} prepared, ${c.pending} to prepare, ${c.leftOut} left out`]);
  if (stored) rows.push(["Stored on this phone", `${stored.photos} photos, ${formatBytes(stored.bytes)}`]);
  const t = timingStats(shoot.stats.prepare_ms);
  if (t) {
    const total = shoot.stats.prepare_ms.reduce((s, x) => s + x, 0);
    rows.push(["Prepare time", `${(total / 1000).toFixed(1)} s in all; per photo ${t.median} ms median, ${t.mean} ms mean, ${t.max} ms max`]);
  }
  const decoders = Object.entries(shoot.stats.decoders);
  if (decoders.length) rows.push(["Decoders", decoders.map(([d, n]) => `${d} ${n}`).join(", ")]);
  if (shoot.stats.picks?.length) rows.push(["Picks", shoot.stats.picks.join(" + ")]);
  // One per check: back on screen, or after a read failed (LEARNINGS 2026-12-03).
  if (shoot.stats.access_lost?.length) rows.push(["Access checks", shoot.stats.access_lost.map(accessSummary).join("; ")]);
  if (shoot.stats.stops?.length) {
    rows.push(["Stops", shoot.stats.stops.map((x) => `after ${x.prepared} prepared, ${x.last_seen}${x.discarded ? ", Chrome discarded the page" : ""}`).join("; ")]);
  }
  if (shoot.stats.repicks?.length) {
    rows.push(["Re-picks", shoot.stats.repicks.map((x) => `${x.picked} picked, ${x.matched} in this shoot (${x.new_dates} with a new date), ${x.other} not${x.added ? `, ${x.added} added` : ""}`).join("; ")]);
  }
  if (shoot.stats.checked) {
    rows.push(["The Pi's check", `${shoot.stats.passed} of ${shoot.stats.checked} copies pass`]);
    for (const [summary, n] of Object.entries(shoot.stats.segments)) rows.push([`Segments (${n})`, summary]);
  }
  if (records?.size) {
    const sources = {};
    for (const r of records.values()) sources[r.time_source] = (sources[r.time_source] ?? 0) + 1;
    rows.push(["Capture times", Object.entries(sources).map(([s, n]) => `${s} ${n}`).join(", ")]);
  }
  if (shoot.grouping) {
    const sets = setsFromGrouping(shoot.grouping);
    rows.push(["Sets", `${sets.length}, ordered by ${shoot.grouping.order.replace("_", " ")}`]);
    if (fingerprint) rows.push(["Boundary fingerprint", fingerprint]);
    // Each set after the first: its first photo's capture time (as the
    // camera wrote it) and size, then the photo and why it starts a set.
    rows.push(["Boundaries", sets.slice(1).map((s) => {
      const b = s.boundary_before;
      const ms = records?.get(s.photo_ids[0])?.ms;
      const when = ms === null || ms === undefined ? "" : `${new Date(ms).toISOString().slice(11, 19)} `;
      return `${s.set_id} ${when}×${s.photo_ids.length} ${s.photo_ids[0]} ${b.reason}${b.dt_s !== null ? ` ${b.dt_s}s` : ""}${b.dh !== null ? ` dh ${b.dh}` : ""}${b.dc !== null ? ` dc ${b.dc}` : ""}`;
    }).join("; ") || "none"]);
  }
  return rows;
}
