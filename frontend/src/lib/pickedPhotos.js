// The photos a pick may hold, and the file picker's `accept` list. Shared by
// the upload screen and the "Pick photos again" button (MessageScreen).

import { ACCEPTED_MIME } from "../config.js";

export const ACCEPT_ATTR = ACCEPTED_MIME.join(",") + ",.heic,.heif";

/** The picked files that are photos: by MIME type when there is one, else by
 *  extension (a HEIC often has an empty type). */
export function acceptedPhotos(list) {
  return Array.from(list ?? []).filter((f) => {
    if (f.type && ACCEPTED_MIME.includes(f.type)) return true;
    return /\.(jpe?g|png|webp|heic|heif)$/i.test(f.name);
  });
}
