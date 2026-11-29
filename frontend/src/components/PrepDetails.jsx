// The collapsible "Details" line for photos that couldn't be prepared for
// upload: for each, its type and size and every stage that failed, in the
// browser's own words (compress.js, lib/unprepared.js), then the browser. A
// failure seen only on a phone can be read off its screen, without USB
// debugging. It stays on the phone: nothing here is sent, logged or stored.

import { browserSummary, prepDetailList } from "../lib/unprepared.js";

/** @param {{photos: Array<{name, type, size, failures}>|null}} props */
export default function PrepDetails({ photos }) {
  if (!photos?.length) return null;
  return (
    <details className="prep-details">
      <summary>Details</summary>
      <div className="pd-body">
        {prepDetailList(photos).map((p, k) => (
          <div className="pd-photo" key={k}>
            <div className="pd-name">{p.name}</div>
            <div className="pd-file">{p.file}</div>
            {p.steps.length ? (
              <ol className="pd-steps">
                {p.steps.map((s, i) => (
                  <li key={i}>
                    <span className="pd-stage">{s.stage}:</span> {s.error}
                  </li>
                ))}
              </ol>
            ) : (
              <div className="pd-file">No stage reported an error.</div>
            )}
          </div>
        ))}
        <div className="pd-browser">{browserSummary(navigator)}</div>
      </div>
    </details>
  );
}
