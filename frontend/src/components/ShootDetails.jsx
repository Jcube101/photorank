// Full shoot's "Details" line (docs/V2-PLAN.md §9.8): what failed on the
// phone, across the whole run, stored with the shoot so it survives a kill,
// and never sent. Counts by stage first, then each photo once with every
// failed stage in the browser's own words, then failures not tied to a photo
// (wake lock, persistent storage), then the browser.

import { prepDetailList, describeError } from "../lib/unprepared.js";
import { stageCounts } from "../lib/shoot.js";

export default function ShootDetails({ details = [], notes = [], browser }) {
  if (!details.length && !notes.length) return null;
  const photos = prepDetailList(details);
  return (
    <details className="prep-details shoot-details">
      <summary>Details</summary>
      <div className="pd-body">
        {stageCounts(details).length > 0 && (
          <ul className="sd-counts">
            {stageCounts(details).map(([stage, n]) => (
              <li key={stage}>
                <span className="pd-stage">{stage}:</span> {n} photo{n === 1 ? "" : "s"}
              </li>
            ))}
          </ul>
        )}
        {photos.map((p) => (
          <div className="pd-photo" key={p.name}>
            <div className="pd-name">{p.name}</div>
            <div className="pd-file">{p.file}</div>
            <ol className="pd-steps">
              {p.steps.map((s, i) => (
                <li key={i}>
                  <span className="pd-stage">{s.stage}:</span> {s.error}
                </li>
              ))}
            </ol>
          </div>
        ))}
        {notes.map((n, i) => (
          <div className="pd-photo" key={`note-${i}`}>
            <div className="pd-file">
              <span className="pd-stage">{n.stage}:</span> {describeError(n.error)}
            </div>
          </div>
        ))}
        {browser && <div className="pd-browser">{browser}</div>}
      </div>
    </details>
  );
}
