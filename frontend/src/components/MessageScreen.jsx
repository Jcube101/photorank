// Full-screen graceful state for errors and offline-at-rank. Never shows raw
// server detail — only the friendly message produced by api.js. Photos the
// phone couldn't prepare add a collapsible "Details" line (PrepDetails).
//
// With `onPick`, the button opens the photo picker instead of calling
// `onAction`: used when Android lost access to the picked photos, where only
// a new pick can help (lib/unprepared.js:lostAccess). The tap itself opens
// the picker, which a browser allows only from a user gesture.

import { useRef } from "react";
import PrepDetails from "./PrepDetails.jsx";
import { ACCEPT_ATTR, acceptedPhotos } from "../lib/pickedPhotos.js";

export default function MessageScreen({ eyebrow, title, body, details, actionLabel, onAction, onPick }) {
  const pickRef = useRef(null);
  return (
    <div className="pr-app">
      <div className="pr-scroll">
        <div className="message-screen">
          <div className="eyebrow ms-eyebrow">{eyebrow}</div>
          <div className="display ms-title">{title}</div>
          <div className="ms-body">{body}</div>
          <PrepDetails photos={details} />
          <div className="ms-actions">
            <button onClick={onPick ? () => pickRef.current?.click() : onAction}>{actionLabel}</button>
            {onPick && (
              <input
                ref={pickRef}
                type="file"
                accept={ACCEPT_ATTR}
                multiple
                hidden
                onChange={(e) => {
                  const picked = acceptedPhotos(e.target.files);
                  e.target.value = "";
                  if (picked.length) onPick(picked);
                }}
              />
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
