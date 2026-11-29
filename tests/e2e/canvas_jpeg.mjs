// Headless-Chromium driver for tests/test_shoot_canvas_jpeg_e2e.py.
//
// Re-encodes a photo the way Full shoot's phone will (V2-PLAN §9.2): decode
// it, scale it to a fixed 1.5 MP, canvas.toBlob("image/jpeg", 0.85). Then runs
// the phone's own metadata stripper (frontend/src/lib/stripJpeg.js) on the
// result, as B2 must, because Chrome's encoder embeds an ICC profile.
//
// Reads {photo: <base64 JPEG>} as JSON on stdin and prints
// {raw: <base64>, stripped: <base64 or null>, width, height}, or
// {"skip": reason} if Chromium is not installed.

import { createRequire } from "node:module";
import fs from "node:fs";

import { stripJpegMetadata } from "../../frontend/src/lib/stripJpeg.js";

const require = createRequire(new URL("../../frontend/package.json", import.meta.url));
const { chromium } = require("playwright");

const spec = JSON.parse(fs.readFileSync(0, "utf8"));

let browser;
try {
  browser = await chromium.launch();
} catch (err) {
  console.log(JSON.stringify({ skip: String(err.message).split("\n")[0] }));
  process.exit(0);
}

const page = await browser.newPage();
const out = await page.evaluate(async (photo) => {
  const bytes = Uint8Array.from(atob(photo), (c) => c.charCodeAt(0));
  const bitmap = await createImageBitmap(new Blob([bytes], { type: "image/jpeg" }));
  const scale = Math.sqrt(1_500_000 / (bitmap.width * bitmap.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(bitmap.width * scale);
  canvas.height = Math.round(bitmap.height * scale);
  canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.85));
  const buf = new Uint8Array(await blob.arrayBuffer());
  let binary = "";
  for (const b of buf) binary += String.fromCharCode(b);
  return { raw: btoa(binary), width: canvas.width, height: canvas.height };
}, spec.photo);
await browser.close();

const stripped = stripJpegMetadata(new Uint8Array(Buffer.from(out.raw, "base64")));
out.stripped = stripped === null ? null : Buffer.from(stripped).toString("base64");
console.log(JSON.stringify(out));
